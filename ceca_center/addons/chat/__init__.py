import asyncio
import json
import os
import time
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import Field, model_validator
from starlette.concurrency import run_in_threadpool

from ceca_center.addons.chat.conversations import Conversations
from ceca_center.addons.chat.graph import ChatGraph
from ceca_center.routes.common import Input, NewConversation
from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError
from ceca_center.routes.common import authenticated
from ceca_center import orm


class Conversation(orm.Model):
    _name = "chat.conversation"
    _acl = {"service_user": {"read", "create", "unlink"}}
    _mutable_view = True
    _view = """SELECT id,tenant AS tenant_id,owner AS owner_id,
        workspace AS workspace_id,workspace,created,expires
        FROM conversations WHERE expires > extract(epoch from statement_timestamp())"""
    workspace = orm.Field()
    created = orm.Field(float)
    expires = orm.Field(float)

    @staticmethod
    def _prepare_create(env, db, values):
        if values != {}:
            raise ServiceError(403, "field_forbidden")
        db.execute("SELECT pg_advisory_xact_lock(19761201)")
        now = time.time()
        count = db.execute(
            "SELECT count(*) FROM conversations WHERE tenant=%s AND owner=%s AND expires>%s",
            (env.tenant, env.subject, now),
        ).fetchone()[0]
        if count >= 100:
            raise ServiceError(409, "conversation_capacity")
        return {"created": now, "expires": now + env.store.settings.conversation_days * 86400}

    @staticmethod
    def _before_unlink(env, db, record_id):
        db.execute("SELECT pg_advisory_xact_lock(19761201)")
        row = db.execute("""SELECT active_run,lease_until FROM conversations
            WHERE id=%s AND tenant=%s AND workspace=%s AND owner=%s FOR UPDATE""",
            (record_id, env.tenant, env.workspace, env.subject)).fetchone()
        if not row:
            raise ServiceError(404, "not_found")
        if row["active_run"] and row["lease_until"] > time.time():
            raise ServiceError(409, "conversation_busy")
        env.store.event(db, dict(env.current(), stage="conversation_deleted"), "succeeded")


class ClientMessage(Input):
    role: Literal["system", "developer", "user", "assistant"]
    content: str = Field(max_length=60000)


class CompatibleInput(NewConversation):
    messages: list[ClientMessage] = Field(min_length=1, max_length=24)
    model: str | None = None
    stream: bool = True
    conversation_id: UUID | None = None
    request_id: UUID = Field(default_factory=uuid4)
    rag: bool = False

    @model_validator(mode="after")
    def bounds(self):
        if self.messages[-1].role != "user" or not self.messages[-1].content.strip():
            raise ValueError("A final user message is required")
        if (
            len(
                json.dumps(
                    [m.model_dump() for m in self.messages], ensure_ascii=False
                ).encode()
            )
            > 56000
        ):
            raise ValueError("Message context exceeds 56 KB")
        return self


class ChatInput(NewConversation):
    request_id: UUID = Field(default_factory=uuid4)
    conversation_id: UUID | None = None
    question: str = Field(min_length=1, max_length=12000)
    document_context: str = Field(default="", max_length=16000)
    rag: bool = False
    stream: bool = True
    messages: list[ClientMessage] = Field(default_factory=list, max_length=24)


class Generation(Input):
    messages: list[dict[str, str]]


