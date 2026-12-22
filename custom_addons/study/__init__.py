"""Private study topics with an optional teacher-only note."""

from uuid import UUID

from fastapi import APIRouter
from pydantic import Field as Limit

from ceca_center.orm import Computed, Field, Many2many, Many2one, Model, One2many
from ceca_center.routes.common import Input, authenticated


class Topic(Model):
    _name = "study.topic"
    _acl = {
        "service_user": {"create", "read", "write", "unlink"},
        "document_admin": {"read"},
    }
    _workspace_rules = {"document_admin": {"read"}}

    title = Field(required=True)
    teacher_note = Field(groups=("document_admin",))
    exercises = One2many("study.exercise", "topic_id")
    tags = Many2many("study.tag")

    def prompt_title(self, topic_id):
        return self.records.read(topic_id)["title"]


class Exercise(Model):
    _name = "study.exercise"
    _constraints = {
        "negative_minutes": (("minutes",), lambda minutes: minutes >= 0),
        "blank_question": (("question",), lambda question: bool(question.strip())),
    }
    _acl = Topic._acl
    topic_id = Many2one("study.topic", required=True)
    question = Field(required=True)
    minutes = Field(int, required=True)
    seconds = Computed(("minutes",), lambda minutes: minutes * 60)


class Tag(Model):
    _name = "study.tag"
    _acl = Topic._acl
    label = Field(required=True)


class NewTopic(Input):
    title: str = Limit(min_length=1, max_length=200)


class TopicRef(Input):
    topic_id: str = Limit(min_length=1, max_length=36)


def register(app, registry):
    registry.config.declare("study.include_rag", False, role="document_admin")
    registry.model(Topic)
    registry.model(Exercise)
    registry.model(Tag)
    revision = registry.service("education.revision")
    routes = APIRouter(prefix="/api/v1/study/{workspace}", tags=["study"])

    def topic_title(env, args):
        return env["study.topic"].methods.prompt_title(args.topic_id)

    def prompt(env, args):
        return revision(args.title)

    async def practice(env, args):
        title = await registry.ai.call(env, "tool", "study.title", args.model_dump())
        question = await registry.ai.call(env, "prompt", "study.prompt", {"title": title})
        from starlette.concurrency import run_in_threadpool

        rag = await run_in_threadpool(registry.config.get_param, env, "study.include_rag")
        return await registry.ai.call(env, "agent", "chat.answer", {"question": question, "rag": rag})

    @routes.put("/settings/rag")
    def set_rag(workspace: str, enabled: bool, ctx=authenticated):
        env = registry.env(ctx, workspace)
        registry.config.set_param(env, "study.include_rag", enabled)
        return {"enabled": enabled}

    registry.ai.add("tool", "study.title", TopicRef, topic_title, role="service_user")
    registry.ai.add("prompt", "study.prompt", NewTopic, prompt, role="service_user")
    registry.ai.add("workflow", "study.practice", TopicRef, practice, role="service_user")

    @routes.post("/topics", status_code=201)
    def create(workspace: str, body: NewTopic, ctx=authenticated):
        env = registry.env(ctx, workspace)
        return {"id": env["study.topic"].create(body.model_dump())}

    @routes.get("/topics")
    def topics(workspace: str, ctx=authenticated):
        return registry.env(ctx, workspace)["study.topic"].search()

    @routes.post("/topics/{topic_id}/practice")
    async def generate(workspace: str, topic_id: UUID, ctx=authenticated):
        return await registry.ai.call(registry.env(ctx, workspace), "workflow", "study.practice",
                                      {"topic_id": str(topic_id)})

    app.include_router(routes)
