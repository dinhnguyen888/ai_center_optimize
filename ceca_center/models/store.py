import hashlib
import json
import os
import psycopg
import time
from contextlib import contextmanager
from threading import local
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool, QueuePool
from uuid import uuid4

from ceca_center.models.schemas import ServiceError, reference_time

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


class Row(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


def rows(cursor):
    names = [column.name for column in cursor.description or ()]
    return lambda values: Row(zip(names, values))


class Transaction:
    """One connection for mapped CRUD, queue, migrations and addon hooks."""

    def __init__(self, connection):
        self.connection = connection
        self.driver = connection.connection.driver_connection
        self.info = self.driver.info

    def transaction(self):
        return self.driver.transaction()

    def execute(self, query, params=None):
        # Keep the legacy dict cursor local. SQLAlchemy needs tuple cursors.
        return self.driver.cursor(row_factory=rows).execute(query, params)

    def session(self):
        return Session(self.connection, join_transaction_mode="rollback_only", autoflush=False)


class Store:
    def __init__(self, settings):
        self.settings = settings
        self._local = local()
        self.engine = self._engine(pooled=False)
        self.admissions = {}
        self.receipt_fields = {}
        settings.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(settings.data_dir, 0o700)
        with self.connect() as db:
            db.execute("""
            CREATE TABLE IF NOT EXISTS requests (
              request_pk TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, subject_id
TEXT NOT NULL,
              request_id TEXT NOT NULL, canonical_payload_hash TEXT NOT NULL,
kind TEXT NOT NULL,
              submitted_at DOUBLE PRECISION NOT NULL, accepted_at DOUBLE PRECISION NOT NULL, state
TEXT NOT NULL,
              stage TEXT NOT NULL, started_at DOUBLE PRECISION, finished_at DOUBLE PRECISION, deadline_at DOUBLE PRECISION,
              worker_lease TEXT, policy_revision INTEGER, payload TEXT NOT NULL,
              result_metadata TEXT, error_code TEXT, result_expiry DOUBLE PRECISION NOT NULL,
              credential_digest TEXT, attempts INTEGER NOT NULL DEFAULT 0,
              UNIQUE(tenant_id,subject_id,request_id));
            CREATE TABLE IF NOT EXISTS audit_outbox (
              event_id TEXT PRIMARY KEY, timestamp DOUBLE PRECISION NOT NULL, request_pk TEXT,
              serialized_redacted_event TEXT NOT NULL, export_state TEXT NOT
NULL DEFAULT 'pending',
              attempts INTEGER NOT NULL DEFAULT 0, exported_at DOUBLE PRECISION,
              FOREIGN KEY(request_pk) REFERENCES requests(request_pk));
            """)
        from ceca_center.models.migrations import migrate

        migrate(self)

    def _engine(self, *, pooled):
        options = dict(poolclass=NullPool)
        if pooled:
            options = dict(poolclass=QueuePool, pool_size=self.settings.db_pool_size,
                           max_overflow=0, pool_timeout=5, pool_pre_ping=True)
        return create_engine(
            "postgresql+psycopg://", hide_parameters=True,
            creator=lambda: psycopg.connect(self.settings.database_url, connect_timeout=5),
            **options,
        )

    @contextmanager
    def pooled(self):
        original = self.engine
        self.engine = self._engine(pooled=True)
        try:
            yield
        finally:
            self.engine.dispose()
            self.engine = original

    def track_cache(self, cache):
        caches = getattr(self._local, "caches", None)
        if caches is not None:
            caches[id(cache)] = cache

    @contextmanager
    def atomic(self):
        """Synchronous unit of work. Nested scopes use PostgreSQL savepoints."""
        with self.connect() as db:
            previous = getattr(self._local, "db", None)
            if previous is None:
                self._local.caches = {}
            self._local.db = db
            try:
                with db.transaction():
                    yield db
            finally:
                for cache in self._local.caches.values():
                    cache.clear()
                if previous is None:
                    self._local.caches = None
                self._local.db = previous

    @contextmanager
    def connect(self):
        if not self.settings.database_url:
            raise ValueError("AI_DATABASE_URL is required")
        current = getattr(self._local, "db", None)
        if current is not None:
            yield current
            return
        with self.engine.begin() as connection:
            yield Transaction(connection)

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
                " VALUES(%s,%s,%s,%s)"
            ),
            (event_id, now, row.get("request_pk"), json.dumps(event, sort_keys=True)),
        )

    def replay(self, ctx, payload):
        with self.connect() as db:
            row = db.execute(
                (
                    "SELECT * FROM requests WHERE tenant_id=%s AND "
                    "subject_id=%s AND request_id=%s"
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
            db.execute("SELECT pg_advisory_xact_lock(19761201)")
            old = db.execute(
                (
                    "SELECT * FROM requests WHERE tenant_id=%s AND "
                    "subject_id=%s AND request_id=%s"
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
            admission = self.admissions.get(payload["kind"])
            if admission:
                admission(db, ctx, payload)
            keys = ",".join(row)
            db.execute(
                f"INSERT INTO requests({keys}) VALUES({','.join('%s' for _ in row)})",
                tuple(row.values()),
            )
            self.event(db, dict(row, effective_role_ids=ctx["role_ids"]), "queued")
            return row

    def ping(self):
        with self.connect() as db:
            db.execute("SELECT 1").fetchone()

    def has_queued_requests(self):
        with self.connect() as db:
            return bool(db.execute("SELECT 1 FROM requests WHERE state='queued' LIMIT 1").fetchone())

    def trace_events(self, request_pk, *, after=None):
        """Read events for a request already authorized by get()."""
        with self.connect() as db:
            if after is None:
                return db.execute(
                    "SELECT * FROM trace_events WHERE request_pk=%s ORDER BY seq LIMIT 1000",
                    (request_pk,),
                ).fetchall()
            return db.execute(
                "SELECT seq,event,metadata FROM trace_events WHERE request_pk=%s AND seq>%s "
                "ORDER BY seq LIMIT 100", (request_pk, after),
            ).fetchall()

    def get(self, ctx, request_id):
        with self.connect() as db:
            row = db.execute(
                (
                    "SELECT * FROM requests WHERE tenant_id=%s AND "
                    "subject_id=%s AND request_id=%s"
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
            db.execute("SELECT pg_advisory_xact_lock(19761201)")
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
                    "state='running',stage='starting',started_at=%s,deadline_at=%s,worker_lease=%s,attempts=attempts+1"
                    " WHERE request_pk=%s"
                ),
                (now, job["deadline_at"], job["worker_lease"], job["request_pk"]),
            )
            self.event(db, job, "running")
            return job

    def stage(self, job, name):
        with self.connect() as db:
            count = db.execute(
                (
                    "UPDATE requests SET stage=%s,policy_revision=%s WHERE "
                    "request_pk=%s AND state='running' AND worker_lease=%s"
                ),
                (name, job["policy_revision"], job["request_pk"], job["worker_lease"]),
            ).rowcount
            if count != 1:
                raise RuntimeError("lost worker lease")
            job["stage"] = name
            self.event(db, job, "running")

    def receipt_payload(self, job):
        payload = json.loads(job["payload"])
        keep = self.receipt_fields.get(job["kind"], ("company_id", "kind"))
        return json.dumps({key: value for key, value in payload.items() if key in keep})

    def finish(self, job, state, result=None, error_code=None):
        if state not in TERMINAL:
            raise ValueError("invalid terminal state")
        with self.connect() as db:
            now = time.time()
            receipt_payload = self.receipt_payload(job)
            count = db.execute(
                (
                    "UPDATE requests SET "
                    "state=%s,stage=%s,finished_at=%s,result_metadata=%s,error_code=%s,payload=%s,worker_lease=NULL"
                    " WHERE request_pk=%s AND state='running' AND "
                    "worker_lease=%s"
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
                receipt_payload = self.receipt_payload(job)
                db.execute(
                    (
                        "UPDATE requests SET "
                        "state='failed',stage='complete',finished_at=%s,error_code='worker_interrupted',payload=%s,worker_lease=NULL"
                        " WHERE request_pk=%s"
                    ),
                    (time.time(), receipt_payload, job["request_pk"]),
                )
                self.event(db, job, "failed", "worker_interrupted")

    def cleanup(self):
        with self.connect() as db:
            rows = db.execute(
                (
                    "SELECT request_pk FROM requests r WHERE "
                    "result_expiry<=%s AND state IN "
                    "('succeeded','needs_input','denied','failed','timed_out')"
                    " AND NOT EXISTS(SELECT 1 FROM audit_outbox a WHERE "
                    "a.request_pk=r.request_pk)"
                ),
                (time.time(),),
            ).fetchall()

            for row in rows:
                db.execute(
                    "DELETE FROM requests WHERE request_pk=%s", (row["request_pk"],)
                )
