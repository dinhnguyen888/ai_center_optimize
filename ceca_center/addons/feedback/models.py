import json
import time

from ceca_center import orm
from ceca_center.core.redaction import redact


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
            env.current(), env.workspace, json.loads(row["sources"])
        ):
            return False
        row.update(redact(row))
        return True
