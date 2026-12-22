from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import json
import hashlib
from pathlib import Path
import tempfile
import time
import unittest
from uuid import uuid4
from psycopg.errors import NotNullViolation

from ceca_center.core.app import create_app
from ceca_center.models.schemas import ServiceError
from ceca_center.settings import Settings
from pg_fixture import isolated_database


class KnowledgePersistenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.settings = Settings(database_url=isolated_database(self), data_dir=Path(temp.name),
                                 addons="knowledge", worker_enabled=False, registry=Path(temp.name) / "clients.json")
        self.app = create_app(self.settings)
        self.store = self.app.state.store
        self.uploads = self.app.state.uploads
        self.registry = self.app.state.addons
        api_key = "knowledge-test-key"
        self.settings.registry.write_text(json.dumps([{
            "key_digest": hashlib.sha256(api_key.encode()).hexdigest(),
            "tenant_id": "tenant", "subject_id": "alice",
            "role_ids": ["service_user", "document_admin"],
            "allowed_company_ids": ["default"], "enabled": True,
            "authorization_revision": 1, "credential_expires_at": None,
        }]), encoding="utf8")
        self.settings.registry.chmod(0o600)
        self.ctx = dict(tenant_id="tenant", subject_id="alice", role_ids=["service_user", "document_admin"],
                        allowed_company_ids=["default"], authorization_revision=1, credential_digest=hashlib.sha256(api_key.encode()).hexdigest())

    def payload(self):
        upload = self.uploads.create(self.ctx, "default", "Tiếng Việt 日本語".encode(), "document.md")
        return dict(request_id=datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_" + str(uuid4()),
                    kind="ingest", company_id="default", upload_id=upload["upload_id"], document_id=str(uuid4()))

    def state(self, payload):
        return self.uploads.get(self.ctx, payload["upload_id"])["state"]

    def enqueue(self, payload, source=None, license=None, ctx=None):
        ctx = ctx or self.ctx
        workspace = payload["company_id"]
        with self.store.atomic():
            row = self.store.admit(ctx, payload, ctx["credential_digest"])
            if source is not None:
                self.registry.env(ctx, workspace)["knowledge.provenance_write"].create(
                    {"document_id": payload["document_id"],
                     "source": source, "license": license}
                )
        return row

    def test_atomic_admission_replay_and_conflict(self):
        payload = self.payload()
        first = self.enqueue(payload, source="日本語", license="CC0")
        self.assertEqual(self.state(payload), "reserved")
        again = self.enqueue(payload, source="日本語", license="CC0")
        self.assertEqual(first["request_pk"], again["request_pk"])
        with self.assertRaises(ServiceError) as conflict:
            self.enqueue(dict(payload, document_id="other"))
        self.assertEqual(conflict.exception.status, 409)
        other = dict(payload, request_id=self.payload()["request_id"])
        with self.assertRaises(ServiceError):
            self.enqueue(other)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM requests").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT source FROM knowledge_provenance").fetchone()[0], "日本語")

    def test_wrong_tenant_owner_workspace_expired_and_role(self):
        for change in ({"tenant_id": "other"}, {"subject_id": "other"},
                       {"allowed_company_ids": []}, {"role_ids": ["service_user"]}):
            payload = self.payload()
            with self.subTest(change=change), self.assertRaises(ServiceError):
                self.enqueue(payload, ctx=dict(self.ctx, **change))
            self.assertEqual(self.state(payload), "validated")
        payload = self.payload()
        with self.store.connect() as db:
            db.execute("UPDATE uploads SET expires_at=%s WHERE upload_id=%s", (time.time()-1, payload["upload_id"]))
        with self.assertRaises(ServiceError):
            self.enqueue(payload)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM requests").fetchone()[0], 0)

    def test_provenance_failure_rolls_back_reservation_queue_and_audit(self):
        payload = self.payload()
        with self.store.connect() as db:
            count = db.execute("SELECT count(*) FROM audit_outbox").fetchone()[0]
        with self.assertRaises(NotNullViolation):
            self.enqueue(payload, source="日本語", license=None)
        self.assertEqual(self.state(payload), "validated")
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM requests").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM audit_outbox").fetchone()[0], count)

    def test_knowledge_schema_is_optional_and_legacy_rows_survive_restart(self):
        payload = self.payload()
        row = self.enqueue(payload, source="Tiếng Việt 日本語", license="CC0")
        with self.store.connect() as db:
            db.execute("INSERT INTO request_sources VALUES(%s,%s,%s,%s)",
                       (row["request_pk"], payload["document_id"], "version-old", "section-old"))
            db.execute("UPDATE ai_modules SET version='1.2' WHERE name='knowledge'")
        app = create_app(self.settings)
        self.assertEqual(self.enqueue(payload)["request_pk"], row["request_pk"])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT location FROM request_sources").fetchone()[0], "section-old")
            self.assertEqual(db.execute("SELECT source FROM knowledge_provenance").fetchone()[0], "Tiếng Việt 日本語")
            self.assertEqual(db.execute("SELECT version FROM ai_modules WHERE name='knowledge'").fetchone()[0], "1.3")
        empty_settings = replace(self.settings, database_url=isolated_database(self), addons="")
        empty = create_app(empty_settings)
        with empty.state.store.connect() as db:
            for name in ("uploads", "request_sources", "knowledge_provenance", "knowledge_documents"):
                self.assertIsNone(db.execute("SELECT to_regclass(%s)", (name,)).fetchone()[0])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM uploads").fetchone()[0], 1)

    def test_receipt_retains_only_declared_fields_after_recovery(self):
        payload = dict(self.payload(), private_text="must disappear")
        self.enqueue(payload)
        job = self.store.claim()
        self.store.recover()
        row = self.store.get(self.ctx, payload["request_id"])
        self.assertEqual(json.loads(row["payload"]), {
            key: payload[key] for key in ("company_id", "kind", "upload_id")})
        self.assertEqual(row["error_code"], "worker_interrupted")
        self.assertIsNotNone(job)

    def test_concurrent_requests_cannot_reserve_same_upload(self):
        first = self.payload()
        second = dict(first, request_id=datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_" + str(uuid4()))

        def submit(payload):
            try:
                return self.enqueue(payload)["state"]
            except ServiceError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, (first, second)))
        self.assertCountEqual(results, ["queued", "upload_unavailable"])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM requests").fetchone()[0], 1)
