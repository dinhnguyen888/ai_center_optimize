import json
import time
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from ceca_center.routes.common import Input
from ceca_center.services.tools.training_samples import redact
from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError
from ceca_center.routes.common import authenticated
from ceca_center import orm


class Export(orm.Model):
    _name = "feedback.export"
    _acl = _workspace_rules = {"dataset_admin": {"read"}}
    _view = """SELECT t.id,c.tenant AS tenant_id,c.owner AS owner_id,
        c.workspace AS workspace_id,c.workspace,t.question,t.answer,t.sources,
        f.rating,f.correction,f.created
        FROM chat_feedback f JOIN chat_turns t ON t.id=f.turn_id
        JOIN conversations c ON c.id=t.conversation_id
        WHERE f.consent=1 AND c.expires>extract(epoch from statement_timestamp())"""
    workspace = orm.Field()
    question = orm.Field()
    answer = orm.Field()
    sources = orm.Field()
    rating = orm.Field(int)
    correction = orm.Field()
    created = orm.Field(float)

    @staticmethod
    def _allow_row(env, row):
        if row["created"] <= time.time() - env.store.settings.sample_days * 86400:
            return False
        if not env.registry.services["knowledge.citations_allowed"](
                env.current(), env.workspace, json.loads(row["sources"])):
            return False
        row.update(redact(row))
        return True


class Feedback(Input):
    rating: Literal[-1, 1]
    correction: str = Field(default="", max_length=16000)
    consent: bool = False


def register(app, registry):
    registry.model(Export)
    routes = APIRouter(tags=["feedback"])
    store = app.state.store
    conversations = app.state.conversations

    @routes.put("/api/v1/turns/{turn_id}/feedback")
    def feedback(turn_id: UUID, body: Feedback, ctx=authenticated):
        with store.connect() as db:
            row = db.execute(
                "SELECT conversation_id FROM chat_turns WHERE id=%s AND state='succeeded'",
                (str(turn_id),),
            ).fetchone()
        if not row:
            raise ServiceError(404, "not_found")
        conversations.get(ctx, row["conversation_id"])
        conversations.history(ctx, row["conversation_id"])
        if body.consent:
            require(ctx, "sample_collect")
            if not app.state.settings.collect_samples:
                raise ServiceError(403, "sample_collection_disabled")
        with store.connect() as db:
            db.execute(
                "INSERT INTO chat_feedback VALUES(%s,%s,%s,%s,0,%s) ON CONFLICT(turn_id) DO UPDATE SET rating=excluded.rating,correction=excluded.correction,consent=excluded.consent,reviewed=0,created=excluded.created",
                (str(turn_id), body.rating, body.correction, int(body.consent), time.time()),
            )
        return {"recorded": True, "training_consent": body.consent}

    @routes.get("/api/v1/feedback/export")
    def feedback_export(workspace_id: str = "default", ctx=authenticated):
        require(ctx, "dataset_admin", workspace_id)
        model = registry.env(ctx, workspace_id)["feedback.export"]
        permitted = []
        for row in model.pages([("created", ">", time.time() - store.settings.sample_days * 86400)],
                               maximum=500):
            row.pop("created")
            permitted.append(row)
        return {
            "schema": "ai-center.feedback.v1",
            "review_state": "pending",
            "items": permitted,
        }

    app.include_router(routes)
