import time

from ceca_center import orm
from ceca_center.models.schemas import ServiceError

from . import persistence as queries


class Conversation(orm.Model):
    _name = "chat.conversation"
    _acl = {"service_user": {"read", "create", "unlink"}}
    _mutable_view = True
    _view = """SELECT id,tenant AS tenant_id,owner AS owner_id,
        workspace AS workspace_id,workspace,created,expires
        FROM conversations WHERE expires > extract(epoch from statement_timestamp())"""
    workspace = orm.Field()
    created = orm.Field(float)
    expires = orm.Field(float)

    @staticmethod
    def _prepare_create(env, db, values):
        if values != {}:
            raise ServiceError(403, "field_forbidden")
        queries.lock_chat(db)
        now = time.time()
        count = queries.conversation_count(db, env.tenant, env.subject, now)[0]
        if count >= 100:
            raise ServiceError(409, "conversation_capacity")
        return {"created": now, "expires": now + env.store.settings.conversation_days * 86400}

    @staticmethod
    def _before_unlink(env, db, record_id):
        queries.lock_chat(db)
        row = queries.lock_owned_conversation(db, record_id, env.tenant, env.workspace, env.subject)
        if not row:
            raise ServiceError(404, "not_found")
        if row["active_run"] and row["lease_until"] > time.time():
            raise ServiceError(409, "conversation_busy")
        env.store.event(db, dict(env.current(), stage="conversation_deleted"), "succeeded")
