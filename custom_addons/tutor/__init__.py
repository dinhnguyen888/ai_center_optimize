"""A tutor with durable conversations and an explicit, user-confirmed write."""
from fastapi import APIRouter
from pydantic import Field

from ceca_center.addons.ai_base import Agent, AgentInput, Tool, register_agent
from ceca_center.routes.common import Input, authenticated


class TopicRef(Input):
    topic_id: str = Field(min_length=1, max_length=36)


class Rename(TopicRef):
    title: str = Field(min_length=1, max_length=200)


class Confirmation(Input):
    arguments: Rename
    confirmation: str | None = Field(default=None, min_length=32, max_length=100)


class TutorInput(AgentInput):
    topic_id: str = Field(min_length=1, max_length=36)


class EducationAgent(Agent):
    _name = "education.tutor"
    prompt = "education.tutor_prompt"
    tools = ("education.search",)
    memory = True
    schema = TutorInput

    async def prepare(self, args, read):
        title = await read("education.search", {"topic_id": args.topic_id})
        return f"Chủ đề: {title}\n{args.question}"


def register(app, registry):
    routes = APIRouter(prefix="/api/v1/tutor/{workspace}", tags=["Tutor"])
    tools = registry.ai.tools

    def search(env, args):
        return env["study.topic"].methods.prompt_title(args.topic_id)

    def rename(env, args):
        env["study.topic"].write(args.topic_id, {"title": args.title})
        return {"id": args.topic_id, "title": args.title}

    tools.add(Tool("education.search", TopicRef, search, "service_user"))
    tools.add(Tool("education.rename", Rename, rename, "service_user", write=True))
    registry.ai.prompt("education.tutor_prompt",
        "Bạn là trợ giảng. Giải thích theo chủ đề, kèm một ví dụ ngắn."
    )
    register_agent(registry, EducationAgent)

    @routes.post("/ask")
    async def ask(workspace: str, body: TutorInput, ctx=authenticated):
        return await registry.ai.call(registry.env(ctx, workspace), "agent", "education.tutor",
                                      body.model_dump())

    @routes.post("/rename")
    def rename_topic(workspace: str, body: Confirmation, ctx=authenticated):
        return tools.execute(registry.env(ctx, workspace), "education.rename",
                             body.arguments.model_dump(), confirmation=body.confirmation)

    app.include_router(routes)
