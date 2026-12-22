"""Workspace credentials. Only trusted addon code can resolve a plaintext value."""
import json
from ceca_center.config import required_option
import stat
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError


class Secrets:
    def __init__(self, store):
        self.store = store
        self.keys = set()
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS ai_secrets (
                tenant TEXT, workspace TEXT, name TEXT, ciphertext BYTEA NOT NULL,
                PRIMARY KEY(tenant, workspace, name))""")

    def declare(self, name):
        if not name or name in self.keys:
            raise ValueError("Invalid secret declaration")
        self.keys.add(name)

    @staticmethod
    def cipher():
        try:
            path = Path(required_option("CECA_MASTER_KEY_FILE"))
            mode = path.stat().st_mode
            if not path.is_absolute() or not stat.S_ISREG(mode) or mode & 0o077:
                raise ValueError
            return Fernet(path.read_bytes().strip())
        except (KeyError, OSError, ValueError):
            raise ServiceError(503, "master_key_unavailable") from None

    def scope(self, env, name):
        if name not in self.keys:
            raise ServiceError(404, "unknown_secret")
        return env.tenant, env.workspace, name

    def resolve(self, env, name):
        env.current()
        scope = self.scope(env, name)
        with self.store.connect() as db:
            row = db.execute("""SELECT ciphertext FROM ai_secrets
                WHERE tenant=%s AND workspace=%s AND name=%s""", scope).fetchone()
        if not row:
            return None
        try:
            bound, value = json.loads(self.cipher().decrypt(bytes(row[0])))
            if tuple(bound) != scope:
                raise InvalidToken
            return value
        except (InvalidToken, ValueError):
            raise ServiceError(503, "invalid_secret") from None

    def manage(self, env, name, action, value=None):
        ctx = env.current()
        require(ctx, "secret_admin", env.workspace)
        scope = self.scope(env, name)
        with self.store.atomic() as db:
            if action == "status":
                return {"configured": self.resolve(env, name) is not None}
            if action == "set":
                if not isinstance(value, str) or not value.strip() or len(value) > 8192:
                    raise ServiceError(422, "invalid_secret")
                encrypted = self.cipher().encrypt(json.dumps([scope, value]).encode())
                db.execute("""INSERT INTO ai_secrets VALUES (%s,%s,%s,%s)
                    ON CONFLICT(tenant,workspace,name) DO UPDATE SET ciphertext=excluded.ciphertext""",
                    (*scope, encrypted))
            elif action == "delete":
                db.execute("DELETE FROM ai_secrets WHERE tenant=%s AND workspace=%s AND name=%s", scope)
            else:
                raise ServiceError(422, "invalid_secret_action")
            self.store.event(db, dict(ctx, stage="secret_" + action, sanitized_record_refs=[name],
                payload=json.dumps({"company_id": env.workspace})), "succeeded")
        return {"name": name, "action": action}

