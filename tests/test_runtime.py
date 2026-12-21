import asyncio
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from ai_center.main import create_app
from ai_center.models.schemas import ServiceError
from ai_center.runtime.identity import COOKIE
from ai_center.settings import Settings


class FakeProvider:
    def __init__(self, settings):
        self.settings = settings
        self.calls = []
        self.failure = False
        self.on_delta = None

    async def tokens(self, messages):
        self.calls.append(messages)
        yield "Kết quả "
        if self.on_delta:
            self.on_delta()
        if self.failure:
            raise ServiceError(502, "provider_failed")
        await asyncio.sleep(0.001)
        yield "đã kiểm tra [1]."


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.settings = Settings(
            data_dir=self.path,
            registry=self.path / "clients.json",
            worker_enabled=False,
            public_url="https://testserver",
            provider_url="http://127.0.0.1:9999/v1",
            provider_model="test-model",
            min_memory_mb=0,
            job_memory_mb=0,
            min_disk_gb=0,
            api_requests_per_minute=1000,
            chat_requests_per_minute=100,
        )
        self.registry = []
        self.add_key(
            "alice",
            "tenant-a",
            "alice",
            ["service_user", "document_admin", "dataset_admin", "sample_collect"],
        )
        self.add_key("bob", "tenant-b", "bob", ["service_user", "document_admin"])
        self.add_key("reader", "tenant-a", "reader", ["service_user"])
        self.provider = FakeProvider(self.settings)
        self.app = create_app(self.settings, provider=self.provider)
        self.client = TestClient(self.app, base_url="https://testserver")
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()

    def add_key(self, key, tenant, subject, roles):
        self.registry.append(
            {
                "key_digest": hashlib.sha256(key.encode()).hexdigest(),
                "tenant_id": tenant,
                "subject_id": subject,
                "role_ids": roles,
                "allowed_company_ids": ["default"],
                "enabled": True,
                "authorization_revision": 1,
                "credential_expires_at": None,
            }
        )
        self.settings.registry.write_text(json.dumps(self.registry))
        self.settings.registry.chmod(0o600)

    def h(self, key="alice"):
        return {"Authorization": "Bearer " + key}

    def post_chat(self, **values):
        return self.client.post(
            "/api/v1/chat",
            headers=self.h(),
            json={"question": "Quy trình kiểm tra tài liệu", "stream": False, **values},
        )

    def seed_document(self):
        response = self.client.post(
            "/api/v1/knowledge",
            headers=self.h(),
            json={
                "title": "Quy trình",
                "markdown": "# Quy trình\n\nKiểm tra tài liệu trước khi xuất bản.\n",
                "source": "authored test fixture",
                "license": "CC0-1.0",
            },
        )
        self.assertEqual(response.status_code, 202, response.text)
        job = self.app.state.store.claim()
        payload = json.loads(job["payload"])
        ctx = self.app.state.registry.resolve(job["credential_digest"])
        result = self.app.state.documents.ingest(job, payload, ctx)
        self.app.state.store.finish(job, "succeeded", result)
        return response.json()["document_id"]

    def test_generic_boot_has_no_odoo_invoke_or_classifier_requirement(self):
        self.assertEqual(self.client.get("/health/live").json()["profile"], "generic")
        self.assertEqual(self.client.get("/health/ready").status_code, 200)
        self.assertFalse(hasattr(self.app.state, "execution"))
        self.assertNotIn("/api/v1/ai/invoke", self.app.openapi()["paths"])

    def test_authentication_and_untrusted_role_fields(self):
        self.assertEqual(self.client.get("/api/v1/me").status_code, 401)
        self.assertEqual(
            self.client.get("/api/v1/me", headers=self.h("unknown")).status_code, 401
        )
        self.assertEqual(
            self.client.get("/api/v1/me", headers=self.h("reader")).json()["role_ids"],
            ["service_user"],
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/conversations", headers=self.h(), json={"roles": ["admin"]}
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/me", headers={**self.h(), "X-AI-Actor": "spoofed"}
            ).status_code,
            403,
        )

    def test_google_identity_is_subject_based_with_isolated_personal_tenants(self):
        a = self.app.state.registry.google_login(
            {"sub": "a", "email": "same@example.test", "email_verified": True}
        )
        b = self.app.state.registry.google_login(
            {"sub": "b", "email": "same@example.test", "email_verified": True}
        )
        ctxa = self.app.state.registry.authenticate("Bearer " + a)
        ctxb = self.app.state.registry.authenticate("Bearer " + b)
        self.assertNotEqual(ctxa["tenant_id"], ctxb["tenant_id"])
        self.assertNotIn("dataset_admin", ctxa["role_ids"])
        with self.assertRaises(ServiceError):
            self.app.state.registry.google_login(
                {"sub": "a", "email": "same@example.test", "email_verified": False}
            )

    def test_cookie_csrf_logout_and_current_membership_revocation(self):
        token = self.app.state.registry.google_login(
            {"sub": "a", "email": "a@example.test", "email_verified": True}
        )
        self.client.cookies.set(COOKIE, token)
        session = self.client.get("/auth/session").json()
        self.assertEqual(
            self.client.post("/api/v1/conversations", json={}).status_code, 403
        )
        csrf = {"Origin": "https://testserver", "X-CSRF-Token": session["csrf_token"]}
        self.assertEqual(
            self.client.post(
                "/api/v1/conversations", headers=csrf, json={}
            ).status_code,
            201,
        )
        self.assertEqual(
            self.client.post("/auth/logout", headers=csrf).status_code, 200
        )
        self.assertEqual(self.client.get("/api/v1/me").status_code, 401)
        token = self.app.state.registry.google_login(
            {"sub": "a", "email": "a@example.test", "email_verified": True}
        )
        self.client.cookies.set(COOKIE, token)
        with self.app.state.store.connect() as db:
            db.execute("UPDATE memberships SET enabled=0")
        self.assertEqual(self.client.get("/api/v1/me").status_code, 401)

    def test_session_expiry_and_api_key_revocation_apply_immediately(self):
        token = self.app.state.registry.google_login(
            {"sub": "a", "email": "a@example.test", "email_verified": True}
        )
        with self.app.state.store.connect() as db:
            db.execute("UPDATE web_sessions SET expires=0")
        self.assertEqual(
            self.client.get("/api/v1/me", headers=self.h(token)).status_code, 401
        )
        self.registry[0]["enabled"] = False
        self.settings.registry.write_text(json.dumps(self.registry))
        self.assertEqual(
            self.client.get("/api/v1/me", headers=self.h()).status_code, 401
        )

    def test_tenant_and_owner_isolation_for_conversations_and_deletion(self):
        result = self.post_chat()
        self.assertEqual(result.status_code, 200, result.text)
        identity = result.json()["conversation_id"]
        for key in ["bob", "reader"]:
            self.assertEqual(
                self.client.get(
                    "/api/v1/conversations/" + identity, headers=self.h(key)
                ).status_code,
                404,
            )
            self.assertEqual(
                self.client.delete(
                    "/api/v1/conversations/" + identity, headers=self.h(key)
                ).status_code,
                404,
            )
        self.assertEqual(
            self.client.delete(
                "/api/v1/conversations/" + identity, headers=self.h()
            ).status_code,
            204,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/conversations/" + identity, headers=self.h()
            ).status_code,
            404,
        )

    def test_real_langgraph_records_turns_and_replays_without_second_provider_call(
        self,
    ):
        identity = self.client.post(
            "/api/v1/conversations", headers=self.h(), json={}
        ).json()["id"]
        request = str(uuid4())
        first = self.post_chat(conversation_id=identity, request_id=request)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertIn("Kết quả", first.json()["answer"])
        second = self.post_chat(conversation_id=identity, request_id=request)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json()["replayed"])
        self.assertEqual(len(self.provider.calls), 1)
        conflict = self.post_chat(
            conversation_id=identity, request_id=request, rag=True
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(
            len(
                self.client.get(
                    "/api/v1/conversations/" + identity, headers=self.h()
                ).json()["turns"]
            ),
            1,
        )

    def test_sse_emits_deltas_sources_and_completion(self):
        response = self.post_chat(stream=True)
        self.assertEqual(response.status_code, 200, response.text)
        for event in ["sources", "delta", "completed"]:
            self.assertIn("event: " + event, response.text)
        self.assertIn("Kết quả", response.text)

    def test_provider_failure_is_partial_and_does_not_poison_history(self):
        self.provider.failure = True
        response = self.post_chat(stream=True)
        self.assertIn("event: failed", response.text)
        self.assertNotIn("event: completed", response.text)
        with self.app.state.store.connect() as db:
            self.assertEqual(
                db.execute("SELECT state FROM chat_turns").fetchone()[0], "failed"
            )
            self.assertIsNone(
                db.execute("SELECT active_run FROM conversations").fetchone()[0]
            )
            self.assertIsNone(db.execute("SELECT answer FROM chat_turns").fetchone()[0])

    def test_actual_body_size_and_untrusted_host(self):
        response = self.client.post(
            "/api/v1/chat",
            headers={**self.h(), "Content-Length": "1"},
            content=b"x" * 66000,
        )
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(
            self.client.get(
                "/health/live", headers={"Host": "attacker.test"}
            ).status_code,
            400,
        )

    def test_shared_rate_limit_and_no_raw_identity_in_buckets(self):
        identity = self.app.state.registry
        identity.rate("example:alice", 1)
        from ai_center.runtime.identity import Identity

        other = Identity(self.app.state.store)
        with self.assertRaises(ServiceError) as result:
            other.rate("example:alice", 1)
        self.assertEqual(result.exception.status, 429)
        with self.app.state.store.connect() as db:
            self.assertNotIn(
                "alice", db.execute("SELECT bucket FROM api_windows").fetchone()[0]
            )

    def test_generation_lease_is_shared_and_cannot_duplicate_a_conversation(self):
        ctx = self.app.state.registry.authenticate("Bearer alice")
        c = self.app.state.conversations
        identity = c.create(ctx, "default")["id"]
        turn = c.begin(ctx, identity, str(uuid4()), "first")
        with self.assertRaises(ServiceError) as result:
            c.begin(ctx, identity, str(uuid4()), "second")
        self.assertEqual(result.exception.code, "conversation_busy")
        c.fail(turn, "cancelled")
        self.assertEqual(
            c.begin(ctx, identity, str(uuid4()), "second")["state"], "running"
        )

    def test_rag_ingestion_is_scoped_grounded_and_requires_evidence(self):
        doc = self.seed_document()
        response = self.post_chat(rag=True)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["sources"][0]["document_id"], doc)
        self.assertIn("Kiểm tra tài liệu", self.provider.calls[-1][0]["content"])
        self.assertEqual(
            self.client.get("/api/v1/knowledge", headers=self.h("bob")).json()["items"],
            [],
        )
        other = self.client.post(
            "/api/v1/chat",
            headers=self.h("bob"),
            json={"question": "Kiểm tra tài liệu", "rag": True, "stream": False},
        )
        self.assertEqual(other.status_code, 422, other.text)

    def test_document_revocation_stops_stream_and_blocks_old_grounded_history(self):
        doc = self.seed_document()
        first = self.post_chat(rag=True)
        self.assertEqual(first.status_code, 200, first.text)
        identity = first.json()["conversation_id"]

        def revoke():
            with self.app.state.store.connect() as db:
                db.execute("DELETE FROM access_grants WHERE document_id=?", (doc,))

        self.provider.on_delta = revoke
        response = self.post_chat(conversation_id=identity, rag=True, stream=True)
        self.assertIn("event: failed", response.text)
        self.assertNotIn("event: completed", response.text)
        self.assertEqual(
            self.client.get(
                "/api/v1/conversations/" + identity, headers=self.h()
            ).status_code,
            403,
        )

    def test_document_admin_and_dataset_admin_are_distinct(self):
        response = self.client.post(
            "/api/v1/knowledge",
            headers=self.h("reader"),
            json={
                "title": "Private",
                "markdown": "private",
                "source": "author",
                "license": "CC0",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            self.client.get(
                "/api/v1/feedback/export", headers=self.h("bob")
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/openapi.json", headers=self.h("reader")).status_code, 403
        )
        self.assertEqual(
            self.client.get("/openapi.json", headers=self.h()).status_code, 200
        )

    def test_feedback_does_not_implicitly_opt_in_to_training(self):
        result = self.post_chat().json()
        response = self.client.put(
            "/api/v1/turns/" + result["turn_id"] + "/feedback",
            headers=self.h(),
            json={"rating": 1},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["training_consent"])
        self.assertEqual(
            self.client.get("/api/v1/feedback/export", headers=self.h()).json()[
                "items"
            ],
            [],
        )
        response = self.client.put(
            "/api/v1/turns/" + result["turn_id"] + "/feedback",
            headers=self.h(),
            json={"rating": 1, "consent": True},
        )
        self.assertEqual(response.status_code, 403)

    def test_google_configuration_is_explicit_and_public_http_is_rejected(self):
        self.assertEqual(self.client.get("/auth/google/login").status_code, 503)
        with self.assertRaises(ValueError):
            Settings(google_client_id="client-without-secrets")
        with self.assertRaises(ValueError):
            Settings(public_url="http://public.example.com")
        with self.assertRaises(ValueError):
            Settings(cors_origins="*")

    def test_google_callback_rejects_state_failure_and_sets_secure_opaque_cookie(self):
        from dataclasses import replace
        from unittest.mock import AsyncMock, patch

        from authlib.integrations.base_client.errors import OAuthError

        config = replace(
            self.settings,
            google_client_id="client",
            google_client_secret="not-a-real-secret",
            oauth_session_secret="x" * 48,
        )
        app = create_app(config, provider=self.provider)
        with TestClient(app, base_url="https://testserver") as client:
            with patch.object(
                app.state.oauth.google,
                "authorize_access_token",
                new=AsyncMock(side_effect=OAuthError(error="mismatching_state")),
            ):
                self.assertEqual(
                    client.get("/auth/google/callback?state=bad&code=bad").status_code,
                    400,
                )
            claims = {
                "iss": "https://accounts.google.com",
                "sub": "route-user",
                "email": "route@example.test",
                "email_verified": True,
            }
            with patch.object(
                app.state.oauth.google,
                "authorize_access_token",
                new=AsyncMock(return_value={"userinfo": claims}),
            ):
                response = client.get(
                    "/auth/google/callback?state=library-validated&code=library-validated"
                )
                self.assertEqual(response.status_code, 200, response.text)
                cookies = ";".join(response.headers.get_list("set-cookie"))
                self.assertIn("HttpOnly", cookies)
                self.assertIn("Secure", cookies)
                self.assertIn("SameSite=lax", cookies)
                self.assertNotIn("access_token", response.text)
                self.assertEqual(client.get("/auth/session").status_code, 200)

    def test_rag_long_questions_retrieve_and_withdrawal_blocks_past_turns(self):
        doc = self.seed_document()
        response = self.post_chat(
            question="Hãy giúp tôi kiểm tra tài liệu và giải thích đầy đủ các bước trước khi thực hiện xuất bản cho người đọc",
            rag=True,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            self.client.delete(
                "/api/v1/documents/" + doc, headers=self.h()
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/conversations/" + response.json()["conversation_id"],
                headers=self.h(),
            ).status_code,
            403,
        )

    def test_collection_consent_is_revocable_and_corrections_need_review(self):
        from dataclasses import replace

        app = create_app(
            replace(self.settings, collect_samples=True), provider=self.provider
        )
        with TestClient(app, base_url="https://testserver") as client:
            result = client.post(
                "/api/v1/chat",
                headers=self.h(),
                json={"question": "Hello", "stream": False},
            ).json()
            url = "/api/v1/turns/" + result["turn_id"] + "/feedback"
            response = client.put(
                url,
                headers=self.h(),
                json={"rating": -1, "correction": "Reviewed later", "consent": True},
            )
            self.assertEqual(response.status_code, 200, response.text)
            data = client.get("/api/v1/feedback/export", headers=self.h()).json()
            self.assertEqual(data["review_state"], "pending")
            self.assertEqual(len(data["items"]), 1)
            client.put(url, headers=self.h(), json={"rating": 1, "consent": False})
            self.assertEqual(
                client.get("/api/v1/feedback/export", headers=self.h()).json()["items"],
                [],
            )

    def test_openai_compatibility_preserves_client_context_and_conversation(self):
        payload = {
            "model": "test-model",
            "stream": True,
            "messages": [
                {"role": "system", "content": "Return only JSON"},
                {"role": "user", "content": "Edit my document"},
            ],
        }
        response = self.client.post(
            "/api/v1/chat/completions", headers=self.h(), json=payload
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("data: [DONE]", response.text)
        self.assertIn('"content": "Kết quả "', response.text)
        conversation = response.headers["x-conversation-id"]
        payload.update(conversation_id=conversation, stream=False)
        payload["messages"][-1]["content"] = "Second edit"
        second = self.client.post(
            "/api/v1/chat/completions", headers=self.h(), json=payload
        )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["conversation_id"], conversation)
        # Client conversation is authoritative input; backend turns aren't appended a second time.
        self.assertEqual(len(self.provider.calls[-1]), 3)
        self.assertEqual(self.provider.calls[-1][-1]["content"], "Second edit")
        self.assertEqual(self.provider.calls[-1][1]["role"], "user")

    def test_compatible_requests_bind_all_messages_and_reject_provider_override(self):
        conversation = self.client.post(
            "/api/v1/conversations", headers=self.h(), json={}
        ).json()["id"]
        payload = {
            "conversation_id": conversation,
            "request_id": str(uuid4()),
            "stream": False,
            "messages": [
                {"role": "system", "content": "One"},
                {"role": "user", "content": "Same question"},
            ],
        }
        response = self.client.post(
            "/api/v1/chat/completions", headers=self.h(), json=payload
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload["messages"][0]["content"] = "Different instructions"
        self.assertEqual(
            self.client.post(
                "/api/v1/chat/completions", headers=self.h(), json=payload
            ).status_code,
            409,
        )
        payload["model"] = "caller-selected-model"
        self.assertEqual(
            self.client.post(
                "/api/v1/chat/completions", headers=self.h(), json=payload
            ).status_code,
            422,
        )

    def test_compatible_failure_never_emits_done(self):
        self.provider.failure = True
        response = self.client.post(
            "/api/v1/chat/completions",
            headers=self.h(),
            json={"messages": [{"role": "user", "content": "Hello"}]},
        )
        self.assertIn('"error"', response.text)
        self.assertNotIn("[DONE]", response.text)


if __name__ == "__main__":
    unittest.main()
