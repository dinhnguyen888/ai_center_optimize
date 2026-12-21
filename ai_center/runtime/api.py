import asyncio
import json
import time
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from ai_center.auth import require
from ai_center.models.schemas import ServiceError
from ai_center.routes.dependencies import context
from ai_center.services.orchestration.worker import check_resources
from ai_center.services.tools.training_samples import redact

authenticated = Depends(context)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewConversation(Input):
    workspace_id: str = Field(default="default", min_length=1, max_length=100)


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


class KnowledgeInput(NewConversation):
    title: str = Field(min_length=1, max_length=200)
    markdown: str = Field(min_length=1, max_length=48000)
    source: str = Field(min_length=1, max_length=1000)
    license: str = Field(min_length=1, max_length=200)
    request_id: UUID = Field(default_factory=uuid4)


class Feedback(Input):
    rating: Literal[-1, 1]
    correction: str = Field(default="", max_length=16000)
    consent: bool = False


def router(app):
    routes = APIRouter(tags=["AI Center"])
    store, conversations, documents = (
        app.state.store,
        app.state.conversations,
        app.state.documents,
    )

    @routes.get("/api/v1/me")
    def me(ctx=authenticated):
        return {
            "subject_id": ctx["subject_id"],
            "tenant_id": ctx["tenant_id"],
            "role_ids": ctx["role_ids"],
            "workspace_ids": ctx["allowed_company_ids"],
        }

    @routes.post("/api/v1/conversations", status_code=201)
    def new_conversation(body: NewConversation, ctx=authenticated):
        return conversations.create(ctx, body.workspace_id)

    @routes.get("/api/v1/conversations")
    def list_conversations(ctx=authenticated):
        require(ctx, "service_user")
        with store.connect() as db:
            rows = [
                dict(r)
                for r in db.execute(
                    "SELECT id,workspace,created,expires FROM conversations WHERE tenant=? AND owner=? AND expires>? ORDER BY created DESC LIMIT 100",
                    (ctx["tenant_id"], ctx["subject_id"], time.time()),
                )
            ]
        return {
            "items": [r for r in rows if r["workspace"] in ctx["allowed_company_ids"]]
        }

    @routes.get("/api/v1/conversations/{identity}")
    def conversation(identity: UUID, ctx=authenticated):
        return {
            "conversation": conversations.get(ctx, str(identity)),
            "turns": conversations.history(ctx, str(identity)),
        }

    @routes.delete("/api/v1/conversations/{identity}", status_code=204)
    def delete_conversation(identity: UUID, ctx=authenticated):
        conversations.get(ctx, str(identity))
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT active_run,lease_until FROM conversations WHERE id=?",
                (str(identity),),
            ).fetchone()
            if row["active_run"] and row["lease_until"] > time.time():
                raise ServiceError(409, "conversation_busy")
            db.execute("DELETE FROM conversations WHERE id=?", (str(identity),))
            store.event(db, dict(ctx, stage="conversation_deleted"), "succeeded")

    @routes.post("/api/v1/chat")
    async def chat(body: ChatInput, request: Request, ctx=authenticated):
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
        )
        state = {
            "ctx": ctx,
            "turn": turn,
            "workspace": body.workspace_id,
            "question": question,
            "use_rag": body.rag,
            "input_messages": [m.model_dump() for m in body.messages],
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
        if body.model is not None and body.model != app.state.settings.provider_model:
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
                                        "message": "AI Center: " + code,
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

    @routes.post("/api/v1/knowledge", status_code=202)
    def knowledge(body: KnowledgeInput, ctx=authenticated):
        require(ctx, "document_admin", body.workspace_id)
        app.state.audit.guard()
        check_resources(app.state.settings)
        # Store source/license alongside the document; never fetch user-supplied URLs.
        reference = (
            datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_" + str(body.request_id)
        )
        upload = app.state.uploads.create(
            ctx, body.workspace_id, body.markdown.encode(), "document.md"
        )
        try:
            payload = documents.ingest_payload(
                ctx,
                {
                    "request_id": reference,
                    "company_id": body.workspace_id,
                    "upload_id": upload["upload_id"],
                    "title": body.title,
                    "grants": [
                        {"company_id": body.workspace_id, "role_id": "service_user"}
                    ],
                },
            )
            row = store.admit(ctx, payload, ctx["credential_digest"])
            with store.connect() as db:
                db.execute(
                    "INSERT INTO knowledge_provenance VALUES(?,?,?,?)",
                    (
                        payload["document_id"],
                        ctx["tenant_id"],
                        body.source,
                        body.license,
                    ),
                )
            return {
                "document_id": payload["document_id"],
                "request_id": reference,
                "state": row["state"],
            }
        except BaseException:
            app.state.uploads.consume(upload["upload_id"])
            raise

    @routes.get("/api/v1/knowledge")
    def list_knowledge(workspace_id: str = "default", ctx=authenticated):
        require(ctx, "service_user", workspace_id)
        with store.connect() as db:
            candidates = [
                dict(r)
                for r in db.execute(
                    """SELECT DISTINCT d.document_id,d.display_name,d.status,d.current_version_id,p.source,p.license
                FROM knowledge_documents d JOIN access_grants g ON g.document_id=d.document_id
                LEFT JOIN knowledge_provenance p ON p.document_id=d.document_id AND p.tenant_id=d.tenant_id
                WHERE d.tenant_id=? AND g.tenant_id=? AND g.company_id=? AND d.status='active'""",
                    (ctx["tenant_id"], ctx["tenant_id"], workspace_id),
                )
            ]
            allowed = (
                {
                    r[0]
                    for r in db.execute(
                        "SELECT document_id FROM access_grants WHERE tenant_id=? AND company_id=? AND role_id IN ("
                        + ",".join("?" for _ in ctx["role_ids"])
                        + ")",
                        (ctx["tenant_id"], workspace_id, *ctx["role_ids"]),
                    )
                }
                if ctx["role_ids"]
                else set()
            )
        return {"items": [row for row in candidates if row["document_id"] in allowed]}

    @routes.put("/api/v1/turns/{turn_id}/feedback")
    def feedback(turn_id: UUID, body: Feedback, ctx=authenticated):
        with store.connect() as db:
            row = db.execute(
                "SELECT conversation_id FROM chat_turns WHERE id=? AND state='succeeded'",
                (str(turn_id),),
            ).fetchone()
        if not row:
            raise ServiceError(404, "not_found")
        conversations.get(ctx, row["conversation_id"])
        conversations.history(ctx, row["conversation_id"])
        if body.consent:
            require(ctx, "sample_collect")
            if not app.state.settings.collect_samples:
                raise ServiceError(403, "sample_collection_disabled")
        with store.connect() as db:
            db.execute(
                "INSERT INTO chat_feedback VALUES(?,?,?,?,0,?) ON CONFLICT(turn_id) DO UPDATE SET rating=excluded.rating,correction=excluded.correction,consent=excluded.consent,reviewed=0,created=excluded.created",
                (str(turn_id), body.rating, body.correction, body.consent, time.time()),
            )
        return {"recorded": True, "training_consent": body.consent}

    @routes.get("/api/v1/feedback/export")
    def feedback_export(workspace_id: str = "default", ctx=authenticated):
        require(ctx, "dataset_admin", workspace_id)
        with store.connect() as db:
            rows = [
                dict(r)
                for r in db.execute(
                    """SELECT t.id,t.question,t.answer,t.sources,f.rating,f.correction,c.workspace
                FROM chat_feedback f JOIN chat_turns t ON t.id=f.turn_id JOIN conversations c ON c.id=t.conversation_id
                WHERE c.tenant=? AND c.workspace=? AND f.consent=1 AND c.expires>? AND f.created>? LIMIT 500""",
                    (
                        ctx["tenant_id"],
                        workspace_id,
                        time.time(),
                        time.time() - app.state.settings.sample_days * 86400,
                    ),
                )
            ]
        permitted = []
        for row in rows:
            if not documents.citations_allowed(
                ctx, workspace_id, json.loads(row["sources"])
            ):
                continue
            permitted.append(redact(row))
        return {
            "schema": "ai-center.feedback.v1",
            "review_state": "pending",
            "items": permitted,
        }

    return routes
