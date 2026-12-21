"""Explicit, single-use confirmations for transactional PostgreSQL tools."""
import hashlib
import inspect
import json
import secrets
import time
from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError


@dataclass(frozen=True)
class Tool:
    name: str
    schema: type[BaseModel]
    handler: object
    role: str
    write: bool = False
    version: str = "1"

    def validate(self, env, data):
        ctx = env.current()
        require(ctx, self.role, env.workspace)
        try:
            args = self.schema.model_validate(data, strict=True, extra="forbid")
        except ValidationError:
            raise ServiceError(422, "invalid_tool_input") from None
        return ctx, args


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Tools:
    def __init__(self, store):
        self.store = store
        self.items = {}
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS ai_tool_confirmations (
                token_hash TEXT PRIMARY KEY, tenant TEXT NOT NULL, workspace TEXT NOT NULL,
                subject TEXT NOT NULL, tool TEXT NOT NULL, payload_hash TEXT NOT NULL,
                expires DOUBLE PRECISION NOT NULL)""")

    def add(self, tool):
        if (not tool.name or not tool.role or tool.name in self.items
                or not issubclass(tool.schema, BaseModel) or not callable(tool.handler)
                or inspect.iscoroutinefunction(tool.handler)):
            raise ValueError(f"Invalid or duplicate synchronous tool: {tool.name}")
        self.items[tool.name] = tool

    def cleanup(self):
        with self.store.connect() as db:
            db.execute("DELETE FROM ai_tool_confirmations WHERE expires<=%s", (time.time(),))

    def execute(self, env, name, data, *, confirmation=None):
        tool = self.items.get(name)
        if not tool or env.registry.ai.tools is not self:
            raise ServiceError(404, "tool_not_found")
        if not tool.write:
            with self.store.atomic() as db:
                db.execute("SET TRANSACTION READ ONLY")
                ctx, args = tool.validate(env, data)
                result = tool.handler(env, args)
            with self.store.connect() as db:
                self.store.event(db, dict(ctx, stage="tool_read", sanitized_record_refs=[name],
                                         payload=json.dumps({"company_id": env.workspace})), "succeeded")
            return result
        with self.store.atomic() as db:
            ctx, args = tool.validate(env, data)
            normalized = args.model_dump(mode="json")
            payload = digest(json.dumps([tool.version, normalized], sort_keys=True, allow_nan=False))
            scope = (env.tenant, env.workspace, env.subject, name, payload)
            if confirmation is None:
                token = secrets.token_urlsafe(32)
                expires = time.time() + 120
                db.execute("INSERT INTO ai_tool_confirmations VALUES(%s,%s,%s,%s,%s,%s,%s)",
                           (digest(token), *scope, expires))
                return {"confirmation": token, "expires": expires, "tool": name, "arguments": normalized}
            used = db.execute("""DELETE FROM ai_tool_confirmations
                WHERE token_hash=%s AND tenant=%s AND workspace=%s AND subject=%s
                AND tool=%s AND payload_hash=%s AND expires>%s RETURNING token_hash""",
                (digest(confirmation), *scope, time.time())).fetchone()
            if not used:
                raise ServiceError(409, "confirmation_invalid")
            result = tool.handler(env, args)
            self.store.event(db, dict(ctx, stage="tool_write", sanitized_record_refs=[name],
                                      payload=json.dumps({"company_id": env.workspace})), "succeeded")
            return result
