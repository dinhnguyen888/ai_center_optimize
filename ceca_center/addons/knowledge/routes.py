from fastapi import APIRouter

from ceca_center.auth import require
from ceca_center.routes.common import authenticated

from .schemas import KnowledgeInput
from .service import publish


def build_router(app, registry):
    routes = APIRouter(tags=["knowledge"])

    @routes.post("/api/v1/knowledge", status_code=202)
    def knowledge(body: KnowledgeInput, ctx=authenticated):
        return publish(app.state.documents, app.state.audit, body, ctx)

    @routes.get("/api/v1/knowledge")
    def list_knowledge(workspace_id: str = "default", ctx=authenticated):
        require(ctx, "service_user", workspace_id)
        model = registry.env(ctx, workspace_id)["knowledge.document"]
        items = list(model.pages())
        for item in items:
            item["document_id"] = item.pop("id")
        return {"items": items}

    return routes
