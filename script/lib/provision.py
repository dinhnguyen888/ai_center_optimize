
import argparse
import hashlib
import ipaddress
import json
import os
import pwd
import re
import secrets
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONFIG = Path("/etc/ai-center/deployment.json")
PREFIX = Path("/opt/ai-center")
STATE = Path("/var/lib/ai-center/production")
ODOO = Path("/opt/odoo-center")


def private_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2) + "\n")
    temp.chmod(0o600)
    temp.replace(path)


def initialize():
    if CONFIG.exists():
        if CONFIG.stat().st_mode & 0o077:
            raise SystemExit("Deployment configuration must be mode 0600")
        return
    if (CONFIG.parent / "production.env").exists():
        raise SystemExit(
            "An earlier installation exists. Migrate its private settings "
            "before using the new installer."
        )
    bind = os.environ.get("ODOO_BIND", "127.0.0.1")
    address = ipaddress.IPv4Address(bind)
    if not (address.is_loopback or address in ipaddress.ip_network("100.64.0.0/10")):
        raise SystemExit("ODOO_BIND must be loopback or an assigned Tailscale address")
    database = os.environ.get("ODOO_DATABASE", "DinhERP")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,62}", database):
        raise SystemExit("Invalid ODOO_DATABASE")
    private_json(
        CONFIG,
        dict(
            database=database,
            odoo_bind=bind,
            db_password=secrets.token_hex(24),
            master_password=secrets.token_hex(24),
            admin_password=secrets.token_urlsafe(24),
            service_key=secrets.token_urlsafe(48),
            delegation_secret=secrets.token_urlsafe(48),
            odoo_key=None,
            company_ids=[1],
            ai_url="http://127.0.0.1:8000",
            odoo_url=f"http://{bind}:8069",
        ),
    )


def managed(directory):
    marker = directory / ".ai-center-managed"
    if directory.exists() and any(directory.iterdir()) and not marker.exists():
        raise SystemExit(
            "Refusing nonempty unmanaged installation prefix: " + str(directory)
        )
    directory.mkdir(parents=True, exist_ok=True, mode=0o755)
    marker.touch(mode=0o600, exist_ok=True)
    directory.chmod(0o755)


