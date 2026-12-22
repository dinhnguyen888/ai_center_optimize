"""Run explicitly from checkout on a Docker host. Uses only newly allocated projects."""
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile


def smoke():
    prefix = "ceca-test-" + secrets.token_hex(6)
    projects = [prefix + "-source", prefix + "-target"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        runtime = root / "runtime.env"
        runtime.write_text("AI_DATA_DIR=/var/lib/ai-center/generic\n"
            "AI_REGISTRY=/var/lib/ai-center/generic/clients.json\nAI_ADDONS=study_review\n"
            "AI_PROVIDER_URL=http://127.0.0.1:9999/v1\nAI_PROVIDER_MODEL=staging-only\n", encoding="utf8")
        env = dict(os.environ, COMPOSE_FILE="compose.yaml", POSTGRES_PASSWORD=secrets.token_urlsafe(32),
                   AI_ENV_FILE=str(runtime), CECA_DB_NAME="ceca_center", CECA_API_PORT="0")
        def run(*args, fail=False):
            result = subprocess.run(args, env=env, stdout=subprocess.PIPE)
            if bool(result.returncode) != fail:
                raise RuntimeError(f"unexpected exit status {result.returncode} from {args[0]}")
            return result.stdout.decode("utf8").strip()

        def compose(*args):
            return run("docker", "compose", *args)

        def cli(*args, **kwargs):
            return run(sys.executable, "-m", "ceca_center.cli", *args, **kwargs)

        def sql(statement):
            return compose("exec", "-T", "db", "psql", "-U", "ceca_center", "-XAt",
                           "-v", "ON_ERROR_STOP=1", "-c", statement)

        folder = str(root / "snapshot")
        marker = "Tiếng Việt 日本語"
        filename = "/var/lib/ai-center/generic/restore-probe"
        try:
            env["COMPOSE_PROJECT_NAME"] = projects[0]
            print(cli("deploy"))
            sql(f"CREATE TABLE probe(value text); INSERT INTO probe VALUES ('{marker}')")
            compose("exec", "-T", "api", "python", "-c",
                    f"from pathlib import Path; Path('{filename}').write_text('{marker}', encoding='utf8')")
            cli("backup", folder, fail=True)
            compose("stop", "api")
            cli("backup", folder)
            env["COMPOSE_PROJECT_NAME"] = projects[1]
            compose("up", "-d", "--wait", "db")
            run("docker", "tag", projects[0] + "-api", projects[1] + "-api")
            cli("restore", folder)
            cli("restore", folder, fail=True)
            compose("up", "-d", "--no-build", "--wait", "api")
            print(cli("doctor"))
            if sql("SELECT value FROM probe") != marker or compose("exec", "-T", "api", "cat", filename) != marker:
                raise RuntimeError("Restored data mismatch")
            print("PostgreSQL and volume round trip OK")
        finally:
            for project in projects:
                env["COMPOSE_PROJECT_NAME"] = project
                compose("down", "--volumes", "--rmi", "local")


if __name__ == "__main__":
    smoke()

