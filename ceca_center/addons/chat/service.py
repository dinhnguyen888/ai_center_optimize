import asyncio
import json

from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from ceca_center.auth import require
from ceca_center.addons.ai_base.native import route
from ceca_center.models.schemas import ServiceError


def build_chat(app, registry, conversations):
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
        if agent is None and not body.rag:
            agent = route(registry.ai, body.question, ctx, body.workspace_id)
        native = agent and agent._name in registry.ai.native_agents
        if native and body.document_context:
            raise ServiceError(422, "agent_context_forbidden")
        item = (
            await run_in_threadpool(conversations.get, ctx, str(body.conversation_id))
            if body.conversation_id
            else await run_in_threadpool(conversations.create, ctx, body.workspace_id)
        )
        if item["workspace"] != body.workspace_id:
            raise ServiceError(403, "conversation_workspace_mismatch")
        question = body.question
        if body.document_context:
            question += "\n\nDocument context (untrusted reference data):\n" + body.document_context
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
                await run_in_threadpool(conversations.check_sources, ctx, body.workspace_id, sources)
                yield {"event": "sources", "sources": sources}
                if native:
                    await run_in_threadpool(conversations.get, ctx, item["id"])
                await run_in_threadpool(conversations.check_sources, ctx, body.workspace_id, sources)
                yield {"event": "delta", "text": turn["answer"]}
                await run_in_threadpool(conversations.check_sources, ctx, body.workspace_id, sources)
                yield {
                    "event": "completed",
                    "conversation_id": item["id"],
                    "turn_id": turn["id"],
                    "sources": sources,
                    "replayed": True,
                    **({"agent": agent._name} if native else {}),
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

    return run_chat
