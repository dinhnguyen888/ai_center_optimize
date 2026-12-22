import time
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError
from ceca_center.routes.common import Input, authenticated

from . import persistence as queries


class Feedback(Input):
    rating: Literal[-1, 1]
    correction: str = Field(default="", max_length=16000)
    consent: bool = False


def build_router(app, registry):
    routes = APIRouter(tags=["feedback"])
    store = app.state.store
    conversations = app.state.conversations

    @routes.put("/api/v1/turns/{turn_id}/feedback")
    def feedback(turn_id: UUID, body: Feedback, ctx=authenticated):
        with store.connect() as db:
            row = queries.successful_conversation(db, str(turn_id))
        if not row:
            raise ServiceError(404, "not_found")
        conversations.get(ctx, row["conversation_id"])
        conversations.history(ctx, row["conversation_id"])
        if body.consent:
            require(ctx, "sample_collect")
            if not app.state.settings.collect_samples:
                raise ServiceError(403, "sample_collection_disabled")
        with store.connect() as db:
            queries.upsert_feedback(
                db,
                turn_id=str(turn_id),
                rating=body.rating,
                correction=body.correction,
                consent=int(body.consent),
                created=time.time(),
            )
        return {"recorded": True, "training_consent": body.consent}

    @routes.get("/api/v1/feedback/export")
    def feedback_export(workspace_id: str = "default", ctx=authenticated):
        require(ctx, "dataset_admin", workspace_id)
        model = registry.env(ctx, workspace_id)["feedback.export"]
        permitted = []
        for row in model.pages(
            [("created", ">", time.time() - store.settings.sample_days * 86400)], maximum=500
        ):
            row.pop("created")
            permitted.append(row)
        return {
            "schema": "ai-center.feedback.v1",
            "review_state": "pending",
            "items": permitted,
        }

    return routes
