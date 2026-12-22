import asyncio
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from ceca_center.main import create_app
from pg_fixture import isolated_database
from ceca_center.models.schemas import ServiceError
from ceca_center.runtime.identity import COOKIE
from ceca_center.settings import Settings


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
            database_url=isolated_database(self),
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

    def test_registered_ingestion_worker(self):
        import time
        from dataclasses import replace

        app = create_app(replace(self.settings, worker_enabled=True, addons="knowledge"))
        with TestClient(app, base_url="https://testserver") as client:
            response = client.post(
                "/api/v1/knowledge", headers=self.h(),
                json={"title": "Kiểm tra", "markdown": "# 日本語\n\nTài liệu thử.",
                      "source": "test", "license": "CC0"},
            )
            self.assertEqual(response.status_code, 202, response.text)
            path = "/api/v1/ai/requests/" + response.json()["request_id"]
            for _ in range(50):
                receipt = client.get(path, headers=self.h())
                self.assertEqual(receipt.status_code, 200, receipt.text)
                if receipt.json()["state"] not in ("queued", "running"):
                    break
                time.sleep(0.1)
            self.assertEqual(receipt.json()["state"], "succeeded", receipt.text)

    def test_restart_and_empty_selection(self):
        from dataclasses import replace

        path = "/api/v1/conversations"
        created = self.client.post(path, json={}, headers=self.h())
        self.assertEqual(created.status_code, 201)
        for selection, status in [("", 404), ("chat", 200)]:
            app = create_app(replace(self.settings, addons=selection), provider=self.provider)
            with TestClient(app, base_url="https://testserver") as client:
                result = client.get(path, headers=self.h())
                self.assertEqual(result.status_code, status)
                if status == 200:
                    self.assertIn(created.json()["id"], result.text)

    def test_capability_denies_bad_role_and_untrusted_arguments(self):
        from dataclasses import replace

        self.add_key("reviewer", "tenant-a", "reviewer", ["dataset_admin"])
        app = create_app(replace(self.settings, addons="study"), provider=self.provider)
        registry = app.state.addons

        def env(key):
            return registry.env(app.state.registry.authenticate("Bearer " + key), "default")

        with self.assertRaisesRegex(ServiceError, "forbidden"):
            env("reviewer")["study.topic"].search()
        with self.assertRaisesRegex(ServiceError, "forbidden"):
            asyncio.run(registry.ai.call(env("reviewer"), "agent", "chat.answer", {"question": "test"}))
        with self.assertRaisesRegex(ServiceError, "invalid_capability_input"):
            asyncio.run(registry.ai.call(env("reader"), "agent", "chat.answer",
                                         {"question": "test", "workspace_id": "other"}))
        self.assertFalse(self.provider.calls)

    def test_workflow_review_and_recovery(self):
        from dataclasses import replace
        from ceca_center.models.schemas import ServiceError
        self.add_key("checker", "tenant-a", "checker", ["workflow_approver"])
        app = create_app(replace(self.settings, addons="study_review"))
        reg = app.state.addons
        engine = reg.ai.workflows

        def env(user):
            return reg.env(reg.identity.authenticate("Bearer " + user), "default")

        owner = env("alice")
        key = engine.start(owner, "study.propose", {"title": "日本語"})
        self.assertTrue(engine.claim())
        self.assertFalse(engine.tick())
        with reg.store.connect() as db:
            db.execute("UPDATE ai_runs SET due=0 WHERE id=%s", (key,))
        engine.tick()
        engine.tick()
        review = env("checker")
        self.assertEqual(engine.manage(review, key)["state"], "waiting")
        for user in ("alice", "bob", "reader"):
            with self.assertRaises(ServiceError):
                engine.manage(env(user), key, "approve", 2)
        with self.assertRaises(ServiceError):
            engine.manage(review, key, "approve", 1)
        engine.manage(review, key, "approve", 2)
        with self.assertRaises(ServiceError):
            engine.manage(review, key, "approve", 2)
        engine.tick()
        result = engine.manage(owner, key)
        self.assertEqual(result["state"], "succeeded", result)
        self.assertEqual(owner["study.topic"].read(result["data"]["topic"])["title"], "日本語")
        draft = engine.start(owner, "study.propose", {"title": "draft", "draft": True})
        engine.tick()
        self.assertNotIn("topic", engine.manage(owner, draft)["data"])

    def test_ops_cli_worker(self):
        import io
        import time
        from dataclasses import replace
        from unittest.mock import patch
        from ceca_center.ops import main
        app = create_app(replace(self.settings, addons="study_review", worker_enabled=True))
        path = self.path / "operator.key"
        path.write_text("alice", encoding="utf8")

        def cli(*args):
            out = io.StringIO()
            with patch("ceca_center.ops.create_app", return_value=app), patch("sys.stdout", out):
                main(["--key-file", str(path), *args])
            return json.loads(out.getvalue())

        async def exercise():
            async with app.router.lifespan_context(app):
                with patch("sys.stdin", io.StringIO('{"title":"CLI","draft":true}')):
                    key = cli("start", "study.propose")["id"]
                end = time.monotonic() + 5
                while time.monotonic() < end and cli("show", key)["state"] == "queued":
                    await asyncio.sleep(.1)
                self.assertEqual(cli("list")[0]["state"], "succeeded")
                self.assertEqual(cli("metrics"), [])
        asyncio.run(exercise())

    def test_agent_chain_restart_and_revocation(self):
        from dataclasses import replace
        def boot():
            reg = create_app(replace(self.settings, addons="study_review"), provider=self.provider).state.addons
            return reg.ai.workflows, reg.env(reg.identity.authenticate("Bearer alice"), "default")
        engine, env = boot()
        key = engine.start(env, "study.review_answer", {"question":"日本語"})
        engine.tick()
        self.assertEqual(engine.manage(env, key)["step"], "review")
        engine, env = boot()
        engine.tick()
        result = engine.manage(env, key)
        self.assertEqual(result["state"], "succeeded", result)
        self.assertIn(result["data"]["draft"]["answer"], self.provider.calls[-1][-1]["content"])
        self.assertEqual(set(result["data"]["final"]), {"answer"})
        with env.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM ai_spend WHERE run_id=%s", (key,)).fetchone()[0], 2)
        key = engine.start(env, "study.review_answer", {"question":"Tiếng Việt"})
        engine.tick()
        self.registry[0]["role_ids"] = ["document_admin"]
        self.settings.registry.write_text(json.dumps(self.registry), encoding="utf8")
        engine.tick()
        self.assertEqual(len(self.provider.calls), 3)
        with env.store.connect() as db:
            self.assertEqual(db.execute("SELECT error FROM ai_runs WHERE id=%s", (key,)).fetchone()[0],
                             "access_denied")

    def test_agent_budget_and_eval(self):
        from dataclasses import replace
        from ceca_center.addons.ai_base import Case
        from unittest.mock import patch
        self.add_key("tester", "tenant-a", "tester", ["service_user", "config_admin", "ai_evaluator"])
        reg = create_app(replace(self.settings, addons="study_review"), provider=self.provider).state.addons
        def env(key):
            return reg.env(reg.identity.authenticate("Bearer " + key), "default")
        tester = env("tester")
        suites = reg.ai.evaluations
        suites.add("demo", [Case("ok", "study.draft", {"question":"private-input"}, ("kết quả",)),
                            Case("bad", "study.reviewer", {"question":"review"}, ("missing",))])
        with self.assertRaises(ServiceError):
            asyncio.run(suites.run(env("reader"), "demo"))
        report = asyncio.run(suites.run(tester, "demo"))
        self.assertEqual(report["passed"], 1)
        self.assertTrue(report["cases"][0]["calls"])
        self.assertTrue(report["cases"][0]["prompt_hash"])
        self.assertNotIn("private-input", json.dumps(report))
        self.assertEqual(suites.history(tester, "demo")[0]["id"], report["id"])
        with self.assertRaisesRegex(ServiceError, "two_evaluations_required"):
            suites.compare(tester, "demo")
        self.provider.failure = True
        asyncio.run(suites.run(tester, "demo"))
        with reg.store.connect() as db:
            db.execute("UPDATE ai_evaluations SET created=now() WHERE suite='demo'")
        self.assertEqual(suites.compare(tester, "demo")["regressions"], ["ok"])
        router = reg.ai.router
        reg.config.set_param(tester, "ai_base.daily_tokens", self.settings.provider_output_tokens + 100)
        from concurrent.futures import ThreadPoolExecutor
        def reserve(name):
            try:
                return router.reserve(env(name), "study.draft", "chat.default", [])
            except ServiceError as exc:
                self.assertEqual(exc.code, "daily_budget_exceeded")
                return None
        with ThreadPoolExecutor(2) as pool:
            reservations = list(pool.map(reserve, ("reader", "tester")))
        self.assertEqual(reservations.count(None), 1)
        reservation = next(filter(None, reservations))
        with self.assertRaisesRegex(ServiceError, "daily_budget_exceeded"):
            router.reserve(env("reader"), "study.reviewer", "chat.default", [])
        router.settle(reservation, "chat.default", [3, 5])
        reg.config.set_param(tester, "ai_base.daily_microusd", 1)
        engine = reg.ai.workflows
        key = engine.start(tester, "study.review_answer", {"question": "test"})
        previous_calls = len(self.provider.calls)
        engine.tick()
        self.assertEqual(engine.manage(tester, key)["error"], "budget_price_missing")
        self.assertEqual(len(self.provider.calls), previous_calls)
        with self.assertRaisesRegex(ServiceError, "budget_price_missing"):
            router.reserve(tester, "study.draft", "chat.default", [])
        with patch.dict("os.environ", {"AI_OPENAI_INPUT_USD_PER_M":"1","AI_OPENAI_OUTPUT_USD_PER_M":"1"}):
            router.policies["restricted"] = {"daily_microusd": 1}
            with self.assertRaisesRegex(ServiceError, "daily_budget_exceeded"):
                router.reserve(env("bob"), "restricted", "openai", [])

    def test_safe_provider_fallback(self):
        from dataclasses import replace
        from unittest.mock import patch
        import httpx
        real = httpx.AsyncClient
        attempts = []
        def handle(req):
            attempts.append(req.url.host)
            if len(attempts) == 1:
                raise httpx.ConnectError("unreachable")
            data = b'data: {"choices":[{"delta":{"content":"OK"}}]}\n\n'
            if len(attempts) == 2:
                data += b'data: [DONE]\n\n'
            return httpx.Response(200, headers={"content-type":"text/event-stream"}, content=data)
        with patch.dict("os.environ", {"AI_AGENT_POLICIES":'{"chat":{"providers":["openai","ollama"]}}',
                "AI_OPENAI_MODEL":"first","AI_OPENAI_API_KEY":"fake","AI_OLLAMA_MODEL":"second"}), patch(
                "ceca_center.addons.ai_base.provider.httpx.AsyncClient",
                side_effect=lambda **kw: real(transport=httpx.MockTransport(handle), **kw)):
            app = create_app(replace(self.settings, addons="chat,provider_openai,provider_ollama"))
            with TestClient(app, base_url="https://testserver") as client:
                def send():
                    return client.post("/api/v1/chat", headers=self.h(), json={"question":"test","stream":False})
                self.assertEqual(send().json()["answer"], "OK")
                self.assertEqual(send().status_code, 502)
                self.assertEqual(attempts, ["api.openai.com", "127.0.0.1", "api.openai.com"])

    def test_external_steps_and_reconciliation(self):
        from dataclasses import replace
        from ceca_center.addons.workflow import Flow, External
        from pydantic import BaseModel
        self.add_key("ops", "tenant-a", "ops", ["service_user", "workflow_reconcile"])
        app = create_app(replace(self.settings, addons="workflow,chat"), provider=self.provider)
        reg = app.state.addons
        engine = reg.ai.workflows
        owner = reg.env(reg.identity.authenticate("Bearer ops"), "default")
        class Ask(BaseModel):
            question: str
        sent = []
        async def send(env, args, operation):
            sent.append(operation)
            raise TimeoutError
        engine.add(Flow("demo", "1", Ask, {
            "start": External("chat.answer", ("question",), "reply", "send"),
            "send": External(send, ("reply",), "receipt"),
        }))
        key = engine.start(owner, "demo", {"question": "日本語"}, "r1")
        self.assertEqual(key, engine.start(owner, "demo", {"question": "日本語"}, "r1"))
        with self.assertRaises(ServiceError):
            engine.start(owner, "demo", {"question": "changed"}, "r1")
        engine.tick()
        self.assertIn("answer", engine.manage(owner, key)["data"]["reply"])
        engine.tick()
        row = engine.manage(owner, key)
        self.assertEqual(row["state"], "uncertain")
        self.assertFalse(engine.tick())
        with self.assertRaises(ServiceError):
            engine.manage(owner, key, "retry")
        self.assertEqual(sent, [row["operation_id"]])
        engine.manage(owner, key, "reconcile", row["transitions"], {"id": "confirmed"})
        self.assertEqual(engine.manage(owner, key)["state"], "succeeded")

    def test_workspace_credentials(self):
        from cryptography.fernet import Fernet
        from unittest.mock import patch
        self.add_key("admin", "tenant-a", "ops", ["secret_admin", "config_admin"])
        reg = self.app.state.addons
        def env(name):
            return reg.env(reg.identity.authenticate("Bearer " + name), "default")
        key = self.path / "master"
        key.write_bytes(Fernet.generate_key())
        key.chmod(0o600)
        with patch.dict("os.environ", {"CECA_MASTER_KEY_FILE": str(key)}):
            with self.assertRaises(ServiceError):
                reg.secrets.manage(env("alice"), "chat.api_key", "set", "blocked")
            reg.secrets.manage(env("admin"), "chat.api_key", "set", "private-test-key")
            reg.config.set_param(env("admin"), "chat.model", "workspace-model")
            self.assertEqual(reg.ai.provider_models["chat.default"](env("alice")), "workspace-model")
            self.assertEqual(reg.secrets.resolve(env("alice"), "chat.api_key"), "private-test-key")
            self.assertIsNone(reg.secrets.resolve(env("bob"), "chat.api_key"))
            with reg.store.connect() as db:
                self.assertNotIn(b"private-test-key", bytes(db.execute("SELECT ciphertext FROM ai_secrets").fetchone()[0]))
            key.write_bytes(Fernet.generate_key())
            with self.assertRaises(ServiceError):
                reg.secrets.resolve(env("alice"), "chat.api_key")

    def test_terminal_lists(self):
        from dataclasses import replace
        try:
            import textual
        except ImportError:
            self.skipTest("install tui extra")
        from textual.widgets import DataTable, Input
        from ceca_center.tui import Console
        reg = create_app(replace(self.settings, addons="study_review")).state.addons
        env = reg.env(reg.identity.authenticate("Bearer alice"), "default")
        for i in range(16):
            env["study.topic"].create({"title": f"topic {i}"})
        reg.ai.workflows.start(env, "study.propose", {"title": "demo"})

        async def exercise():
            ui = Console(env, "workflow.list")
            async with ui.run_test(size=(48, 18)) as pilot:
                table = ui.screen.query_one(DataTable)
                self.assertEqual(table.row_count, 1)
                await pilot.press("f4")
                self.assertEqual(table.row_count, 0)
                await pilot.press("escape")
            ui = Console(env, "study.topics")
            async with ui.run_test(size=(48, 18)) as pilot:
                table = ui.screen.query_one(DataTable)
                self.assertEqual(table.row_count, 15)
                await pilot.press("pagedown")
                self.assertEqual(table.row_count, 1)
                await pilot.press("pageup", "f2")
                ui.screen.query_one(Input).value = "Học 日本語"
                await pilot.press("enter", "escape")
                self.assertFalse(env["study.topic"].search({"title": "Học 日本語"}))
                await pilot.press("f2")
                ui.screen.query_one(Input).value = "Học 日本語"
                await pilot.press("enter", "enter", "f3")
                ui.screen.query_one(Input).value = "日本語"
                await pilot.press("enter")
                self.assertEqual(table.row_count, 1)
                self.registry[0]["role_ids"] = ["dataset_admin"]
                self.settings.registry.write_text(json.dumps(self.registry), encoding="utf8")
                await pilot.press("f5")
                self.assertEqual(table.row_count, 0)
        asyncio.run(exercise())

    def test_terminal(self):
        from dataclasses import replace
        try:
            import textual
        except ImportError:
            self.skipTest("install tui extra")
        from ceca_center.tui import Console
        from textual.widgets import Input, Static
        app = create_app(replace(self.settings, addons="study,chat"), provider=self.provider)
        reg = app.state.addons
        env = reg.env(reg.identity.authenticate("Bearer alice"), "default")
        ui = Console(env)
        self.assertIn("study.topics", ui.keys)
        self.assertNotIn("workflow.list", ui.keys)
        async def exercise():
            async with ui.run_test(size=(90, 25)) as pilot:
                await pilot.press("down", "enter")
                self.assertTrue(ui.query_one(Input).display)
                await pilot.press("h", "i", "enter")
                await ui.workers.wait_for_complete()
                self.assertIn("Kết quả", str(ui.query_one("#answer", Static).render()))
                await pilot.press("escape", "f5")
        asyncio.run(exercise())
        self.registry[0]["role_ids"] = ["dataset_admin"]
        self.settings.registry.write_text(json.dumps(self.registry))
        with self.assertRaises(ServiceError):
            ui.menus.open("study.topics")

    def test_workflow_retry(self):
        from dataclasses import replace
        from ceca_center.addons.workflow import Flow
        from pydantic import BaseModel
        app = create_app(replace(self.settings, addons="workflow"))
        reg = app.state.addons
        engine = reg.ai.workflows
        owner = reg.env(reg.identity.authenticate("Bearer alice"), "default")
        class Empty(BaseModel):
            pass
        calls = []
        def run(env, data):
            calls.append(True)
            if len(calls) < 3:
                data["partial"] = True
                raise TimeoutError
        engine.add(Flow("retry", "1", Empty, {"start": run}, attempts=2))
        key = engine.start(owner, "retry", {})
        engine.tick()
        self.assertFalse(engine.tick())
        with reg.store.connect() as db:
            db.execute("UPDATE ai_runs SET due=0 WHERE id=%s", (key,))
        engine.tick()
        self.assertEqual(engine.manage(owner, key)["error"], "timeout")
        engine.manage(owner, key, "retry")
        engine.tick()
        self.assertEqual(engine.manage(owner, key)["data"], {})
        self.assertEqual(engine.manage(owner, key)["state"], "succeeded")

    def test_tutor_memory_and_tool_confirmation(self):
        from dataclasses import replace
        app = create_app(replace(self.settings, addons="tutor"), provider=self.provider)
        with TestClient(app, base_url="https://testserver") as client:
            def post(path, body, key="alice"):
                return client.post("/api/v1/tutor/default/" + path, headers=self.h(key), json=body)

            path = "/api/v1/study/default/topics"
            topic = client.post(path, headers=self.h(), json={"title": "日本語"}).json()["id"]
            body = {"topic_id": topic, "question": "Giải thích"}
            self.assertEqual(post("ask", body, "bob").status_code, 404)
            first = post("ask", body)
            self.assertEqual(first.status_code, 200, first.text)
            self.assertIn("trợ giảng", self.provider.calls[-1][0]["content"])
            cid = first.json()["conversation_id"]
            second = post("ask", dict(body, conversation_id=cid, question="Ví dụ?"))
            self.assertEqual(second.status_code, 200, second.text)
            self.assertIn("Giải thích", self.provider.calls[-1][1]["content"])
            self.assertEqual(client.post("/api/v1/chat", headers=self.h(),
                json={"conversation_id": cid, "question": "generic"}).status_code, 409)
            args = {"topic_id": topic, "title": "Ngữ pháp"}
            preview = post("rename", {"arguments": args})
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(client.get(path, headers=self.h()).json()[0]["title"], "日本語")
            confirm = {"arguments": args, "confirmation": preview.json()["confirmation"]}
            self.assertEqual(post("rename", confirm, "bob").status_code, 409)
            self.assertEqual(post("rename", dict(confirm, arguments=dict(args, title="other"))).status_code, 409)
            self.assertEqual(post("rename", confirm).status_code, 200)
            self.assertEqual(post("rename", confirm).status_code, 409)
            self.assertEqual(client.get(path, headers=self.h()).json()[0]["title"], "Ngữ pháp")
            token = post("rename", {"arguments": args}).json()["confirmation"]
            with app.state.store.connect() as db:
                db.execute("UPDATE ai_tool_confirmations SET expires=0")
            self.assertEqual(post("rename", dict(confirm, confirmation=token)).status_code, 409)
            token = post("rename", {"arguments": args}).json()["confirmation"]
            self.registry[0]["role_ids"] = ["document_admin"]
            self.settings.registry.write_text(json.dumps(self.registry), encoding="utf-8")
            self.assertEqual(post("rename", dict(confirm, confirmation=token)).status_code, 403)

    def test_workspace_provider_http(self):
        import httpx
        from dataclasses import replace
        from cryptography.fernet import Fernet
        from unittest.mock import patch
        self.add_key("admin", "tenant-a", "ops", ["config_admin","secret_admin"])
        master = self.path / "vault.key"
        master.write_bytes(Fernet.generate_key())
        master.chmod(0o600)
        requests = []
        real = httpx.AsyncClient
        def handle(request):
            requests.append((json.loads(request.content)["model"], request.headers["authorization"]))
            return httpx.Response(200, headers={"content-type":"text/event-stream"},
                content=b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
        with patch.dict("os.environ", {"AI_CHAT_PROVIDER":"openai", "AI_OPENAI_MODEL":"default",
                "AI_OPENAI_API_KEY":"fallback","CECA_MASTER_KEY_FILE":str(master)}), patch(
                "ceca_center.addons.ai_base.provider.httpx.AsyncClient",
                side_effect=lambda **kw: real(transport=httpx.MockTransport(handle), **kw)):
            app = create_app(replace(self.settings, addons="chat,provider_openai"))
            reg = app.state.addons
            admin = reg.env(reg.identity.authenticate("Bearer admin"), "default")
            reg.config.set_param(admin, "provider_openai.model", "private")
            reg.secrets.manage(admin, "provider_openai.api_key", "set", "workspace-key")
            with TestClient(app, base_url="https://testserver") as client:
                for user in ("alice", "bob"):
                    response = client.post("/api/v1/chat", headers=self.h(user),
                                           json={"question":"hi","stream":False})
                    self.assertEqual(response.status_code, 200)
            self.assertEqual(requests, [("private","Bearer workspace-key"),("default","Bearer fallback")])

    def test_named_providers(self):
        from dataclasses import replace
        from unittest.mock import patch
        import httpx
        real = httpx.AsyncClient
        for name, host in (("openai", "api.openai.com"), ("anthropic", "api.anthropic.com"),
                           ("gemini", "generativelanguage.googleapis.com"), ("ollama", "127.0.0.1")):
            def handle(request):
                self.assertEqual(request.url.host, host)
                self.assertEqual(request.headers["authorization"], "Bearer fake-" + name)
                self.assertEqual(json.loads(request.content)["model"], "test-" + name)
                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                    content=b'data: {"choices":[{"delta":{"content":"hello"}}],"usage":{"prompt_tokens":5,"completion_tokens":2}}\n\ndata: [DONE]\n\n')
            prefix = "AI_" + name.upper() + "_"
            with self.subTest(provider=name), patch.dict("os.environ", {
                "AI_CHAT_PROVIDER": name, prefix + "MODEL": "test-" + name,
                prefix + "API_KEY": "fake-" + name,
                prefix + "INPUT_USD_PER_M": "2", prefix + "OUTPUT_USD_PER_M": "5",
            }), patch("ceca_center.addons.ai_base.provider.httpx.AsyncClient",
                      side_effect=lambda **kw: real(transport=httpx.MockTransport(handle), **kw)):
                app = create_app(replace(self.settings, addons="chat,provider_" + name))
                with TestClient(app, base_url="https://testserver") as client:
                    reply = client.post("/api/v1/chat", headers=self.h(), json={"question":"hi","stream":False})
                    self.assertEqual(reply.status_code, 200, reply.text)
                    self.assertEqual(reply.json()["answer"], "hello")
                    reg = app.state.addons
                    env = reg.env(reg.identity.authenticate("Bearer alice"), "default")
                    rows = reg.ai.metrics.report(env)
                    item = next(r for r in rows if r["provider"] == name)
                    self.assertEqual(float(item["estimated_usd"]), 0.00002)
                    self.assertEqual(item["input_tokens"], 5)

    def test_cli_and_inherit_restart(self):
        from dataclasses import replace
        from ceca_center.modules import change

        settings = replace(self.settings, addons="")
        installed = change(settings, "install", ["study_grade"])
        self.assertIn("ai_base", installed)
        self.assertEqual(change(settings, "upgrade", []), installed)
        with self.assertRaisesRegex(ValueError, "requires"):
            change(settings, "uninstall", ["study"])

        def topics():
            app = create_app(settings, provider=self.provider)
            ctx = app.state.registry.authenticate("Bearer reader")
            return app.state.addons.env(ctx, "default")["study.topic"]

        model = topics()
        key = model.create({"title": "日本語", "grade": 7})
        self.assertEqual(model.methods.prompt_title(key), "日本語 (lớp 7)")
        change(settings, "install", ["study"])
        change(settings, "uninstall", ["study_grade"])
        self.assertNotIn("grade", topics().read(key))
        self.assertEqual(topics().methods.prompt_title(key), "日本語")
        change(settings, "install", ["study_grade"])
        self.assertEqual(topics().read(key)["grade"], 7)
        self.assertEqual(change(settings, "use-env", []), [])
        minimal = create_app(settings)
        self.assertFalse(hasattr(minimal.state.addons, "ai"))
        self.assertFalse(hasattr(minimal.state, "chat_graph"))

    def test_field_metadata_and_rules(self):
        from dataclasses import replace
        from unittest.mock import patch
        from ceca_center.orm import Rule, Domain
        reg = create_app(replace(self.settings, addons="study")).state.addons
        def topics(user):
            return reg.env(reg.identity.authenticate("Bearer " + user), "default")["study.topic"]
        reader, admin = topics("reader"), topics("alice")
        with patch.object(reader.model, "_rules", (Rule(Domain("missing", "=", "A")),)):
            with self.assertRaisesRegex(ValueError, "Invalid rule domain"):
                reader.model.setup(reg.store)
        self.assertNotIn("teacher_note", reader.fields_get())
        self.assertIn("teacher_note", admin.fields_get())
        self.assertEqual(reader.fields_get(["exercises"], ["relation"]),
                         {"exercises": {"relation": "study.exercise"}})
        ids = [reader.create({"title": t}) for t in ("A", "B", "C")]
        rules = (Rule(Domain("title", "!=", "C")),
                 Rule(Domain("title", "=", "A"), roles=("service_user",)),
                 Rule(Domain("title", "in", ["B","C"]), roles=("document_admin",)))
        with patch.object(reader.model, "_rules", rules):
            reader.model.setup(reg.store)
            self.assertEqual([r["title"] for r in reader.search()], ["A"])
            self.assertEqual({r["title"] for r in admin.search()}, {"A", "B"})
            with self.assertRaisesRegex(ServiceError, "record_rule"):
                reader.create({"title":"B"})
            with self.assertRaisesRegex(ServiceError, "record_rule"):
                reader.write(ids[0], {"title":"B"})
            self.assertEqual(reader.read(ids[0])["title"], "A")
            for method in (reader.read, reader.unlink, reader._check_visible):
                with self.assertRaisesRegex(ServiceError, "not_found"):
                    method(ids[1])
            with self.assertRaisesRegex(ServiceError, "not_found"):
                reader.set_links(ids[1], "tags", [])

    def test_advanced_orm(self):
        from dataclasses import replace
        from ceca_center.core.orm import Domain
        app = create_app(replace(self.settings, addons="study"), provider=self.provider)
        def env(user):
            return app.state.addons.env(app.state.registry.authenticate("Bearer " + user), "default")
        reader, bob = env("reader"), env("bob")
        topics, exercises = reader["study.topic"], reader["study.exercise"]
        topic = topics.create({"title": "Tiếng Việt"})
        foreign = bob["study.topic"].create({"title": "private"})
        hidden = env("alice")["study.topic"].create({"title": "private"})
        domain = Domain("title", "=", "private") | ~Domain("id", "in", [hidden, foreign])
        self.assertEqual(topics.search(domain & Domain("title", "!=", "")), [{"id": topic, "title": "Tiếng Việt"}])
        values = {"question": "日本語", "minutes": 3}
        with self.assertRaisesRegex(ServiceError, "not_found"):
            exercises.create(dict(values, topic_id=foreign))
        key = exercises.create(dict(values, topic_id=topic))
        with self.assertRaisesRegex(ServiceError, "blank_question"):
            exercises.create(dict(values, topic_id=topic, question="  "))
        with reader.store.atomic():
            with self.assertRaisesRegex(ServiceError, "negative_minutes"):
                exercises.write(key, {"minutes": -1, "question": "changed"})
            self.assertEqual(exercises.read(key)["question"], "日本語")
            self.assertEqual(exercises.read(key)["minutes"], 3)
        self.assertEqual(exercises.related(key, "topic_id").mapped("title"), ["Tiếng Việt"])
        records = topics.related(topic, "exercises")
        with self.assertRaisesRegex(ServiceError, "record_in_use"):
            topics.unlink(topic)
        self.assertEqual(records.mapped("seconds"), [180])
        with reader.store.atomic():
            with self.assertRaises(RuntimeError):
                with reader.store.atomic():
                    exercises.write(key, {"minutes": 9})
                    self.assertEqual(records.mapped("seconds"), [540])
                    raise RuntimeError()
            self.assertFalse(reader._cache)
            self.assertEqual(records.mapped("seconds"), [180])
        self.assertFalse(reader._cache)
        self.assertEqual(records.mapped("seconds"), [180])
        self.assertTrue(reader._cache)
        records.write({"minutes": 5})
        self.assertFalse(reader._cache)
        self.assertEqual(records.filtered(lambda r: r["minutes"] > 4).mapped("seconds"), [300])
        self.assertEqual(exercises.search([("minutes", ">=", 5), ("question", "ilike", "%本%")])[0]["id"], key)
        with self.assertRaisesRegex(ServiceError, "invalid_domain"):
            exercises.search([("minutes", "unknown", 5)])
        tags = reader["study.tag"]
        tag = tags.create({"label": "A"})
        topics.set_links(topic, "tags", [tag])
        with self.assertRaisesRegex(ServiceError, "not_found"):
            topics.set_links(topic, "tags", [bob["study.tag"].create({"label": "hidden"})])
        self.assertEqual(topics.related(topic, "tags").mapped("label"), ["A"])
        with self.assertRaisesRegex(ServiceError, "not_found"):
            tags.browse([tag, "missing"]).write({"label": "rollback"})
        self.assertEqual(tags.read(tag)["label"], "A")

    def test_workspace_config(self):
        from dataclasses import replace
        from unittest.mock import patch
        from ceca_center.addons.ai_base import provider_settings
        app = create_app(replace(self.settings, addons="study"), provider=self.provider)
        registry = app.state.addons
        def env(user):
            return registry.env(app.state.registry.authenticate("Bearer " + user), "default")
        key = "study.include_rag"
        with self.assertRaisesRegex(ServiceError, "forbidden"):
            registry.config.set_param(env("reader"), key, True)
        registry.config.set_param(env("alice"), key, True)
        self.assertTrue(registry.config.get_param(env("reader"), key))
        self.assertFalse(registry.config.get_param(env("bob"), key))
        with patch.dict("os.environ", {"AI_PARAM_STUDY__INCLUDE_RAG": "false",
                                        "AI_CHAT_PROVIDER_URL": "https://example.org/v1"}):
            self.assertFalse(registry.config.get_param(env("alice"), key))
            with self.assertRaisesRegex(ServiceError, "parameter_locked"):
                registry.config.set_param(env("alice"), key, True)
            settings = provider_settings(replace(self.settings, provider_api_key="fake"), "chat")
            self.assertFalse(settings.provider_api_key)
        registry.config.set_param(env("alice"), key, None)
        self.assertFalse(registry.config.get_param(env("alice"), key))

    def test_dataset_orm_export(self):
        import io
        import time
        from openpyxl import load_workbook
        self.seed_document()
        with self.app.state.store.connect() as db:
            db.execute("""INSERT INTO training_samples
                (sample_id,request_pk,tenant_id,company_id,subject_id,source_revision,content,created_at,expires_at)
                SELECT 'test',request_pk,tenant_id,'default',subject_id,'1',%s,%s,%s FROM requests LIMIT 1""",
                (json.dumps({"question": "Ôn tập 日本語"}), time.time(), time.time()+600))
        response = self.client.get("/api/v1/datasets/export.xlsx?company_id=default&purpose=router",
                                   headers=self.h())
        self.assertEqual(response.status_code, 200)
        book = load_workbook(io.BytesIO(response.content))
        self.assertIn("Ôn tập 日本語", [cell.value for cell in book["Router"][2]])

    def test_study_workflow_and_isolation(self):
        from dataclasses import replace

        app = create_app(replace(self.settings, addons="study,education_hints"), provider=self.provider)
        path = "/api/v1/study/default/topics"
        with TestClient(app, base_url="https://testserver") as client:
            self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(client.get(path.replace("default", "other"), headers=self.h()).status_code, 403)
            created = client.post(path, json={"title": "日本語"}, headers=self.h("reader"))
            self.assertEqual(created.status_code, 201, created.text)
            action = path + "/" + created.json()["id"] + "/practice"
            self.assertEqual(client.get(path, headers=self.h("bob")).json(), [])
            self.assertEqual(client.post(action, headers=self.h("bob")).status_code, 404)
            self.assertFalse(self.provider.calls)
            result = client.post(action, headers=self.h("reader"))
            self.assertEqual(result.status_code, 200, result.text)
            self.assertIn("đã kiểm tra", result.json()["answer"])
            self.assertIn("日本語. Thêm một gợi ý", self.provider.calls[-1][-1]["content"])

    def test_record_rules_fields_and_revocation(self):
        from dataclasses import replace
        app = create_app(replace(self.settings, addons="study"), provider=self.provider)
        registry = app.state.addons

        def topics(user):
            ctx = app.state.registry.authenticate("Bearer " + user)
            return registry.env(ctx, "default")["study.topic"]

        admin, reader, other = map(topics, ("alice", "reader", "bob"))
        private = admin.create({"title": "A", "teacher_note": "private"})
        self.assertEqual(reader.search(), [])
        for operation in [lambda: reader.read(private), lambda: reader.unlink(private),
                          lambda: reader.write(private, {"title": "B"}), lambda: other.read(private)]:
            with self.assertRaisesRegex(ServiceError, "not_found"):
                operation()
        for key in ("teacher_note", "owner_id", "workspace_id", "tenant_id", "id"):
            with self.assertRaisesRegex(ServiceError, "field_forbidden"):
                reader.create({"title": "B", key: "fake"})
        with self.assertRaisesRegex(ServiceError, "field_forbidden"):
            reader.search({"teacher_note": "private"})
        own = reader.create({"title": "B"})
        self.assertEqual(admin.read(own)["title"], "B")
        with self.assertRaisesRegex(ServiceError, "not_found"):
            admin.write(own, {"title": "changed"})
        reader.write(own, {"title": "C"})
        self.assertEqual(reader.search({"title": "C"}), [{"id": own, "title": "C"}])
        reader.unlink(own)
        self.registry[-1]["enabled"] = False
        self.settings.registry.write_text(json.dumps(self.registry), encoding="utf-8")
        with self.assertRaises(ServiceError):
            reader.search()

    def test_domain_extension(self):
        from dataclasses import replace

        app = create_app(replace(self.settings, addons="education_hints"))
        with TestClient(app, base_url="https://testserver") as client:
            result = client.get("/api/v1/education/revision?workspace_id=default&topic=日本語",
                                headers=self.h())
            self.assertEqual(result.json()["question"],
                             "Tạo ba câu hỏi ôn tập về 日本語. Thêm một gợi ý cho mỗi câu hỏi.")
            self.assertEqual(app.state.addons.services["prompts.render"]("other"), "other")
            self.assertNotIn("education.revision", self.app.state.addons.services)

    def test_addon_isolation(self):
        from dataclasses import replace

        url = "/api/v1/education/revision?workspace_id=default&topic=日本語"
        self.assertEqual(self.client.get(url, headers=self.h()).status_code, 404)
        app = create_app(replace(self.settings, addons="education"), provider=self.provider)
        with TestClient(app, base_url="https://testserver") as client:
            self.assertEqual(list(app.state.addons.plan), ["prompts", "education"])
            self.assertEqual(client.get(url).status_code, 401)
            self.assertEqual(client.get(url.replace("default", "other"), headers=self.h()).status_code, 403)
            self.assertEqual(client.get(url, headers=self.h()).json(),
                             {"question": "Tạo ba câu hỏi ôn tập về 日本語."})
            self.assertEqual(client.get("/api/v1/datasets/export.xlsx", headers=self.h()).status_code, 404)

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
        registry = self.app.state.addons
        def report(name):
            env = registry.env(registry.identity.authenticate("Bearer " + name), "default")
            return registry.ai.metrics.report(env)
        self.assertEqual(report("alice")[0]["errors"], 1)
        self.assertEqual(report("alice")[0]["unknown_usage"], 1)
        self.assertEqual(report("reader"), [])
        self.assertEqual(report("bob"), [])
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
        from ceca_center.runtime.identity import Identity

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
                db.execute("DELETE FROM access_grants WHERE document_id=%s", (doc,))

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
