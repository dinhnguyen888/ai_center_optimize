import json
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError
from ceca_center.routes.common import NewConversation, authenticated

from .schemas import ChatInput, CompatibleInput


def build_router(registry, conversations, provider_name, run_chat):
    routes = APIRouter(tags=["chat"])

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

    @routes.post("/api/v1/chat/completions", tags=["OpenAI compatibility"])
    async def compatible(body: CompatibleInput, request: Request, ctx=authenticated):
        if body.model is not None and body.model != await run_in_threadpool(
            registry.ai.provider_models[provider_name], registry.env(ctx, body.workspace_id)
        ):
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
                    event_name = data.get("event") or text.split("\n", 1)[0].removeprefix("event: ")
                    if event_name == "delta":
                        yield (
                            "data: "
                            + json.dumps(
                                {"choices": [{"index": 0, "delta": {"content": data["text"]}}]},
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

    return routes
