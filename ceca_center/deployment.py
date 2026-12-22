"""Host-side Docker Compose operations. Never mount the Docker socket in CECA."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from datetime import datetime, timezone

DATA = "/var/lib/ai-center/generic"
FILES = ("database.dump", "data.tar")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    if manifest["format"] != "ceca.compose.1":
        raise ValueError("Unsupported backup")
    for name in FILES:
        path = folder / name
        if path.is_symlink() or digest(path) != manifest["sha256"][name]:
            raise ValueError(f"Checksum mismatch: {name}")
    with tarfile.open(folder / "data.tar", "r:") as archive:
        for item in archive:
            if (not (item.isfile() or item.isdir()) or item.name.startswith("/")
                    or ".." in item.name.split("/") or "\\" in item.name):
                raise ValueError("Unsafe volume entry")
    return manifest


class Stack:
    def __init__(self):
        self.compose = ["docker", "compose"]
        self.config = json.loads(self.run("config", "--format", "json"))
        self.services = self.config["services"]
        self.db = self.services["db"]["environment"]
        self.api = self.services["api"]["environment"]
        if self.api.get("AI_DATA_DIR") != DATA:
            raise ValueError("Expected the standard CECA data volume")

    def run(self, *args, source=None, output=None):
        result = subprocess.run([*self.compose, *args], check=True, stdin=source,
                                stdout=output if output is not None else subprocess.PIPE)
        return result.stdout

    def database(self, tool, *args, **kwargs):
        return self.run("exec", "-T", "db", tool, "-U", self.db["POSTGRES_USER"],
                        "-d", self.db["POSTGRES_DB"], *args, **kwargs)

    def sql(self, statement):
        return self.database("psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-c", statement).decode().strip()

    def volume(self, *args, **kwargs):
        return self.run("run", "--rm", "--no-deps", "-T", "api", *args, **kwargs)

    def running(self):
        return set(self.run("ps", "--status", "running", "--services").decode().split())

    def offline(self):
        if "api" in self.running():
            raise ValueError("Stop the API and all writers before backup or restore")
        if self.sql("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()") != "0":
            raise ValueError("Database has other connections")

    def doctor(self):
        running = self.running()
        checks = {name: name in running for name in self.services}
        def probe(name, fn):
            try:
                checks[name] = bool(fn())
            except subprocess.CalledProcessError:
                checks[name] = False

        probe("postgres", lambda: self.sql("SELECT 1") == "1")
        probe("addons", lambda: self.sql("SELECT to_regclass('ai_modules')"))
        probe("worker", lambda: self.run("exec", "-T", "api", "python", "-c",
            "import os,fcntl\nf=open(os.environ['AI_DATA_DIR']+'/worker.lock','r')\n"
            "try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)\nexcept BlockingIOError: print(1)"
            ).strip() == b"1")
        probe("data", lambda: self.run("exec", "-T", "api", "python", "-c",
            "import os,shutil; p=os.environ['AI_DATA_DIR']; print(int(os.access(p,os.W_OK) and "
            "shutil.disk_usage(p).free >= int(os.getenv('AI_MIN_DISK_GB','1'))*2**30))").strip() == b"1")
        for path in ("live", "ready"):
            probe(path, lambda: self.run("exec", "-T", "api", "python", "-c",
                "import httpx;print(httpx.get('http://localhost:8000/health/" + path +
                "',trust_env=False,timeout=5).status_code)").strip() == b"200")
        if "webui" in self.services:
            probe("webui_gateway", lambda: self.run("exec", "-T", "webui", "python", "-c",
                "import requests; print(requests.get('http://chat-gateway:8081/v1/models',timeout=4).status_code)"
                ).strip() == b"200")
        return checks

    def backup(self, folder):
        self.offline()
        if folder.resolve().is_relative_to(Path.cwd().resolve()):
            raise ValueError("Choose a backup directory outside the checkout")
        folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        with (folder / FILES[0]).open("xb") as stream:
            self.database("pg_dump", "-Fc", "--no-owner", "--no-acl", output=stream)
        with (folder / FILES[0]).open("rb") as stream:
            self.run("exec", "-T", "db", "pg_restore", "--list", source=stream)
        with (folder / FILES[1]).open("xb") as stream:
            self.volume("tar", "-C", DATA, "-cf", "-", ".", output=stream)
        manifest = {"format": "ceca.compose.1", "created": datetime.now(timezone.utc).isoformat(),
                    "postgres": self.sql("SHOW server_version_num"),
                    "addons": json.loads(self.sql("SELECT coalesce(json_object_agg(name,version),'{}') FROM ai_modules WHERE enabled")),
                    "sha256": {name: digest(folder / name) for name in FILES}}
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
        return verify(folder)

    def restore(self, folder):
        manifest = verify(folder)
        self.offline()
        if int(self.sql("SHOW server_version_num")) // 10000 < int(manifest["postgres"]) // 10000:
            raise ValueError("Target PostgreSQL is older")
        if self.sql("SELECT count(*) FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' AND nspname NOT IN ('public','information_schema')") != "0" or self.sql(
                "SELECT count(*) FROM pg_class WHERE relnamespace='public'::regnamespace") != "0":
            raise ValueError("Restore requires an empty database")
        if self.volume("python", "-c", "import os;print(len(os.listdir(os.environ['AI_DATA_DIR'])))").strip() != b"0":
            raise ValueError("Restore requires an empty volume")
        with (folder / FILES[0]).open("rb") as stream:
            self.database("pg_restore", "--single-transaction", "--no-owner", "--no-acl", source=stream)
        with (folder / FILES[1]).open("rb") as stream:
            self.volume("tar", "-C", DATA, "--no-same-owner", "-xf", "-", source=stream)
        return manifest

    def deploy(self, backup_dir):
        if "webui" in self.running() and "webui" not in self.services:
            raise ValueError("Include compose.webui.yaml in COMPOSE_FILE for this deployment")
        if "webui" in self.services and not Path(self.config["secrets"]["chat_key"]["file"]).is_file():
            raise ValueError("Provision the gateway key before enabling the WebUI overlay")
        if backup_dir and (backup_dir.exists() or backup_dir.resolve().is_relative_to(Path.cwd().resolve())):
            raise ValueError("Use a new backup directory outside the checkout")
        self.run("up", "-d", "--wait", "db", output=sys.stderr)
        installed = self.sql("SELECT to_regclass('ai_modules')")
        if installed:
            if not backup_dir:
                raise ValueError("Existing installation requires --backup-dir NEW_PATH")
            self.run("stop", "api", output=sys.stderr)
            self.backup(backup_dir)
        self.run("build", "api", output=sys.stderr)
        self.volume("python", "-m", "ceca_center.modules", "upgrade", output=sys.stderr)
        self.run("up", "-d", "--no-build", "--wait", "--wait-timeout", "180", output=sys.stderr)
        return self.doctor()


def main(command, argv):
    parser = argparse.ArgumentParser(prog="ceca " + command)
    if command in ("backup", "restore"):
        parser.add_argument("directory", type=Path)
    if command == "deploy":
        parser.add_argument("--backup-dir", type=Path)
    args = parser.parse_args(argv)
    try:
        stack = Stack()
        if command == "doctor":
            data = stack.doctor()
        elif command == "deploy":
            data = stack.deploy(args.backup_dir)
        else:
            data = getattr(stack, command)(args.directory)
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc) if type(exc) is ValueError else f"{command} failed ({type(exc).__name__})")
    print(json.dumps(data, ensure_ascii=False))
    if command in ("doctor", "deploy") and not all(data.values()):
        raise SystemExit(1)

