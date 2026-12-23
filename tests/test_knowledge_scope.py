"""Integration tests on an isolated PostgreSQL schema in a dedicated test database."""

import asyncio
import hashlib
import json
import os
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from ceca_center.core.app import create_app
from ceca_center.settings import Settings


@unittest.skipUnless(os.getenv("AI_TEST_DATABASE_URL"), "requires a dedicated test database")
class KnowledgeScope(unittest.TestCase):
    def setUp(self):
        url = os.environ["AI_TEST_DATABASE_URL"]
        schema = "test_" + uuid4().hex
        with psycopg.connect(url) as db:
            db.execute(f"CREATE SCHEMA {schema}")

        def cleanup():
            with psycopg.connect(url) as db:
                db.execute(f"DROP SCHEMA {schema} CASCADE")

        self.addCleanup(cleanup)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = Settings(
            database_url=make_conninfo(url, options=f"-c search_path={schema}"),
            data_dir=folder,
            registry=folder / "clients.json",
            addons="knowledge",
            public_url="https://testserver",
            worker_enabled=False,
            min_memory_mb=0,
            job_memory_mb=0,
            min_disk_gb=0,
        )
        settings.registry.write_text(
            json.dumps(
                [
                    dict(
                        key_digest=hashlib.sha256(name.encode()).hexdigest(),
                        tenant_id="tenant",
                        subject_id=name,
                        role_ids=["service_user", "document_admin"],
                        allowed_company_ids=["sales", "default"],
                        enabled=True,
                        authorization_revision=1,
                        credential_expires_at=None,
                    )
                    for name in ("alice", "bob")
                ]
            ),
            encoding="utf-8",
        )
        settings.registry.chmod(0o600)
        self.app = create_app(settings)
        self.store = self.app.state.store
        self.client = self.enterContext(TestClient(self.app, base_url=settings.public_url))
        self.client.headers["Authorization"] = "Bearer alice"

    def test_receipt_and_revocation_outside_default(self):
        response = self.client.post(
            "/api/v1/knowledge",
            json={
                "workspace_id": "sales",
                "title": "契約",
                "markdown": "Điều khoản",
                "source": "Tài liệu 日本語",
                "license": "CC0",
            },
        )
        self.assertEqual(response.status_code, 202, response.text)
        job = self.store.claim()
        ctx = self.app.state.registry.resolve(job["credential_digest"])
        result = self.app.state.documents.ingest(job, json.loads(job["payload"]), ctx)
        self.store.finish(job, "succeeded", result)
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO request_sources VALUES(%s,%s,%s,%s)",
                (job["request_pk"], result["document_id"], result["version_id"], "page 1"),
            )
        key = hashlib.sha256(b"bob").hexdigest()
        bob = self.app.state.registry.resolve(key)
        for actor, space, expected in [(ctx, "sales", 1), (ctx, "default", 0), (bob, "sales", 0)]:
            env = self.app.state.addons.env(actor, space)
            self.assertEqual(len(env["knowledge.request_source"].search()), expected)
        url = "/api/v1/ai/requests/" + response.json()["request_id"]
        self.assertEqual(self.client.get(url).json()["state"], "succeeded")
        self.assertEqual(self.client.get(url + "/trace").json(), {"events": []})
        self.assertIn("event: completed", self.client.get(url + "/events").text)
        listed = self.client.get("/api/v1/knowledge?workspace_id=sales").json()["items"]
        self.assertEqual(listed[0]["source"], "Tài liệu 日本語")
        self.app.state.documents.set_access(ctx, result["document_id"], [])
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_upload_document_replay(self):
        upload = self.client.post(
            "/api/v1/uploads",
            data={"company_id": "sales"},
            files={"file": ("demo.md", "Chào 日本語".encode())},
        )
        self.assertEqual(upload.status_code, 201, upload.text)
        body = dict(
            company_id="sales",
            upload_id=upload.json()["upload_id"],
            title="Demo",
            grants=[dict(company_id="sales", role_id="service_user")],
            request_id=datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_" + str(uuid4()),
        )
        first = self.client.post("/api/v1/documents", json=body)
        self.assertEqual(first.status_code, 202, first.text)
        self.assertEqual(self.client.post("/api/v1/documents", json=body).json(), first.json())

    def test_origin_failure_rolls_back_admission(self):
        from ceca_center.addons.knowledge.service import enqueue

        state = self.app.state
        ctx = state.registry.resolve(hashlib.sha256(b"alice").hexdigest())
        upload = state.uploads.create(ctx, "sales", b"demo", "demo.md")
        payload = state.documents.ingest_payload(
            ctx,
            dict(
                company_id="sales",
                upload_id=upload["upload_id"],
                title="Demo",
                grants=[],
                request_id=datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_" + str(uuid4()),
            ),
        )
        with self.assertRaises(psycopg.errors.NotNullViolation):
            enqueue(self.store, ctx, payload, origin=("日本語", None))
        self.assertEqual(state.uploads.get(ctx, upload["upload_id"])["state"], "validated")
        self.assertIsNone(self.store.replay(ctx, payload))
        first = enqueue(self.store, ctx, payload, origin=("日本語", "CC0"))
        replay = enqueue(self.store, ctx, payload, origin=("日本語", "CC0"))
        self.assertEqual(first["request_pk"], replay["request_pk"])

    @unittest.skipUnless(os.getenv("AI_TEST_QDRANT_URL"), "requires isolated Qdrant")
    def test_real_qdrant_reindex_retry_and_revoke(self):
        from dataclasses import replace
        from unittest.mock import patch
        from ceca_center.models.schemas import ServiceError

        class Embeddings:
            def embed(self, texts, seconds):
                return [[1.0, 0.0] for _ in texts]

        settings = replace(self.store.settings, qdrant_url=os.environ["AI_TEST_QDRANT_URL"],
                           qdrant_api_key=os.getenv("AI_TEST_QDRANT_API_KEY",""),
                           qdrant_collection="test_"+uuid4().hex,
                           embedding_model="test",embedding_dimensions=2)
        app = create_app(settings, overrides={"provider": Embeddings()})
        state = app.state
        service = state.documents.retrieval
        collection = service.collection
        self.addCleanup(collection.request,"DELETE",missing=True)
        client = self.enterContext(TestClient(app,base_url=settings.public_url))
        reply = client.post("/api/v1/knowledge",headers={"Authorization":"Bearer alice"},json={
            "workspace_id":"sales","title":"日本語","markdown":"Điều khoản","source":"Test","license":"CC0"})
        self.assertEqual(reply.status_code,202,reply.text)
        job = state.store.claim()
        ctx = state.registry.resolve(job["credential_digest"])
        result = state.documents.ingest(job,json.loads(job["payload"]),ctx)
        state.store.finish(job,"succeeded",result)
        env = state.addons.env(ctx,"sales")
        self.assertEqual(service.manage(env,"status")["pending"],1)
        with patch.object(collection, "url","http://127.0.0.1:1/test"):
            service.tick()
            self.assertEqual(service.manage(env,"status")["retrying"],1)
            lexical = state.documents.retrieve(ctx,"sales","khoản")
            self.assertTrue(service.search(env,"demo",lexical))
            self.assertEqual(service.health(),"degraded")
            with patch.object(service,"store", type("Strict",(),{
                "settings":replace(settings,vector_fallback=False),
                "connect":state.store.connect})()):
                with self.assertRaises(ServiceError):
                    service.search(env,"demo",lexical)
        self.assertEqual(service.manage(env,"reindex"),{"queued":1,"collection":collection.name})
        service.next_poll = 0
        service.tick()
        self.assertEqual(service.manage(env,"status")["indexed"],1)
        self.assertEqual(service.search(env,"semantic",[])[0]["text"],"Điều khoản")
        self.assertEqual(service.health(),"hybrid")
        self.assertEqual(collection.search("other",[result["version_id"]],[1.,0.]),[])
        self.assertEqual(service.search(state.addons.env(ctx,"default"),"semantic",[]),[])
        state.documents.set_access(ctx,result["document_id"],[])
        self.assertEqual(service.search(env,"semantic",lexical),[])
        state.documents.withdraw(ctx,result["document_id"])
        service.tick()
        self.assertEqual(collection.search("tenant",[result["version_id"]],[1.,0.]),[])

    def test_mapped_crud_and_queue_share_the_outer_transaction(self):
        from dataclasses import replace
        import sqlalchemy as sa
        state = create_app(replace(self.store.settings, addons="study")).state
        ctx = state.registry.resolve(hashlib.sha256(b"alice").hexdigest())
        env = state.addons.env(ctx, "sales")
        topics = env["study.topic"]
        self.assertEqual(sa.inspect(topics.entity).local_table.name, "addon_study__topic")
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with state.store.atomic() as db:
                key = topics.create({"title":"Tài liệu 日本語"})
                self.assertEqual(db.execute("SELECT title FROM addon_study__topic WHERE id=%s",(key,)).fetchone()[0],"Tài liệu 日本語")
                with self.assertRaisesRegex(ValueError, "undo"):
                    with state.store.atomic():
                        topics.write(key, {"title":"changed"})
                        raise ValueError("undo")
                self.assertEqual(topics.read(key)["title"],"Tài liệu 日本語")
                self.assertEqual(env.registry.env(ctx,"default")["study.topic"].search(),[])
                state.store.event(db, dict(ctx, stage="atomic_orm_test"), "succeeded")
                raise RuntimeError("abort")
        self.assertEqual(topics.search(),[])
        with state.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM audit_outbox").fetchone()[0],0)

    @unittest.skipUnless(
        os.getenv("AI_TEST_QDRANT_URL") and os.getenv("AI_TEST_BGE_M3_URL"),
        "requires isolated Qdrant and an OpenAI-compatible BGE-M3 server",
    )
    def test_bge_m3_cross_language_reindex_and_revocation(self):
        """Index legacy PostgreSQL documents through the worker with no lexical fallback."""
        from dataclasses import replace
        from unittest.mock import patch

        docs = [
            ("Đổi trả", "Khách hàng được hoàn tiền trong vòng 14 ngày sau khi nhận sản phẩm."),
            ("Mạng", "Nhân viên đổi mật khẩu Wi-Fi vào thứ hai đầu tháng."),
            ("Nghỉ phép", "Đơn xin nghỉ phép cần có phê duyệt của trưởng phòng."),
        ]
        for title, text in docs:
            reply = self.client.post("/api/v1/knowledge", json={
                "workspace_id": "sales", "title": title, "markdown": text,
                "source": "Synthetic fixture", "license": "CC0",
            })
            self.assertEqual(reply.status_code, 202, reply.text)
            job = self.store.claim()
            ctx = self.app.state.registry.resolve(job["credential_digest"])
            result = self.app.state.documents.ingest(job, json.loads(job["payload"]), ctx)
            self.store.finish(job, "succeeded", result)

        settings = replace(
            self.store.settings, worker_enabled=True, vector_fallback=False,
            qdrant_url=os.environ["AI_TEST_QDRANT_URL"],
            qdrant_api_key=os.getenv("AI_TEST_QDRANT_API_KEY", ""),
            qdrant_collection="test_" + uuid4().hex, vector_timeout_seconds=30,
            embedding_model="bge-m3", embedding_dimensions=1024,
        )
        with patch.dict(os.environ, {
            "AI_EMBEDDING_PROVIDER_URL": os.environ["AI_TEST_BGE_M3_URL"],
            "AI_EMBEDDING_PROVIDER_API_KEY": os.getenv("AI_TEST_BGE_M3_API_KEY", ""),
        }):
            app = create_app(settings)
        registry = app.state.addons
        env = registry.env(ctx, "sales")
        retrieval = app.state.documents.retrieval
        self.addCleanup(retrieval.collection.request, "DELETE", missing=True)
        self.assertEqual(retrieval.manage(env, "status")["missing"], len(docs))
        self.assertEqual(retrieval.manage(env, "reindex")["queued"], len(docs))
        query = {"question": "What is the deadline for a refund?"}

        def search(scope, capability="knowledge.search"):
            return asyncio.run(registry.ai.call(scope, "rag", capability, query))

        with TestClient(app, base_url=settings.public_url):
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                status = retrieval.manage(env, "status")
                if status["indexed"] == len(docs) or status["retrying"]:
                    break
                time.sleep(0.5)
            self.assertEqual(status["indexed"], len(docs), status)
            self.assertEqual(search(env, "knowledge.lexical"), [])
            matches = search(env)
            self.assertEqual(matches[0]["text"], docs[0][1])
            self.assertEqual(search(registry.env(ctx, "default")), [])
            app.state.documents.set_access(ctx, matches[0]["document_id"], [])
            self.assertNotIn(matches[0]["document_id"], {r["document_id"] for r in search(env)})
