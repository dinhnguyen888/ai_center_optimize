"""HTTP routes for requests; heavy work stays in the durable worker."""

from fastapi import Depends, Request, UploadFile, File, Form
from fastapi.responses import StreamingResponse
from ai_center.models.schemas import ServiceError, Invoke
from ai_center.auth import require
from ai_center.services.orchestration.worker import check_resources
import json
import time
import asyncio
from ai_center.delegation import actor_context
from starlette.concurrency import run_in_threadpool


from fastapi import APIRouter
from .dependencies import context


def build_router(app):
    """Bind routes to one application instance without process-global state."""
    router = APIRouter()
    settings = app.state.settings
    store = app.state.store
    audit = app.state.audit
    registry = app.state.registry
    uploads = app.state.uploads
    documents = app.state.documents
    streams = app.state.streams

    @router.post("/api/v1/ai/invoke", status_code=202)
    def invoke(body: Invoke, request: Request, ctx=Depends(context)):
        """Persist authorized work; business execution is unavailable before admission.

        Returns a receipt reference only after request/audit commit. Identity comes
        from the registry, not JSON. No model work runs in this HTTP handler.
        """
        request.state.request_id = body.request_id
        require(ctx, "service_user", body.company_id)
        if body.kind == "operation" and not settings.workflow_enabled:
            raise ServiceError(503, "integration_unavailable")
        payload = body.model_dump()
        if ctx.get("actor_proof"):
            payload["_actor_proof"] = ctx["actor_proof"]
        if body.upload_id:
            upload = uploads.get(ctx, body.upload_id, require_working=False)
            if upload["company_id"] != body.company_id:
                raise ServiceError(403, "forbidden")
            payload["upload_content_hash"] = upload["content_hash"]
        row = store.replay(ctx, payload)
        if row is None:
            if (
                settings.worker_enabled
                and not settings.workflow_enabled
                and body.kind in ("answer", "document_question")
            ):
                from ai_center.services.adapters.inference import make_prompt

                app.state.engine.validate_prompt(make_prompt(body.question))
            audit.guard()
            check_resources(settings)
            row = store.admit(ctx, payload, ctx["credential_digest"])
        return {
            "request_id": row["request_id"],
            "state": row["state"],
            "stage": row["stage"],
        }

    @router.post("/api/v1/uploads", status_code=201)
    async def upload(
        file: UploadFile = File(...), company_id: str = Form(...), ctx=Depends(context)
    ):
        """Accept bounded private bytes after current identity/company validation.

        No OCR/model call occurs. New uploads cannot enter the shared corpus
        implicitly. Actual signatures override caller MIME/filename claims.
        """
        require(ctx, "service_user", company_id)
        audit.guard()
        check_resources(settings)
        data = await file.read(settings.max_upload_bytes + 1)
        row = await run_in_threadpool(
            uploads.create, ctx, company_id, data, file.filename or ""
        )
        return {
            k: row[k]
            for k in (
                "upload_id",
                "media_type",
                "byte_size",
                "page_count",
                "expires_at",
            )
        }

    @router.get("/api/v1/ai/requests/{request_id}")
    def receipt(request_id: str, request: Request, ctx=Depends(context)):
        """Disclose only the current owner's permitted receipt, excluding raw inputs.

        request_id is an owner-scoped client label; ctx is freshly verified. Returns
        actual state, authorized result and separate queue/active durations. Missing
        or foreign receipts use 404, expiry 410, changed source access 403. A prior
        successful state cannot authorize disclosure; this performs no model call."""
        request.state.request_id = request_id
        require(ctx, "service_user")
        row = store.get(ctx, request_id)
        payload = json.loads(row["payload"])
        require(ctx, "service_user", payload["company_id"])
        result = json.loads(row["result_metadata"]) if row["result_metadata"] else None
        with store.connect() as db:
            source_refs = [
                dict(v)
                for v in db.execute(
                    "SELECT document_id,version_id,location FROM request_sources WHERE request_pk=?",
                    (row["request_pk"],),
                )
            ]
        if source_refs and not documents.citations_allowed(
            ctx, payload["company_id"], source_refs
        ):
            raise ServiceError(403, "document_access_changed")
        if (
            result
            and result.get("citations")
            and not documents.citations_allowed(
                ctx, payload["company_id"], result["citations"]
            )
        ):
            raise ServiceError(403, "document_access_changed")
        return {
            "request_id": request_id,
            "state": row["state"],
            "stage": row["stage"],
            "result": result,
            "error": {"code": row["error_code"]} if row["error_code"] else None,
            "queue_wait_seconds": (row["started_at"] or time.time())
            - row["accepted_at"],
            "active_seconds": ((row["finished_at"] or time.time()) - row["started_at"])
            if row["started_at"]
            else 0,
        }

    @router.get("/api/v1/ai/requests/{request_id}/events")
    async def events(request_id: str, request: Request, ctx=Depends(context)):
        """Subscribe to one owned job with current permissions and bounded buffers.

        Initial errors use HTTP; errors after SSE headers are typed events. Each
        iteration reloads registry/actor/source grants. Durable receipts and trace
        progress survive restart; answer deltas are ephemeral. Disconnect detaches
        only the subscriber, never creates or cancels another inference job.
        """
        receipt(request_id, request, ctx)
        row = store.get(ctx, request_id)
        pk = row["request_pk"]
        streams.subscribe(pk)

        async def generate():
            """Yield bounded frames and the committed terminal receipt, then close."""
            after = 0
            last_state = None
            last_trace = 0
            try:
                while not await request.is_disconnected():
                    current = actor_context(
                        registry.resolve(ctx["credential_digest"]),
                        request.headers.get("x-ai-actor"),
                        settings,
                    )
                    if current["subject_id"] != ctx["subject_id"]:
                        raise ServiceError(403, "access_revoked")
                    value = await run_in_threadpool(
                        receipt, request_id, request, current
                    )
                    if value["state"] != last_state:
                        yield (
                            "event: state\ndata: "
                            + json.dumps(
                                {"state": value["state"], "stage": value["stage"]}
                            )
                            + "\n\n"
                        )
                        last_state = value["state"]
                    with store.connect() as db:
                        progress = db.execute(
                            "SELECT seq,event,metadata FROM trace_events WHERE request_pk=? AND seq>? ORDER BY seq LIMIT 100",
                            (pk, last_trace),
                        ).fetchall()
                    for frame in progress:
                        last_trace = frame["seq"]
                        yield (
                            "event: progress\ndata: "
                            + json.dumps(
                                dict(
                                    event=frame["event"],
                                    seq=last_trace,
                                    **json.loads(frame["metadata"]),
                                )
                            )
                            + "\n\n"
                        )
                    with store.connect() as db:
                        grounded = bool(
                            db.execute(
                                "SELECT 1 FROM request_sources WHERE request_pk=? LIMIT 1",
                                (pk,),
                            ).fetchone()
                        )
                    for sequence, event, data in streams.frames(pk, after):
                        after = sequence
                        if event != "progress" and not (
                            grounded and event == "answer_delta"
                        ):
                            yield (
                                "id: "
                                + str(sequence)
                                + "\nevent: "
                                + event
                                + "\ndata: "
                                + data
                                + "\n\n"
                            )
                    if value["state"] not in ("queued", "running"):
                        yield (
                            "event: completed\ndata: "
                            + json.dumps(value, ensure_ascii=False)
                            + "\n\n"
                        )
                        return
                    yield ": heartbeat\n\n"
                    await asyncio.sleep(0.5)
            except ServiceError as error:
                yield (
                    "event: failed\ndata: "
                    + json.dumps({"error": {"code": error.code}})
                    + "\n\n"
                )
            finally:
                streams.unsubscribe(pk)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.get("/api/v1/ai/requests/{request_id}/trace")
    def trace_events(request_id: str, request: Request, ctx=Depends(context)):
        """Read owned allowlisted decision/action metadata, never raw arguments."""
        receipt(request_id, request, ctx)
        row = store.get(ctx, request_id)
        with store.connect() as db:
            return {
                "events": [
                    dict(v, metadata=json.loads(v["metadata"]))
                    for v in db.execute(
                        "SELECT * FROM trace_events WHERE request_pk=? ORDER BY seq LIMIT 1000",
                        (row["request_pk"],),
                    )
                ]
            }

    return router
