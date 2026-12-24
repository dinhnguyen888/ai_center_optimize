"""One model decision, one read-only tool, one server-rendered result."""

import asyncio
import re

from starlette.concurrency import run_in_threadpool

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError
from .agents import Agent, AgentInput


class ReadAgent(Agent):
    """Opt in to routing on the current question only. Matchers must be pure."""

    def matches(self, question):
        return False

    def validate_call(self, question, tool, args):
        """Reject arguments not grounded in the question before executing the handler."""

    def render(self, tool, result):
        raise NotImplementedError


class NativePlan:
    def __init__(self, catalog, agent):
        if (agent.rag or agent.memory or agent.schema is not AgentInput
                or type(agent).prepare is not Agent.prepare or type(agent).render is ReadAgent.render
                or not 1 <= len(agent.tools) <= 8 or agent._name == "chat"):
            raise ValueError("Invalid native read agent")
        self.agent = agent
        self.tools = {}
        self.schemas = []
        for key in agent.tools:
            tool = catalog.tools.items[key]
            alias = key.replace(".", "__")
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", alias) or alias in self.tools or tool.write:
                raise ValueError("Invalid native tool name or mode")
            schema = tool.schema.model_json_schema()
            schema["additionalProperties"] = False
            self.tools[alias] = tool
            self.schemas.append({"type": "function", "function": {
                "name": alias, "description": schema.pop("description", key), "parameters": schema,
            }})

    def authorize(self, ctx, workspace):
        require(ctx, "service_user", workspace)
        require(ctx, self.agent.role, workspace)
        for tool in self.tools.values():
            require(ctx, tool.role, workspace)

    async def decide(self, env, provider, messages):
        catalog = env.registry.ai
        self.authorize(await run_in_threadpool(env.current), env.workspace)
        catalog.policy.check(provider)
        select = catalog.tool_providers.get(provider)
        if not select:
            raise ServiceError(503, "native_tools_unsupported")
        engine = await run_in_threadpool(select, env)
        if not hasattr(engine, "choose_tool"):
            raise ServiceError(503, "native_tools_unsupported")
        alias, args = await engine.choose_tool(messages, self.schemas)
        tool = self.tools.get(alias)
        if not tool or tool.write or catalog.tools.items.get(tool.name) is not tool:
            raise ServiceError(403, "tool_forbidden")
        return tool, args

    async def run(self, env, question, decision):
        tool, args = decision

        def read():
            self.authorize(env.current(), env.workspace)
            tools = env.registry.ai.tools
            return tools.execute(
                env, tool.name, args,
                validate_read=lambda values: self.agent.validate_call(question, tool.name, values),
            )

        try:
            async with asyncio.timeout(env.store.settings.tool_timeout_seconds):
                result = await asyncio.to_thread(read)
        except TimeoutError:
            raise ServiceError(504, "tool_deadline") from None
        self.authorize(await run_in_threadpool(env.current), env.workspace)
        answer = self.agent.render(tool.name, result)
        if not isinstance(answer, str) or not answer.strip() or len(answer.encode()) > 128000:
            raise ServiceError(502, "invalid_tool_answer")
        return answer


def route(catalog, question, ctx, workspace):
    matches = [plan for plan in catalog.native_agents.values() if plan.agent.matches(question)]
    if len(matches) > 1:
        raise ServiceError(409, "ambiguous_agent")
    if matches:
        matches[0].authorize(ctx, workspace)
        return matches[0].agent