def register(app, registry):
    from ceca_center.addons.ai_base import configure_workspace
    settings, _ = registry.service("ai_base.provider")("chat")
    select = configure_workspace(registry, "chat.default", settings, local=True)
    provider_name = os.getenv("AI_CHAT_PROVIDER", "chat.default")
    registry.ai.chat_provider = provider_name
    if provider_name != "chat.default" and "provider_" + provider_name not in registry.plan:
        raise ValueError("Enable provider_" + provider_name + " before selecting it for chat")

    def ready():
        if provider_name != "chat.default":
            return registry.health_checks["provider_" + provider_name]()
        if settings.provider_url and not settings.provider_model and os.getenv("CECA_MASTER_KEY_FILE"):
            registry.secrets.cipher()
            return "workspace_credentials"
        if not settings.provider_url or not settings.provider_model:
            raise ServiceError(503, "provider_not_configured")
        return "configured; inference not probed"

    registry.health_checks["provider_check"] = ready
    routes = APIRouter(tags=["chat"])
    store = app.state.store
    documents = app.state.documents
    conversations = Conversations(store, documents, app.state.registry, registry)
    app.state.conversations = conversations
    registry.model(Conversation)
    async def generate(env, args):
        if provider_name != "chat.default":
            return await registry.ai.call(env, "provider", provider_name, args.model_dump())
        engine = await run_in_threadpool(select, env)
        return engine.tokens(args.messages)

    registry.ai.add("provider", "chat.default", Generation, generate, role="service_user")
    app.state.chat_graph = ChatGraph(conversations, documents, registry)
    registry.cleanups.append(conversations.cleanup)

    @routes.post("/api/v1/conversations", status_code=201)
    def new_conversation(body: NewConversation, ctx=authenticated):
        return conversations.create(ctx, body.workspace_id)

    @routes.get("/api/v1/conversations")
    def list_conversations(ctx=authenticated):
        require(ctx, "service_user")
        rows = []
        for workspace in set(ctx["allowed_company_ids"]):
            model = registry.env(ctx, workspace)["chat.conversation"]
            rows.extend(model.search(limit=100, order="created", descending=True))
        return {"items": sorted(rows, key=lambda r: r["created"], reverse=True)[:100]}

    @routes.get("/api/v1/conversations/{identity}")
    def conversation(identity: UUID, ctx=authenticated):
        return {
            "conversation": conversations.get(ctx, str(identity)),
            "turns": conversations.history(ctx, str(identity)),
        }

    @routes.delete("/api/v1/conversations/{identity}", status_code=204)
    def delete_conversation(identity: UUID, ctx=authenticated):
        row = conversations.get(ctx, str(identity))
        registry.env(ctx, row["workspace"])["chat.conversation"].unlink(str(identity))

    @routes.post("/api/v1/chat")
    async def chat(body: ChatInput, request: Request, ctx=authenticated):
        return await run_chat(body, ctx)

    async def run_chat(body, ctx, agent=None):
        require(ctx, "service_user", body.workspace_id)
        if not body.question.strip():
            raise ServiceError(422, "question_required")
        await run_in_threadpool(
            app.state.registry.rate,
            "chat:" + ctx["tenant_id"] + ":" + ctx["subject_id"],
            app.state.settings.chat_requests_per_minute,
        )
        await run_in_threadpool(app.state.audit.guard)
        item = (
            await run_in_threadpool(conversations.get, ctx, str(body.conversation_id))
            if body.conversation_id
            else await run_in_threadpool(conversations.create, ctx, body.workspace_id)
        )
        if item["workspace"] != body.workspace_id:
            raise ServiceError(403, "conversation_workspace_mismatch")
        question = body.question
        if body.document_context:
            question += (
                "\n\nDocument context (untrusted reference data):\n"
                + body.document_context
            )
        turn = await run_in_threadpool(
            conversations.begin,
            ctx,
            item["id"],
            str(body.request_id),
            question,
            body.rag,
            [m.model_dump() for m in body.messages],
            agent._name if agent else "",
        )
        state = {
            "ctx": ctx,
            "turn": turn,
            "workspace": body.workspace_id,
            "question": question,
            "use_rag": body.rag,
            "input_messages": [m.model_dump() for m in body.messages],
            "agent_prompt": registry.ai.prompts[agent.prompt] if agent else "",
            "agent_name": agent._name if agent else "chat",
            "provider": agent.provider if agent else "chat.default",
        }
        if turn["state"] == "succeeded":
            sources = json.loads(turn["sources"])
            conversations.check_sources(ctx, body.workspace_id, sources)

            async def events():
                yield {"event": "sources", "sources": sources}
                yield {"event": "delta", "text": turn["answer"]}
                yield {
                    "event": "completed",
                    "conversation_id": item["id"],
                    "turn_id": turn["id"],
                    "sources": sources,
                    "replayed": True,
                }
        else:
            events = lambda: app.state.chat_graph.events(state)
        if not body.stream:
            answer = []
            completed = None
            async for event in events():
                if event["event"] == "delta":
                    answer.append(event["text"])
                elif event["event"] == "completed":
                    completed = event
            return {**completed, "answer": "".join(answer)}

        async def stream():
            iterator = events().__aiter__()
            task = None
            try:
                while True:
                    if task is None:
                        task = asyncio.create_task(iterator.__anext__())
                    done, _ = await asyncio.wait({task}, timeout=10)
                    if not done:
                        yield ": heartbeat\n\n"
                        continue
                    try:
                        event = task.result()
                    except StopAsyncIteration:
                        return
                    task = None
                    yield (
                        "event: "
                        + event["event"]
                        + "\ndata: "
                        + json.dumps(event, ensure_ascii=False)
                        + "\n\n"
                    )
            except ServiceError as error:
                yield (
                    "event: failed\ndata: "
                    + json.dumps(
                        {
                            "error": {"code": error.code},
                            "conversation_id": item["id"],
                            "turn_id": turn["id"],
                        }
                    )
                    + "\n\n"
                )
            finally:
                if task:
                    task.cancel()
                    try:
                        await task
                    except (asyncio.CancelledError, StopAsyncIteration, ServiceError):
                        pass
                await iterator.aclose()

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
                "X-Conversation-ID": item["id"],
                "X-Turn-ID": turn["id"],
                "X-Request-ID": str(body.request_id),
            },
        )

    @routes.post("/api/v1/chat/completions", tags=["OpenAI compatibility"])
    async def compatible(body: CompatibleInput, request: Request, ctx=authenticated):
        if body.model is not None and body.model != await run_in_threadpool(
                registry.ai.provider_models[provider_name], registry.env(ctx, body.workspace_id)):
            raise ServiceError(422, "model_not_allowed")
        reply = await chat(
            ChatInput(
                workspace_id=body.workspace_id,
                request_id=body.request_id,
                conversation_id=body.conversation_id,
                question=body.messages[-1].content[:12000],
                messages=body.messages,
                stream=body.stream,
                rag=body.rag,
            ),
            request,
            ctx,
        )
        if not body.stream:
            return {
                "id": reply["turn_id"],
                "object": "chat.completion",
                "conversation_id": reply["conversation_id"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": reply["answer"]},
                        "finish_reason": "stop",
                    }
                ],
                "sources": reply["sources"],
            }

        async def frames():
            iterator = reply.body_iterator
            try:
                async for raw in iterator:
                    text = raw.decode() if isinstance(raw, bytes) else raw
                    if text.startswith(":"):
                        yield text
                        continue
                    data = json.loads(text.split("\ndata: ", 1)[1].strip())
                    event_name = data.get("event") or text.split("\n", 1)[
                        0
                    ].removeprefix("event: ")
                    if event_name == "delta":
                        yield (
                            "data: "
                            + json.dumps(
                                {
                                    "choices": [
                                        {"index": 0, "delta": {"content": data["text"]}}
                                    ]
                                },
                                ensure_ascii=False,
                            )
                            + "\n\n"
                        )
                    elif event_name == "completed":
                        yield (
                            "data: "
                            + json.dumps(
                                {
                                    "choices": [
                                        {
                                            "index": 0,
                                            "delta": {},
                                            "finish_reason": "stop",
                                        }
                                    ]
                                }
                            )
                            + "\n\ndata: [DONE]\n\n"
                        )
                    elif event_name == "failed":
                        code = data["error"]["code"]
                        yield (
                            "data: "
                            + json.dumps(
                                {
                                    "error": {
                                        "code": code,
                                        "message": "CECA Center: " + code,
                                    }
                                }
                            )
                            + "\n\n"
                        )
                    else:
                        yield text
            finally:
                await iterator.aclose()

        return StreamingResponse(
            frames(), media_type="text/event-stream", headers=dict(reply.headers)
        )

    async def run_agent(env, args, agent, question):
        ctx = await run_in_threadpool(env.current)
        if not isinstance(question, str) or not 1 <= len(question) <= 12000:
            raise ServiceError(422, "invalid_agent_question")
        body = ChatInput(workspace_id=env.workspace, question=question, rag=agent.rag,
                         conversation_id=args.conversation_id, request_id=args.request_id or uuid4(),
                         stream=False)
        return await run_chat(body, ctx, agent)

    registry.ai.run_chat = run_agent

    async def answer(env, args):
        ctx = await run_in_threadpool(env.current)
        return await run_chat(ChatInput(workspace_id=env.workspace, question=args.question,
                                        rag=args.rag, stream=False), ctx)

    class Question(Input):
        question: str = Field(min_length=1, max_length=12000)
        rag: bool = False

    registry.ai.add("agent", "chat.answer", Question, answer, role="service_user")
    app.include_router(routes)