def configure_odoo(config):
    managed(ODOO)
    ODOO.chmod(0o700)
    addons = ODOO / "addons"
    addons.mkdir(exist_ok=True)
    addons.chmod(0o755)
    for name in ("ai_intergration", "ai_chatbot"):
        destination = addons / name
        if destination.exists():
            backup = ODOO / "backups"
            backup.mkdir(exist_ok=True, mode=0o700)
            import time

            shutil.move(destination, backup / (name + "-" + str(time.time_ns())))
        shutil.copytree(
            REPO / "odoo_addons" / name,
            destination,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    (ODOO / ".env").write_text("POSTGRES_PASSWORD=" + config["db_password"] + "\n")
    (ODOO / ".env").chmod(0o600)
    (ODOO / "odoo.conf").write_text(f"""[options]
admin_passwd = {config["master_password"]}
db_host = 127.0.0.1
db_port = 55432
db_user = odoo
db_password = {config["db_password"]}
db_name = {config["database"]}
dbfilter = ^{config["database"]}$
list_db = False
addons_path = /mnt/extra-addons,/usr/lib/python3/dist-packages/odoo/addons
data_dir = /var/lib/odoo
http_interface = {config["odoo_bind"]}
http_port = 8069
workers = 0
max_cron_threads = 1
proxy_mode = False
limit_time_real = 360
""")

    (ODOO / "odoo.conf").chmod(0o644)
    (ODOO / "compose.yaml").write_text(
        """services:
  db:
    image: postgres:15
    network_mode: host
    command: ["postgres", "-p", "55432", "-c", "listen_addresses=127.0.0.1",
      "-c", "shared_buffers=64MB", "-c", "max_connections=30"]
    environment:
      POSTGRES_USER: odoo
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?private password required}
      POSTGRES_DB: postgres
    volumes:
      - postgres_data:/var/lib/postgresql/data
    mem_limit: 384m
    restart: unless-stopped
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -h 127.0.0.1 -p 55432 -U odoo -d postgres"]
      interval: 5s
      timeout: 3s
      retries: 30
  odoo:
    image: odoo:18.0
    network_mode: host
    environment:
      HOST: 127.0.0.1
      PORT: "55432"
      USER: odoo
      PASSWORD: ${POSTGRES_PASSWORD:?private password required}
    volumes:
      - ./odoo.conf:/etc/odoo/odoo.conf:ro
      - ./addons:/mnt/extra-addons:ro
      - odoo_data:/var/lib/odoo
    depends_on:
      db:
        condition: service_healthy
    mem_limit: 768m
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "python3", "-c", "import urllib.request; urllib.request.urlopen('http://"""
        + config["odoo_bind"]
        + """:8069/web/login', timeout=5)"]
      interval: 10s
      timeout: 8s
      retries: 30
      start_period: 30s
volumes:
  postgres_data:
  odoo_data:
"""
    )


def registry(config):
    if not (PREFIX / "api-venv/bin/python").exists():
        return
    import sys

    sys.path.insert(0, str(REPO))
    from ai_center.clients import edit_registry

    with edit_registry(STATE / "clients.json") as rows:
        digest = hashlib.sha256(config["service_key"].encode()).hexdigest()
        row = next((r for r in rows if r["key_digest"] == digest), None)
        if row is None:
            row = dict(
                key_digest=digest,
                tenant_id="odoo",
                subject_id="odoo-bridge",
                enabled=True,
                credential_expires_at=None,
                authorization_revision=0,
            )
            rows.append(row)
        row.update(
            role_ids=[
                "service_user",
                "odoo_bridge",
                "odoo_read",
                "odoo_write",
                "odoo_delete",
            ],
            allowed_company_ids=[str(v) for v in config["company_ids"]],
        )
        row["authorization_revision"] += 1
    own(STATE / "clients.json")


def own(path):
    account = pwd.getpwnam("ai-center")
    os.chown(path, account.pw_uid, account.pw_gid)
    path.chmod(0o700 if path.is_dir() else 0o600)


def runtime(config):
    account = pwd.getpwnam("ai-center")
    os.chown("/etc/ai-center", 0, account.pw_gid)
    Path("/etc/ai-center").chmod(0o750)
    registry(config)
    budget = STATE / "prompt-budget.json"
    if not budget.exists():
        private_json(
            budget,
            dict(
                passed=False,
                languages=["en", "vi"],
                model_digest="a8b0c51577010a279d933d14c2a8ab4b268079d44c5c8830c0a93900f1827c67",
                max_utf8_bytes=320,
                max_input_tokens=384,
                framing_token_reserve=64,
                context_tokens=2048,
                max_output_tokens=96,
                provenance=(
                    "Chưa đo prompt mới. Cần artifact đã kiểm chứng trên máy đích."
                ),
            ),
        )

    for variable, destination in (
        ("AI_ROUTER_ARTIFACT", STATE / "router.json"),
        ("AI_PROMPT_BUDGET_ARTIFACT", budget),
    ):
        source = os.environ.get(variable)
        if source:
            shutil.copyfile(Path(source).resolve(strict=True), destination)
            own(destination)
    mcp_path = CONFIG.parent / "mcp_servers.json"
    if not mcp_path.exists():
        mcp = json.loads(
            (REPO / "ai_center/config/mcp_servers.example.json").read_text()
        )
        mcp["servers"]["odoo"].update(
            url=config["odoo_url"].rstrip("/") + "/ai_intergration/mcp",
            key_file=str(STATE / "odoo.key"),
        )
        private_json(mcp_path, mcp)
        os.chown(mcp_path, 0, account.pw_gid)
        mcp_path.chmod(0o640)
    secret = STATE / "delegation.key"
    if not secret.exists():
        secret.write_text(config["delegation_secret"] + "\n")
    callback = STATE / "odoo.key"
    if config.get("odoo_key"):
        callback.write_text(config["odoo_key"] + "\n")
    codex = STATE / "codex"
    codex.mkdir(exist_ok=True, mode=0o700)
    if not (codex / "config.toml").exists():
        shutil.copyfile(
            REPO / "ai_center/config/codex.config.example.toml", codex / "config.toml"
        )
    for path in [STATE, budget, secret, codex, codex / "config.toml"] + (
        [callback] if callback.exists() else []
    ):
        own(path)
    rules = Path("/etc/ai-center/regex-rules.json")
    if not rules.exists():
        shutil.copyfile(REPO / "ai_center/config/regex-rules.example.json", rules)
    rules.chmod(0o644)
    values = dict(
        AI_PROFILE="odoo",
        AI_DATA_DIR=STATE,
        AI_ROUTER_MODEL=STATE / "router.json",
        AI_ROUTER_THRESHOLD="0.70",
        AI_ROUTER_MARGIN="0.15",
        AI_CLARIFICATION_LIMIT=3,
        AI_MCP_SERVERS=mcp_path,
        AI_A2A_URL="http://127.0.0.1:8000/a2a",
        AI_CODEX_WORKERS=2,
        AI_REGISTRY=STATE / "clients.json",
        AI_PROMPT_BUDGET=budget,
        AI_OLLAMA_URL="http://127.0.0.1:11434",
        AI_MODEL="qwen2.5:0.5b-instruct",
        AI_WORKFLOW_ENABLED="true",
        AI_CODEX_ENABLED="false",
        AI_CODEX_BINARY=PREFIX / "codex/bin/codex",
        AI_CODEX_MODEL="",
        AI_CODEX_HOME=codex,
        AI_CODEX_CONTEXT_TOKENS=65536,
        AI_CODEX_OUTPUT_TOKENS=16384,
        AI_CODEX_SAFETY_TOKENS=4096,
        AI_DELEGATION_SECRET=secret,
        AI_ODOO_URL=config["odoo_url"],
        AI_ODOO_KEY_FILE=callback,
        AI_QDRANT_URL="http://127.0.0.1:6333",
        AI_EMBEDDING_MODEL="embeddinggemma:300m-qat-q4_0",
        AI_EMBEDDING_DIMENSIONS=768,
        AI_REGEX_RULES=rules,
        AI_COLLECT_SAMPLES="false",
        AI_NIGHTLY_ENABLED="false",
    )
    environment = CONFIG.parent / "production.env"
    if not environment.exists():
        environment.write_text(
            "".join(f"{name}={value}\n" for name, value in values.items())
        )
        environment.chmod(0o600)
    elif not any(line.strip().startswith("AI_PROFILE=") for line in environment.read_text().splitlines()):
        with environment.open("a") as stream:
            stream.write("\nAI_PROFILE=odoo\n")
    unit = (
        (REPO / "ai_center/systemd/ai-center.service.example")
        .read_text()
        .replace("@AI_PREFIX@", str(PREFIX))
        .replace("@AI_STATE_ROOT@", "/var/lib/ai-center")
    )

    unit = unit.replace("IPAddressDeny=any\n", "").replace(
        "IPAddressAllow=localhost\n", ""
    )
    Path("/etc/systemd/system/ai-center-base@.service").write_text(unit)
    shutil.copyfile(
        REPO / "ai_center/systemd/ai-center-qdrant.service.example",
        "/etc/systemd/system/ai-center-qdrant.service",
    )
    if not Path("/etc/ai-center/qdrant.yaml").exists():
        shutil.copyfile(
            REPO / "ai_center/config/qdrant.example.yaml", "/etc/ai-center/qdrant.yaml"
        )
    Path("/etc/ai-center/qdrant.yaml").chmod(0o644)
    shutil.copyfile(
        REPO / "ai_center/config/ai-center.cron.example",
        "/etc/ai-center/nightly.cron.example",
    )
    subprocess.run(
        [
            str(PREFIX / "api-venv/bin/python"),
            "-c",
            "from ai_center.settings import Settings; "
            "from ai_center.services.adapters.inference import Inference; "
            "Inference(Settings.from_env()).verify()",
        ],
        cwd=REPO,
        env=dict(os.environ, **{k: str(v) for k, v in values.items()}),
        check=True,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "step",
        choices=["init", "prefix", "odoo", "database", "runtime", "bridge"],
    )
    step = parser.parse_args().step
    if os.geteuid() != 0:
        raise SystemExit("Root is required")
    os.umask(0o077)
    if step == "init":
        initialize()
        return
    config = json.loads(CONFIG.read_text())
    if step == "prefix":
        managed(PREFIX)
    elif step == "odoo":
        configure_odoo(config)
    elif step == "database":
        print(config["database"])
    elif step == "runtime":
        runtime(config)
    elif step == "bridge":
        result = Path("/etc/ai-center/bootstrap/result.json")
        config.update(json.loads(result.read_text()))
        private_json(CONFIG, config)
        result.unlink()
        if STATE.exists():
            (STATE / "odoo.key").write_text(config["odoo_key"] + "\n")
            own(STATE / "odoo.key")
        registry(config)


if __name__ == "__main__":
    main()
