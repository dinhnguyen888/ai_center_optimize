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

from . import persistence as queries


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
            queries.initialize_tools(db)

    def add(self, tool):
        if (
            not tool.name
            or not tool.role
            or tool.name in self.items
            or not issubclass(tool.schema, BaseModel)
            or not callable(tool.handler)
            or inspect.iscoroutinefunction(tool.handler)
        ):
            raise ValueError(f"Invalid or duplicate synchronous tool: {tool.name}")
        self.items[tool.name] = tool

    def cleanup(self):
        with self.store.connect() as db:
            queries.expire_confirmations(db, time.time())

    def execute(self, env, name, data, *, confirmation=None, validate_read=None):
        tool = self.items.get(name)
        if not tool or env.registry.ai.tools is not self:
            raise ServiceError(404, "tool_not_found")
        if not tool.write:
            with self.store.atomic() as db:
                queries.read_only(db)
                ctx, args = tool.validate(env, data)
                if validate_read:
                    validate_read(args)
                result = tool.handler(env, args)
            with self.store.connect() as db:
                self.store.event(
                    db,
                    dict(
                        ctx,
                        stage="tool_read",
                        sanitized_record_refs=[name],
                        payload=json.dumps({"company_id": env.workspace}),
                    ),
                    "succeeded",
                )
            return result
        if validate_read:
            raise ServiceError(403, "tool_forbidden")
        with self.store.atomic() as db:
            ctx, args = tool.validate(env, data)
            normalized = args.model_dump(mode="json")
            payload = digest(
                json.dumps([tool.version, normalized], sort_keys=True, allow_nan=False)
            )
            scope = (env.tenant, env.workspace, env.subject, name, payload)
            if confirmation is None:
                token = secrets.token_urlsafe(32)
                expires = time.time() + 120
                queries.save_confirmation(db, digest(token), scope, expires)
                return {
                    "confirmation": token,
                    "expires": expires,
                    "tool": name,
                    "arguments": normalized,
                }
            used = queries.consume_confirmation(db, digest(confirmation), scope, time.time())
            if not used:
                raise ServiceError(409, "confirmation_invalid")
            result = tool.handler(env, args)
            self.store.event(
                db,
                dict(
                    ctx,
                    stage="tool_write",
                    sanitized_record_refs=[name],
                    payload=json.dumps({"company_id": env.workspace}),
                ),
                "succeeded",
            )
            return result
