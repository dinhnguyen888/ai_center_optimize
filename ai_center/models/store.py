import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from uuid import uuid4

from ai_center.models.schemas import ServiceError, reference_time

TERMINAL = ("succeeded", "needs_input", "denied", "failed", "timed_out")


def payload_hash(payload):
    return hashlib.sha256(
        json.dumps(
            {k: v for k, v in payload.items() if k != "_actor_proof"},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


class Store:
    def __init__(self, settings):
        self.settings = settings
        settings.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(settings.data_dir, 0o700)
        self.path = settings.data_dir / "service.sqlite3"
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS requests (
              request_pk TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, subject_id
TEXT NOT NULL,
              request_id TEXT NOT NULL, canonical_payload_hash TEXT NOT NULL,
kind TEXT NOT NULL,
              submitted_at REAL NOT NULL, accepted_at REAL NOT NULL, state
TEXT NOT NULL,
              stage TEXT NOT NULL, started_at REAL, finished_at REAL, deadline_at REAL,
              worker_lease TEXT, policy_revision INTEGER, payload TEXT NOT NULL,
              result_metadata TEXT, error_code TEXT, result_expiry REAL NOT NULL,
              credential_digest TEXT, attempts INTEGER NOT NULL DEFAULT 0,
              UNIQUE(tenant_id,subject_id,request_id));
            CREATE TABLE IF NOT EXISTS audit_outbox (
              event_id TEXT PRIMARY KEY, timestamp REAL NOT NULL, request_pk TEXT,
              serialized_redacted_event TEXT NOT NULL, export_state TEXT NOT
NULL DEFAULT 'pending',
              attempts INTEGER NOT NULL DEFAULT 0, exported_at REAL,
              FOREIGN KEY(request_pk) REFERENCES requests(request_pk));
            """)
        os.chmod(self.path, 0o600)
        from ai_center.models.migrations import migrate

        migrate(self)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA synchronous=FULL")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def event(self, db, row, outcome, error_code=None):
        event_id, now = str(uuid4()), time.time()
        payload = json.loads(row.get("payload", "{}"))
        event = dict(
            event_id=event_id,
            timestamp=now,
            tenant=row.get("tenant_id"),
            request={
                "request_pk": row.get("request_pk"),
                "request_id": row.get("request_id"),
            },
            subject=row.get("subject_id"),
            company=payload.get("company_id"),
            effective_role_ids=row.get("effective_role_ids", []),
            stage=row.get("stage"),
            operation_id=None,
            authorization_decision=("deny" if outcome == "denied" else "allow"),
            policy_revision=row.get("policy_revision"),
            sanitized_record_refs=row.get("sanitized_record_refs", []),
            source_refs=row.get("source_refs", []),
            model_digest=row.get("model_digest"),
            duration_ms=row.get("duration_ms"),
            resource_pressure=row.get("resource_pressure"),
            outcome=outcome,
            error_code=error_code,
        )
        db.execute(
            (
                "INSERT INTO "
                "audit_outbox(event_id,timestamp,request_pk,serialized_redacted_event)"
                " VALUES(?,?,?,?)"
            ),
            (event_id, now, row.get("request_pk"), json.dumps(event, sort_keys=True)),
        )

    def replay(self, ctx, payload):
        with self.connect() as db:
            row = db.execute(
                (
                    "SELECT * FROM requests WHERE tenant_id=? AND "
                    "subject_id=? AND request_id=?"
                ),
                (ctx["tenant_id"], ctx["subject_id"], payload["request_id"]),
            ).fetchone()
        if not row:
            return None
        if row["result_expiry"] <= time.time():
            raise ServiceError(410, "receipt_expired")
        if row["canonical_payload_hash"] != payload_hash(payload):
            raise ServiceError(409, "request_conflict")
        return dict(row)

    def admit(self, ctx, payload, credential_digest=None):
        now = time.time()
        try:
            created = reference_time(payload["request_id"])
        except ValueError:
            raise ServiceError(422, "invalid_request_id") from None
        canonical = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        digest = payload_hash(payload)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                (
                    "SELECT * FROM requests WHERE tenant_id=? AND "
                    "subject_id=? AND request_id=?"
                ),
                (ctx["tenant_id"], ctx["subject_id"], payload["request_id"]),
            ).fetchone()
            if old:
                if old["result_expiry"] <= now:
                    raise ServiceError(410, "receipt_expired")
                if old["canonical_payload_hash"] != digest:
                    raise ServiceError(409, "request_conflict")
                return dict(old)
            if not -60 <= now - created <= 300:
                raise ServiceError(422, "request_reference_expired")
            if (
                db.execute(
                    "SELECT COUNT(*) FROM requests WHERE state='queued'"
                ).fetchone()[0]
                >= self.settings.queue_limit
            ):
                raise ServiceError(429, "queue_full")
            row = dict(
                request_pk=str(uuid4()),
                tenant_id=ctx["tenant_id"],
                subject_id=ctx["subject_id"],
                request_id=payload["request_id"],
                canonical_payload_hash=digest,
                kind=payload["kind"],
                submitted_at=created,
                accepted_at=now,
                state="queued",
                stage="queued",
                policy_revision=ctx["authorization_revision"],
                payload=canonical,
                result_expiry=now + 30 * 86400,
                credential_digest=credential_digest,
            )
            if payload.get("upload_id"):
                upload = db.execute(
                    "SELECT * FROM uploads WHERE upload_id=?", (payload["upload_id"],)
                ).fetchone()
                if (
                    not upload
                    or upload["tenant_id"] != ctx["tenant_id"]
                    or upload["owner_subject_id"] != ctx["subject_id"]
                    or upload["company_id"] != payload["company_id"]
                ):
                    raise ServiceError(404, "not_found")
                if upload["state"] != "validated" or upload["expires_at"] <= now:
                    raise ServiceError(409, "upload_unavailable")
                db.execute(
                    "UPDATE uploads SET state='reserved' WHERE upload_id=?",
                    (payload["upload_id"],),
                )
            keys = ",".join(row)
            db.execute(
                f"INSERT INTO requests({keys}) VALUES({','.join('?' for _ in row)})",
                tuple(row.values()),
            )
            self.event(db, dict(row, effective_role_ids=ctx["role_ids"]), "queued")
            return row

    def get(self, ctx, request_id):
        with self.connect() as db:
            row = db.execute(
                (
                    "SELECT * FROM requests WHERE tenant_id=? AND "
                    "subject_id=? AND request_id=?"
                ),
                (ctx["tenant_id"], ctx["subject_id"], request_id),
            ).fetchone()
        if not row:
            raise ServiceError(404, "not_found")
        if row["result_expiry"] <= time.time():
            raise ServiceError(410, "receipt_expired")
        return dict(row)

    def claim(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM requests WHERE state='running'").fetchone():
                return None
            row = db.execute(
                (
                    "SELECT * FROM requests WHERE state='queued' ORDER BY "
                    "accepted_at LIMIT 1"
                )
            ).fetchone()
            if not row:
                return None
            job = dict(row)
            now = time.time()
            job.update(
                state="running",
                stage="starting",
                started_at=now,
                deadline_at=now + self.settings.deadline_seconds,
                worker_lease=str(uuid4()),
            )
            db.execute(
                (
                    "UPDATE requests SET "
                    "state='running',stage='starting',started_at=?,deadline_at=?,worker_lease=?,attempts=attempts+1"
                    " WHERE request_pk=?"
                ),
                (now, job["deadline_at"], job["worker_lease"], job["request_pk"]),
            )
            self.event(db, job, "running")
            return job

    def stage(self, job, name):
        with self.connect() as db:
            count = db.execute(
                (
                    "UPDATE requests SET stage=?,policy_revision=? WHERE "
                    "request_pk=? AND state='running' AND worker_lease=?"
                ),
                (name, job["policy_revision"], job["request_pk"], job["worker_lease"]),
            ).rowcount
            if count != 1:
                raise RuntimeError("lost worker lease")
            job["stage"] = name
            self.event(db, job, "running")

    def finish(self, job, state, result=None, error_code=None):
        if state not in TERMINAL:
            raise ValueError("invalid terminal state")
        with self.connect() as db:
            now = time.time()
            receipt_payload = json.dumps(
                {
                    k: v
                    for k, v in json.loads(job["payload"]).items()
                    if k in ("company_id", "kind", "upload_id", "sale_order_id")
                }
            )
            count = db.execute(
                (
                    "UPDATE requests SET "
                    "state=?,stage=?,finished_at=?,result_metadata=?,error_code=?,payload=?,worker_lease=NULL"
                    " WHERE request_pk=? AND state='running' AND "
                    "worker_lease=?"
                ),
                (
                    state,
                    "complete",
                    now,
                    json.dumps(result) if result is not None else None,
                    error_code,
                    receipt_payload,
                    job["request_pk"],
                    job["worker_lease"],
                ),
            ).rowcount
            if count != 1:
                raise RuntimeError("lost worker lease")
            self.event(
                db,
                dict(
                    job,
                    stage="complete",
                    duration_ms=round((now - job["started_at"]) * 1000),
                ),
                state,
                error_code,
            )

    def recover(self):
        with self.connect() as db:
            for row in db.execute(
                "SELECT * FROM requests WHERE state='running'"
            ).fetchall():
                job = dict(row)
                receipt_payload = json.dumps(
                    {
                        k: v
                        for k, v in json.loads(job["payload"]).items()
                        if k in ("company_id", "kind", "upload_id", "sale_order_id")
                    }
                )
                db.execute(
                    (
                        "UPDATE requests SET "
                        "state='failed',stage='complete',finished_at=?,error_code='worker_interrupted',payload=?,worker_lease=NULL"
                        " WHERE request_pk=?"
                    ),
                    (time.time(), receipt_payload, job["request_pk"]),
                )
                self.event(db, job, "failed", "worker_interrupted")

    def cleanup(self):
        with self.connect() as db:
            rows = db.execute(
                (
                    "SELECT request_pk FROM requests r WHERE "
                    "result_expiry<=? AND state IN "
                    "('succeeded','needs_input','denied','failed','timed_out')"
                    " AND NOT EXISTS(SELECT 1 FROM audit_outbox a WHERE "
                    "a.request_pk=r.request_pk)"
                ),
                (time.time(),),
            ).fetchall()

            for row in rows:
                db.execute(
                    "DELETE FROM requests WHERE request_pk=?", (row["request_pk"],)
                )
