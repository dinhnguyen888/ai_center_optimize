"""Server-defined agents. A model response cannot select arbitrary Python methods."""
from uuid import UUID

from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from ceca_center.models.schemas import ServiceError


class AgentInput(BaseModel):
    question: str = Field(min_length=1, max_length=12000)
    conversation_id: UUID | None = None
    request_id: UUID | None = None


class Agent:
    provider = "chat.default"
    tools = ()
    memory = False
    rag = False
    role = "service_user"
    schema = AgentInput

    async def prepare(self, args, read):
        return args.question


def register_agent(registry, agent_class):
    from .native import ReadAgent, NativePlan

    agent = agent_class()
    catalog = registry.ai
    name = agent._name
    if not isinstance(agent, Agent) or not issubclass(agent.schema, AgentInput):
        raise TypeError(name)
    if ("provider", agent.provider) not in catalog.entries or agent.prompt not in catalog.prompts:
        raise ValueError(f"Missing prompt or provider for {name}")
    catalog.policy.check(catalog.chat_provider if agent.provider == "chat.default" else agent.provider)
    if not hasattr(catalog, "run_chat"):
        raise ValueError(f"{name} requires chat")
    for key in agent.tools:
        if key not in catalog.tools.items or catalog.tools.items[key].write:
            raise ValueError(f"Agent tools must be registered read tools: {key}")
    native = NativePlan(catalog, agent) if isinstance(agent, ReadAgent) else None

    async def run(env, args):
        if args.conversation_id and not agent.memory:
            raise ServiceError(422, "agent_memory_disabled")
        budget = 8

        async def read(key, values):
            nonlocal budget
            if key not in agent.tools:
                raise ServiceError(403, "tool_forbidden")
            budget -= 1
            if budget < 0:
                raise ServiceError(429, "tool_budget_exceeded")
            return await run_in_threadpool(catalog.tools.execute, env, key, values)

        question = await agent.prepare(args, read)
        return await catalog.run_chat(env, args, agent, question)

    catalog.add("agent", name, agent.schema, run, role=agent.role)
    catalog.agent_prompts[name] = agent.prompt
    if native:
        catalog.native_agents[name] = native
