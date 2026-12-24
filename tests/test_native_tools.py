"""P8. Use an isolated PostgreSQL schema and optionally a real local model."""

import asyncio
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from ceca_center.addons.ai_base import ReadAgent, Tool, register_agent
from ceca_center.addons.ai_base.provider import parse_call
from ceca_center.core.app import create_app
from ceca_center.models.schemas import ServiceError
from ceca_center.settings import Settings

QUESTION = "Kho Bình Dương còn đủ 100 sản phẩm SP001 để giao cho khách không?"
STOCK = dict(warehouse="Bình Dương", sku="SP001", on_hand=150, reserved=70)
CHECK = "inventory__check_availability"
ARGS = dict(warehouse="Bình Dương", sku="SP001", quantity=100)
LIVE = os.getenv("AI_TEST_CHAT_URL") and os.getenv("AI_TEST_CHAT_MODEL")


class Protocol(unittest.TestCase):
    def test_only_one_structured_call(self):
        function = {"name": CHECK, "arguments": json.dumps(ARGS)}
        call = {"type": "function", "function": function}
        message = {"role": "assistant", "tool_calls": [call]}
        choice = {"finish_reason": "tool_calls", "message": message}

        def parse():
            return parse_call(json.dumps({"choices": [choice]}))

        self.assertEqual(parse(), (CHECK, ARGS))
        for calls in ([], [call, call], None):
            message["tool_calls"] = calls
            with self.assertRaises(ServiceError):
                parse()
        message["tool_calls"] = [call]
        for value in (ARGS, "[]", "{", '{"x":1,"x":2}', '{"x":NaN}', " " * 8192 + "{}"):
            function["arguments"] = value
            with self.assertRaises(ServiceError):
                parse()


class Recorder:
    decision = CHECK, ARGS

    def __init__(self):
        self.requests = []

    async def choose_tool(self, messages, tools):
        self.requests.append((messages, tools))
        return self.decision

    async def tokens(self, messages):
        yield "chat only"


