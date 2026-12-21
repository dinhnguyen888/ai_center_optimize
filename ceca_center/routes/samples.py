from fastapi import APIRouter, Depends

from ceca_center.models.schemas import SampleReview

from .dependencies import context


def build_router(app):
    router = APIRouter()
    audit = app.state.audit
    execution = app.state.execution

    @router.get("/api/v1/samples")
    def samples(state: str = "pending", ctx=Depends(context)):
        return {"samples": execution.samples.list(ctx, state)}

    @router.get("/api/v1/samples/export")
    def export_samples(ctx=Depends(context)):
        from fastapi.responses import Response

        return Response(
            execution.samples.export(ctx),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store"},
        )

    @router.put("/api/v1/samples/{sample_id}/review")
    def review(sample_id: str, body: SampleReview, ctx=Depends(context)):
        audit.guard()
        return execution.samples.review(ctx, sample_id, body)

    return router
