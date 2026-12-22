from typing import Literal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError
from ceca_center.addons.datasets.review import Datasets

from ceca_center.routes.dependencies import context


class DatasetRelease(BaseModel):
    model_config = ConfigDict(extra="forbid")
    import_id: str
    purpose: Literal["router", "qwen"]


def build_router(app):
    router = APIRouter(prefix="/api/v1/datasets", tags=["Dataset Excel"])
    service = Datasets(app.state.store)
    audit = app.state.audit
    app.state.datasets = service

    @router.get("/export.xlsx", response_class=Response)
    def export(
        company_id: str,
        purpose: Literal["router", "qwen", "both"] = "both",
        state: Literal["pending", "approved", "needs_review"] = "pending",
        since: float = Query(default=0, ge=0),
        until: float = Query(default=253402300799, ge=0),
        limit: int = Query(default=100, ge=1, le=500),
        ctx=Depends(context),
    ):
        audit.guard()
        if until < since:
            raise ServiceError(422, "dataset_invalid_dates")
        identity, data = service.export(
            ctx, company_id, purpose, state, since, until, limit
        )
        return Response(
            data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": (
                    'attachment; filename="dataset-' + identity + '.xlsx"'
                ),
                "Cache-Control": "no-store",
                "X-Export-ID": identity,
            },
        )

    @router.post("/imports/validate")
    async def validate(file: UploadFile = File(...), ctx=Depends(context)):
        require(ctx, "dataset_admin")
        try:
            if not (file.filename or "").lower().endswith(".xlsx"):
                raise ServiceError(422, "dataset_xlsx_required")
            data = await file.read(app.state.settings.max_upload_bytes + 1)
            await run_in_threadpool(audit.guard)
            return await run_in_threadpool(service.validate, ctx, data)
        finally:
            await file.close()

    @router.post("/imports/{import_id}/commit")
    def commit(import_id: str, ctx=Depends(context)):
        audit.guard()
        return service.commit(ctx, import_id)

    @router.post("/releases")
    def release(body: DatasetRelease, ctx=Depends(context)):
        audit.guard()
        return service.release(ctx, body.import_id, body.purpose)

    @router.get("/releases/{release_id}")
    def manifest(release_id: str, ctx=Depends(context)):
        return JSONResponse(
            service.download(ctx, release_id), headers={"Cache-Control": "no-store"}
        )

    @router.get("/releases/{release_id}/artifact.zip", response_class=Response)
    def artifact(release_id: str, ctx=Depends(context)):
        audit.guard()
        data = service.download(ctx, release_id, artifact=True)
        with app.state.store.connect() as db:
            app.state.store.event(db, dict(ctx, stage="dataset_download"), "succeeded")
        return Response(
            data,
            media_type="application/zip",
            headers={
                "Content-Disposition": (
                    'attachment; filename="dataset-' + release_id + '.zip"'
                ),
                "Cache-Control": "no-store",
            },
        )

    return router
