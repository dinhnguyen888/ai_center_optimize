"""Server-selected AI operations. Capability names are never dispatched from model text."""

import inspect
from dataclasses import dataclass

from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError
from ceca_center.provider_policy import ProviderPolicy

KINDS = {"prompt", "provider", "rag", "tool", "agent", "workflow"}


@dataclass(frozen=True)
class Capability:
    schema: type[BaseModel]
    handler: object
    role: str

    async def invoke(self, env, data):
        ctx = await run_in_threadpool(env.current)
        require(ctx, self.role, env.workspace)
        try:
            args = self.schema.model_validate(data, strict=True, extra="forbid")
        except ValidationError:
            raise ServiceError(422, "invalid_capability_input") from None
        if inspect.iscoroutinefunction(self.handler):
            return await self.handler(env, args)
        return await run_in_threadpool(self.handler, env, args)


class Catalog:
    def __init__(self):
        self.policy = ProviderPolicy.read()
        self.chat_provider = "chat.default"
        self.entries = {}
        self.prompts = {}
        self.provider_models = {}
        self.tool_providers = {}
        self.native_agents = {}

    def prompt(self, key, text):
        if not key or key in self.prompts or not isinstance(text, str) or not text.strip():
            raise ValueError(f"Invalid or duplicate prompt: {key}")
        self.prompts[key] = text

    def add(self, kind, name, schema, handler, *, role):
        key = (kind, name)
        if kind not in KINDS or key in self.entries or not role or not name:
            raise ValueError(f"Invalid or duplicate capability: {key}")
        if not issubclass(schema, BaseModel) or not callable(handler):
            raise TypeError(name)
        if kind == "tool":
            from .tools import Tool

            self.tools.add(Tool(name, schema, handler, role))
        self.entries[key] = Capability(schema, handler, role)

    async def call(self, env, kind, name, data):
        if kind == "provider":
            target = self.chat_provider if name == "chat.default" else name
            self.policy.check(target)
            if self.policy.models is not None:
                resolver = self.provider_models.get(target)
                if resolver is None:
                    raise ServiceError(403, "provider_model_forbidden")
                self.policy.check(target, model=await run_in_threadpool(resolver, env) or "")
        if kind == "tool" and name in self.tools.items:
            if self.tools.items[name].write:
                raise ServiceError(403, "confirmation_required")
            return await run_in_threadpool(self.tools.execute, env, name, data)
        operation = self.entries.get((kind, name))
        if operation is None or env.registry.ai is not self:
            raise ServiceError(404, "capability_not_found")
        return await operation.invoke(env, data)
