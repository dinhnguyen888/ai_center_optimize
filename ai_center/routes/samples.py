"""HTTP routes for samples; heavy work stays in the durable worker."""

from fastapi import Depends
from ai_center.models.schemas import SampleReview


from fastapi import APIRouter
from .dependencies import context


def build_router(app):
    """Bind routes to one application instance without process-global state."""
    router = APIRouter()
    audit = app.state.audit
    execution = app.state.execution

    @router.get("/api/v1/samples")
    def samples(state: str = "pending", ctx=Depends(context)):
        """Return scoped private sample content only to dataset administrators."""
        return {"samples": execution.samples.list(ctx, state)}

    @router.get("/api/v1/samples/export")
    def export_samples(ctx=Depends(context)):
        """Export approved currently permitted samples as JSONL, never pending data."""
        from fastapi.responses import Response

        return Response(
            execution.samples.export(ctx),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store"},
        )

    @router.put("/api/v1/samples/{sample_id}/review")
    def review(sample_id: str, body: SampleReview, ctx=Depends(context)):
        """Apply explicit dataset review with atomic audit; never auto-approve AI output."""
        audit.guard()
        return execution.samples.review(ctx, sample_id, body)

    return router
