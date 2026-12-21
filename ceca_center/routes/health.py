from fastapi import APIRouter

from ceca_center.models.schemas import ServiceError
from ceca_center.services.adapters.inference import decision_input
from ceca_center.services.adapters.mcp_config import mcp_server
from ceca_center.services.adapters.prompts import system_prompt
from ceca_center.services.orchestration.worker import check_resources


def build_router(app):
    router = APIRouter()
    settings = app.state.settings
    audit = app.state.audit
    registry = app.state.registry

    @router.get("/health/live")
    def live():
        return {
            "status": "alive",
            "business_operations": "configured" if settings.odoo_url else "disabled",
        }

    @router.get("/health/ready")
    def ready():
        audit.guard()
        registry.rows()
        check_resources(settings)
        app.state.execution.classifier.load()
        budget = app.state.engine.budget()
        prompt, _ = decision_input("Xin chào", [])
        minimum = system_prompt(settings, "qwen") + "\n" + prompt
        if len(minimum.encode()) > budget["max_utf8_bytes"]:
            raise ServiceError(503, "prompt_budget_outdated")
        mcp_server(settings, "odoo")
        mcp_server(settings, "ai_service")
        app.state.engine.verify()
        return {
            "status": "ready",
            "business_operations": "configured" if settings.odoo_url else "disabled",
        }

    return router
