"""Tenant/owner-scoped conversation persistence and cross-process generation leases."""

import json
import time
from uuid import uuid4

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError

from . import persistence as queries


class Conversations:
    def __init__(self, store, documents, identity, registry):
        self.registry = registry
        self.store, self.documents, self.identity = store, documents, identity
        with store.connect() as db:
            queries.initialize(db)

    def current(self, ctx, workspace):
        now = self.identity.resolve(ctx["credential_digest"])
        if now["tenant_id"] != ctx["tenant_id"] or now["subject_id"] != ctx["subject_id"]:
            raise ServiceError(403, "access_revoked")
        require(now, "service_user", workspace)
        return now

    def create(self, ctx, workspace):
        env = self.registry.env(ctx, workspace)
        return self.get(ctx, env["chat.conversation"].create({}))

    def get(self, ctx, identity):
        with self.store.connect() as db:
            row = queries.owned_conversation(
                db, identity, ctx["tenant_id"], ctx["subject_id"], time.time()
            )
        if not row:
            raise ServiceError(404, "not_found")
        current = self.current(ctx, row["workspace"])
        if name := row["agent_name"]:
            catalog = self.registry.ai
            entry = catalog.entries.get(("agent", name))
            if not entry:
                raise ServiceError(403, "access_revoked")
            require(current, entry.role, row["workspace"])
            if plan := catalog.native_agents.get(name):
                plan.authorize(current, row["workspace"])
        return dict(row)

    def history(self, ctx, identity):
        conversation = self.get(ctx, identity)
        with self.store.connect() as db:
            rows = [dict(r) for r in queries.successful_turns(db, identity)]
        for row in rows:
            row["sources"] = json.loads(row["sources"])
            self.check_sources(ctx, conversation["workspace"], row["sources"])
        return list(reversed(rows))

    def check_sources(self, ctx, workspace, sources):
        ctx = self.current(ctx, workspace)
        if sources and not self.documents.citations_allowed(ctx, workspace, sources):
            raise ServiceError(403, "document_access_changed")
        return ctx

    def begin(
        self, ctx, identity, request_id, question, rag=False, input_messages=None, agent_name=""
    ):
        serialized_messages = json.dumps(input_messages or [], sort_keys=True, ensure_ascii=False)
        conversation = self.get(ctx, identity)
        self.history(ctx, identity)
        now = time.time()
        run_id = str(uuid4())
        with self.store.connect() as db:
            queries.lock_chat(db)
            bound = queries.agent_for_conversation(db, identity)
            if not bound:
                raise ServiceError(404, "not_found")
            if bound[0] != agent_name:
                if bound[0] or queries.has_turns(db, identity):
                    raise ServiceError(409, "conversation_agent_mismatch")
                queries.set_agent(db, agent_name, identity)
            old = queries.turn_by_request(db, identity, request_id)
            if old:
                if (
                    old["question"] != question
                    or old["rag"] != rag
                    or old["input_messages"] != serialized_messages
                ):
                    raise ServiceError(409, "idempotency_conflict")
                if old["state"] == "succeeded":
                    return dict(old)
                raise ServiceError(409, "request_not_replayable")
            active = queries.current_lease(db, identity)
            if active["active_run"] and active["lease_until"] > now:
                raise ServiceError(409, "conversation_busy")
            # Limits are database-backed so multiple API processes share admission.
            queries.expire_runs(db, now)
            busy = queries.active_count(db, now)[0]
            if busy >= self.store.settings.chat_concurrency:
                raise ServiceError(429, "generation_capacity")
            queries.take_lease(
                db, run_id, now + self.store.settings.deadline_seconds + 10, identity
            )
            queries.create_turn(
                db,
                run_id=run_id,
                key=identity,
                request_id=request_id,
                question=question,
                now=now,
                rag=int(rag),
                messages=serialized_messages,
            )
            self.store.event(
                db,
                dict(
                    ctx,
                    stage="chat_started",
                    payload=json.dumps({"company_id": conversation["workspace"]}),
                ),
                "succeeded",
            )
        return {
            "id": run_id,
            "conversation_id": identity,
            "question": question,
            "state": "running",
            "request_id": request_id,
        }

    def finish(self, ctx, turn, answer, sources):
        conversation = self.get(ctx, turn["conversation_id"])
        self.check_sources(ctx, conversation["workspace"], sources)
        with self.store.connect() as db:
            queries.lock_chat(db)
            lease = queries.current_lease(db, turn["conversation_id"])
            if (
                not lease
                or lease["active_run"] != turn["id"]
                or lease["lease_until"] <= time.time()
            ):
                raise ServiceError(409, "generation_lease_lost")
            queries.complete_turn(db, answer, json.dumps(sources), turn["id"])
            queries.release_lease(db, turn["conversation_id"], turn["id"])
            self.store.event(
                db, dict(ctx, stage="chat_completed", source_refs=sources), "succeeded"
            )

    def fail(self, turn, code):
        with self.store.connect() as db:
            queries.fail_turn(db, code, turn["id"])
            queries.release_lease(db, turn["conversation_id"], turn["id"])

    def cleanup(self):
        with self.store.connect() as db:
            queries.delete_expired(db, time.time())
