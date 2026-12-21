"""Typed workspace-scoped parameters."""

import json
import os
import re

from psycopg.types.json import Jsonb

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError


class Parameters:
    def __init__(self, store):
        self.store = store
        self.spec = {}
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS ai_parameters (
                tenant_id TEXT NOT NULL, workspace_id TEXT NOT NULL,
                key TEXT NOT NULL, value JSONB NOT NULL, updated_by TEXT NOT NULL,
                PRIMARY KEY(tenant_id,workspace_id,key))""")

    def declare(self, key, default, *, role, validate=lambda value: True):
        if (not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", key)
                or key in self.spec or not role or type(default) not in (bool, str, int)
                or not validate(default)):
            raise ValueError(f"Invalid parameter {key}")
        self.spec[key] = (default, role, validate)
        self._override(key)

    def _override(self, key):
        raw = os.getenv("AI_PARAM_" + key.upper().replace(".", "__"))
        if raw is None:
            return None
        try:
            return self._validate(key, raw if isinstance(self.spec[key][0], str) else json.loads(raw))
        except (ValueError, ServiceError):
            raise ValueError(f"Invalid environment override for {key}") from None

    def _validate(self, key, value):
        default, _, validate = self.spec[key]
        if type(value) is not type(default) or not validate(value):
            raise ServiceError(422, "invalid_parameter")
        return value

    def get_param(self, env, key):
        env.current()
        default = self.spec[key][0]
        override = self._override(key)
        if override is not None:
            return override
        with self.store.connect() as db:
            row = db.execute("""SELECT value FROM ai_parameters
                WHERE tenant_id=%s AND workspace_id=%s AND key=%s""",
                (env.tenant, env.workspace, key)).fetchone()
        return self._validate(key, row[0]) if row else default

    def set_param(self, env, key, value):
        ctx = env.current()
        require(ctx, self.spec[key][1], env.workspace)
        if "AI_PARAM_" + key.upper().replace(".", "__") in os.environ:
            raise ServiceError(409, "parameter_locked")
        scope = (env.tenant, env.workspace, key)
        with self.store.connect() as db:
            if value is None:
                db.execute("DELETE FROM ai_parameters WHERE tenant_id=%s AND workspace_id=%s AND key=%s", scope)
            else:
                db.execute("""INSERT INTO ai_parameters VALUES(%s,%s,%s,%s,%s)
                    ON CONFLICT(tenant_id,workspace_id,key) DO UPDATE
                    SET value=excluded.value,updated_by=excluded.updated_by""",
                    (*scope, Jsonb(self._validate(key, value)), env.subject))
            self.store.event(db, dict(ctx, stage="parameter_changed",
                                     payload=json.dumps({"company_id": env.workspace}),
                                     sanitized_record_refs=[key]), "succeeded")

