"""Tenant/owner-scoped conversation persistence and cross-process generation leases."""

import json
import time
from uuid import uuid4

from ai_center.auth import require
from ai_center.models.schemas import ServiceError


class Conversations:
    def __init__(self, store, documents, identity):
        self.store, self.documents, self.identity = store, documents, identity
        with store.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS conversations (
              id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,
              workspace TEXT NOT NULL,created REAL NOT NULL,expires REAL NOT NULL,
              active_run TEXT,lease_until REAL);
            CREATE INDEX IF NOT EXISTS conversation_owner ON conversations(tenant,owner,created);
            CREATE TABLE IF NOT EXISTS chat_turns (
              id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
              request_id TEXT NOT NULL,question TEXT NOT NULL,answer TEXT,sources TEXT NOT NULL DEFAULT '[]',
              state TEXT NOT NULL,created REAL NOT NULL,error TEXT,rag INTEGER NOT NULL DEFAULT 0,input_messages TEXT NOT NULL DEFAULT '[]',
              UNIQUE(conversation_id,request_id));
            CREATE TABLE IF NOT EXISTS chat_feedback (
              turn_id TEXT PRIMARY KEY REFERENCES chat_turns(id) ON DELETE CASCADE,
              rating INTEGER NOT NULL,correction TEXT NOT NULL,consent INTEGER NOT NULL,
              reviewed INTEGER NOT NULL DEFAULT 0,created REAL NOT NULL);
            """)

        with store.connect() as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(chat_turns)")}
            if "input_messages" not in columns:
                db.execute(
                    "ALTER TABLE chat_turns ADD COLUMN input_messages TEXT NOT NULL DEFAULT '[]'"
                )

    def current(self, ctx, workspace):
        now = self.identity.resolve(ctx["credential_digest"])
        if (
            now["tenant_id"] != ctx["tenant_id"]
            or now["subject_id"] != ctx["subject_id"]
        ):
            raise ServiceError(403, "access_revoked")
        require(now, "service_user", workspace)
        return now

    def create(self, ctx, workspace):
        self.current(ctx, workspace)
        now = time.time()
        identity = str(uuid4())
        with self.store.connect() as db:
            # Bounded private storage; clients must delete old conversations to create more.
            count = db.execute(
                "SELECT count(*) FROM conversations WHERE tenant=? AND owner=? AND expires>?",
                (ctx["tenant_id"], ctx["subject_id"], now),
            ).fetchone()[0]
            if count >= 100:
                raise ServiceError(409, "conversation_capacity")
            db.execute(
                "INSERT INTO conversations VALUES(?,?,?,?,?,?,NULL,NULL)",
                (
                    identity,
                    ctx["tenant_id"],
                    ctx["subject_id"],
                    workspace,
                    now,
                    now + self.store.settings.conversation_days * 86400,
                ),
            )
        return self.get(ctx, identity)

    def get(self, ctx, identity):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM conversations WHERE id=? AND tenant=? AND owner=? AND expires>?",
                (identity, ctx["tenant_id"], ctx["subject_id"], time.time()),
            ).fetchone()
        if not row:
            raise ServiceError(404, "not_found")
        self.current(ctx, row["workspace"])
        return dict(row)

    def history(self, ctx, identity):
        conversation = self.get(ctx, identity)
        with self.store.connect() as db:
            rows = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM chat_turns WHERE conversation_id=? AND state='succeeded' ORDER BY created DESC LIMIT 20",
                    (identity,),
                )
            ]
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
        self, ctx, identity, request_id, question, rag=False, input_messages=None
    ):
        serialized_messages = json.dumps(
            input_messages or [], sort_keys=True, ensure_ascii=False
        )
        conversation = self.get(ctx, identity)
        self.history(ctx, identity)
        now = time.time()
        run_id = str(uuid4())
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                "SELECT * FROM chat_turns WHERE conversation_id=? AND request_id=?",
                (identity, request_id),
            ).fetchone()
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
            active = db.execute(
                "SELECT active_run,lease_until FROM conversations WHERE id=?",
                (identity,),
            ).fetchone()
            if active["active_run"] and active["lease_until"] > now:
                raise ServiceError(409, "conversation_busy")
            # Limits are database-backed so multiple API processes share admission.
            db.execute(
                "UPDATE chat_turns SET state='failed',error='lease_expired' WHERE state='running' AND id IN (SELECT active_run FROM conversations WHERE lease_until<=?)",
                (now,),
            )
            busy = db.execute(
                "SELECT count(*) FROM conversations WHERE active_run IS NOT NULL AND lease_until>?",
                (now,),
            ).fetchone()[0]
            if busy >= self.store.settings.chat_concurrency:
                raise ServiceError(429, "generation_capacity")
            db.execute(
                "UPDATE conversations SET active_run=?,lease_until=? WHERE id=?",
                (run_id, now + self.store.settings.deadline_seconds + 10, identity),
            )
            db.execute(
                "INSERT INTO chat_turns(id,conversation_id,request_id,question,state,created,rag,input_messages) VALUES(?,?,?,?,'running',?,?,?)",
                (run_id, identity, request_id, question, now, rag, serialized_messages),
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
            db.execute("BEGIN IMMEDIATE")
            lease = db.execute(
                "SELECT active_run,lease_until FROM conversations WHERE id=?",
                (turn["conversation_id"],),
            ).fetchone()
            if (
                not lease
                or lease["active_run"] != turn["id"]
                or lease["lease_until"] <= time.time()
            ):
                raise ServiceError(409, "generation_lease_lost")
            db.execute(
                "UPDATE chat_turns SET answer=?,sources=?,state='succeeded' WHERE id=?",
                (answer, json.dumps(sources), turn["id"]),
            )
            db.execute(
                "UPDATE conversations SET active_run=NULL,lease_until=NULL WHERE id=? AND active_run=?",
                (turn["conversation_id"], turn["id"]),
            )
            self.store.event(
                db, dict(ctx, stage="chat_completed", source_refs=sources), "succeeded"
            )

    def fail(self, turn, code):
        with self.store.connect() as db:
            db.execute(
                "UPDATE chat_turns SET state='failed',error=? WHERE id=? AND state='running'",
                (code, turn["id"]),
            )
            db.execute(
                "UPDATE conversations SET active_run=NULL,lease_until=NULL WHERE id=? AND active_run=?",
                (turn["conversation_id"], turn["id"]),
            )

    def cleanup(self):
        with self.store.connect() as db:
            db.execute("DELETE FROM conversations WHERE expires<=?", (time.time(),))
