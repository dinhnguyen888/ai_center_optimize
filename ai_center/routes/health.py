"""HTTP routes for health; heavy work stays in the durable worker."""

from ai_center.models.schemas import ServiceError
from ai_center.services.orchestration.worker import check_resources
import os


from fastapi import APIRouter


def build_router(app):
    """Bind routes to one application instance without process-global state."""
    router = APIRouter()
    settings = app.state.settings
    audit = app.state.audit
    registry = app.state.registry

    @router.get("/health/live")
    def live():
        """Return process liveness for private supervision without loading any model.

        Takes no user input and returns only alive/business-disabled flags. It
        does not assert component readiness, access permissions or answer quality;
        deployment restricts this HTTP listener to encrypted private ingress."""
        return {
            "status": "alive",
            "business_operations": "configured" if settings.odoo_url else "disabled",
        }

    @router.get("/health/ready")
    def ready():
        """Report readiness only when required local dependencies and headroom pass.

        Uses deployment settings, current private registry, calibrated prompt
        budget, expected model digest, pinned OCR files and child executable.
        Returns ready/business-disabled flags without paths or credentials; any
        failed dependency returns a sanitized 503. No model is loaded by this check."""
        audit.guard()
        registry.rows()
        check_resources(settings)
        app.state.engine.budget()
        app.state.engine.verify()
        app.state.ocr.manifest()
        if not os.access(settings.ocr_python, os.X_OK):
            raise ServiceError(503, "ocr_runtime_unavailable")
        return {
            "status": "ready",
            "business_operations": "configured" if settings.odoo_url else "disabled",
        }

    return router