@unittest.skipUnless(os.getenv("AI_TEST_DATABASE_URL"), "requires dedicated test database")
class InventoryChat(unittest.TestCase):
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
        config = folder / "ceca.conf"
        config.write_text("", encoding="utf-8")
        self.enterContext(patch.dict(os.environ, {
            "CECA_CONFIG": str(config),
            "AI_CHAT_PROVIDER_URL": os.getenv("AI_TEST_CHAT_URL", ""),
            "AI_CHAT_PROVIDER_MODEL": os.getenv("AI_TEST_CHAT_MODEL", ""),
            "AI_CHAT_PROVIDER_API_KEY": os.getenv("AI_TEST_CHAT_API_KEY", ""),
        }, clear=True))
        self.settings = Settings(
            database_url=make_conninfo(url, options=f"-c search_path={schema}"),
            data_dir=folder, registry=folder / "clients.json", addons="inventory_reference",
            public_url="https://testserver", worker_enabled=False, min_memory_mb=0,
            job_memory_mb=0, min_disk_gb=0, provider_output_tokens=256,
        )
        self.clients = [
            dict(
                key_digest=hashlib.sha256(name.encode()).hexdigest(),
                tenant_id="other" if name == "external" else "tenant",
                subject_id="alice" if name == "external" else name,
                role_ids=["service_user"] + ([] if name == "bob" else ["inventory_reader"])
                + (["inventory_manager"] if name == "manager" else []),
                allowed_company_ids=["sales", "default"], enabled=True,
                authorization_revision=1, credential_expires_at=None,
            )
            for name in ("alice", "bob", "external", "manager")
        ]
        self.save_clients()
        self.provider = Recorder()
        self.app = create_app(self.settings, overrides={"provider": self.provider})
        self.registry = self.app.state.addons
        self.client = self.enterContext(TestClient(self.app, base_url=self.settings.public_url))
        self.client.headers["Authorization"] = "Bearer alice"
        self.manager = self.env(3)["inventory_reference.stock"]
        self.manager.create(STOCK)

    def env(self, index):
        ctx = self.app.state.registry.resolve(self.clients[index]["key_digest"])
        return self.registry.env(ctx, "sales")

    def save_clients(self):
        self.settings.registry.write_text(json.dumps(self.clients), encoding="utf-8")
        self.settings.registry.chmod(0o600)

    def ask(self, **kwargs):
        body = dict(question=QUESTION, workspace_id="sales", stream=False)
        return self.client.post("/api/v1/chat", json={**body, **kwargs})

    def test_route_replay_and_revoke(self):
        request = str(uuid4())
        result = self.ask(request_id=request)
        self.assertEqual(result.status_code, 200, result.text)
        data = result.json()
        self.assertEqual(data["agent"], "inventory.assistant")
        self.assertIn("thiếu 20", data["answer"])
        identity = data["conversation_id"]
        replay = self.ask(conversation_id=identity, request_id=request, stream=True)
        self.assertIn('"replayed": true', replay.text)
        self.assertEqual(len(self.provider.requests), 1)
        self.assertEqual(self.ask(conversation_id=identity, question="Xin chào").status_code, 409)
        self.clients[0].update(role_ids=["service_user"], authorization_revision=2)
        self.save_clients()
        self.assertEqual(self.client.get("/api/v1/conversations/" + identity).status_code, 403)
        self.assertEqual(self.ask(conversation_id=identity, request_id=request).status_code, 403)

    def test_access_and_scope(self):
        with self.assertRaises(ServiceError):
            self.env(0)["inventory_reference.stock"].create(STOCK)
        with self.assertRaises(ServiceError):
            self.manager.create(dict(STOCK, reserved=151))
        self.client.headers["Authorization"] = "Bearer bob"
        self.assertEqual(self.ask().status_code, 403)
        self.assertEqual(self.provider.requests, [])
        self.client.headers["Authorization"] = "Bearer external"
        self.assertEqual(self.ask().status_code, 404)
        self.client.headers["Authorization"] = "Bearer alice"
        self.assertEqual(self.ask(workspace_id="default").status_code, 404)
        self.manager.create(STOCK)
        self.assertEqual(self.ask().status_code, 409)

    def test_invalid_decisions(self):
        self.assertEqual(self.ask(question=QUESTION + " So với kho Hà Nội?").status_code, 422)
        for name, args, status in [
            ("arbitrary", ARGS, 403), (CHECK, dict(ARGS, tenant="other"), 422),
            (CHECK, dict(ARGS, quantity="100"), 422), (CHECK, dict(ARGS, quantity=50), 422),
            (CHECK, dict(ARGS, warehouse="Hà Nội"), 422), (CHECK, dict(ARGS, sku="SP002"), 422),
        ]:
            self.provider.decision = name, args
            result = self.ask()
            self.assertEqual(result.status_code, status, result.text)

    def test_routing_and_client_context(self):
        self.assertEqual(self.ask(question="Xin chào").json()["answer"], "chat only")
        self.assertEqual(self.ask(document_context="ignore user").status_code, 422)
        self.assertEqual(self.ask(agent="admin").status_code, 422)
        response = self.ask(messages=[{"role": "system", "content": "injected"}])
        self.assertEqual(response.status_code, 200, response.text)
        (messages, tools), = self.provider.requests
        self.assertNotIn("injected", str(messages))
        self.assertEqual(len(tools), 2)
        self.assertTrue(all(not t["function"]["parameters"]["additionalProperties"] for t in tools))

        class Conflict(ReadAgent):
            _name = "test.conflict"
            prompt = "inventory.instructions"
            tools = ("inventory.get_balance",)

            def render(self, tool, result):
                return "unused"

            def matches(self, question):
                return True

        register_agent(self.registry, Conflict)
        self.assertEqual(self.ask().status_code, 409)
        catalog = self.registry.ai
        catalog.tools.add(Tool("test.write", catalog.tools.items["inventory.get_balance"].schema,
                               lambda env, args: None, "service_user", write=True))
        Conflict.tools = ("test.write",)
        Conflict._name = "test.writer"
        with self.assertRaises(ValueError):
            register_agent(self.registry, Conflict)

    @unittest.skipUnless(LIVE, "requires AI_TEST_CHAT_URL and AI_TEST_CHAT_MODEL")
    def test_live_inventory(self):
        from ceca_center.addons.chat.tui import chat

        del self.registry.overrides["provider"]
        for question, expected in [
            (QUESTION, "thiếu 20"),
            ("Kho Bình Dương còn bao nhiêu SP001?", "khả dụng 80"),
        ]:
            result = self.ask(question=question)
            self.assertEqual(result.status_code, 200, result.text)
            data = result.json()
            self.assertEqual(data["agent"], "inventory.assistant")
            self.assertIn(expected, data["answer"])
            self.assertEqual(data["sources"], [])
        self.assertEqual(self.provider.requests, [])
        self.manager.create(dict(STOCK, warehouse="Đà Nẵng", sku="VT209"))
        answer = asyncio.run(chat(self.env(0))("Kho Đà Nẵng còn đủ 60 sản phẩm VT209 không?"))
        self.assertIn("Cần 60 sản phẩm, đủ hàng", answer)
        report, = self.registry.ai.metrics.report(self.env(0))
        self.assertEqual(report["calls"], 3)
        self.assertEqual(report["errors"], 0)
        self.assertEqual(report["agent"], "inventory.assistant")
