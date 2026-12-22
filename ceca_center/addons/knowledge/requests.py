import asyncio
import json
import time

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError
from ceca_center.core.orchestration.worker import check_resources

from ceca_center.routes.dependencies import context


def build_router(app):
    router = APIRouter()
    settings = app.state.settings
    store = app.state.store
    audit = app.state.audit
    registry = app.state.registry
    uploads = app.state.uploads
    documents = app.state.documents
    streams = app.state.streams

    @router.post("/api/v1/uploads", status_code=201)
    async def upload(
        file: UploadFile = File(...), company_id: str = Form(...), ctx=Depends(context)
    ):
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
        request.state.request_id = request_id
        require(ctx, "service_user")
        row = store.get(ctx, request_id)
        payload = json.loads(row["payload"])
        require(ctx, "service_user", payload["company_id"])
        result = json.loads(row["result_metadata"]) if row["result_metadata"] else None
        source_model = app.state.registry.env(
            ctx, payload["company_id"]
        )["knowledge.request_source"]
        source_refs = [
            {key: source[key] for key in ("document_id", "version_id", "location")}
            for source in source_model.search(
                [("request_pk", "=", row["request_pk"])], limit=100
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
        receipt(request_id, request, ctx)
        row = store.get(ctx, request_id)
        pk = row["request_pk"]
        streams.subscribe(pk)

        async def generate():
            after = 0
            last_state = None
            last_trace = 0
            try:
                while not await request.is_disconnected():
                    current = registry.resolve(ctx["credential_digest"])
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
                            (
                                "SELECT seq,event,metadata FROM trace_events WHERE "
                                "request_pk=%s AND seq>%s ORDER BY seq LIMIT 100"
                            ),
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
                    grounded = app.state.knowledge_sources(
                        current, payload["company_id"], pk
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
        receipt(request_id, request, ctx)
        row = store.get(ctx, request_id)
        with store.connect() as db:
            return {
                "events": [
                    dict(v, metadata=json.loads(v["metadata"]))
                    for v in db.execute(
                        (
                            "SELECT * FROM trace_events WHERE request_pk=%s ORDER BY "
                            "seq LIMIT 1000"
                        ),
                        (row["request_pk"],),
                    )
                ]
            }

    return router
