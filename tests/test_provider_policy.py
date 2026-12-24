import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from ceca_center.addons.ai_base.capabilities import Catalog
from ceca_center.addons.ai_base.provider import Provider
from ceca_center.addons.ai_base.routing import Router
from ceca_center.models.schemas import ServiceError
from ceca_center.preflight import inspect_config
from ceca_center.settings import Settings


class Governance(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        file = root / "ceca.conf"
        file.write_text(
            "AI_ADDONS=chat,provider_ollama\nAI_CHAT_PROVIDER=ollama\n"
            "AI_DATABASE_URL=dbname=offline\nAI_ALLOWED_PROVIDERS=ollama\n"
            "AI_ALLOWED_CHAT_MODELS=approved\nAI_OLLAMA_MODEL=approved\n"
            "AI_OLLAMA_URL=http://localhost:11434/v1\n"
            "AI_ALLOWED_CHAT_URLS=http://localhost:11434/v1\nAI_RETRIEVAL_MODE=lexical\n",
            encoding="utf-8",
        )
        self.enterContext(patch.dict(os.environ, {"CECA_CONFIG": str(file)}, clear=True))

    def test_preflight_default_agent_fallback_and_model(self):
        self.assertEqual(inspect_config()["errors"], [])
        for options, reason in [
            (dict(AI_CHAT_PROVIDER="chat.default"), "provider_forbidden"),
            (dict(AI_AGENT_POLICIES='{"agent":{"providers":["ollama","openai"]}}'),
             "provider_forbidden"),
            (dict(AI_OLLAMA_MODEL="other"), "provider_model_forbidden"),
            (dict(AI_PARAM_PROVIDER_OLLAMA__MODEL="other"), "provider_model_forbidden"),
            (dict(AI_OLLAMA_URL="http://localhost:11434/v10"), "provider_url_forbidden"),
            (dict(AI_RETRIEVAL_MODE="qdrant"), "embedding_url_forbidden"),
            (dict(AI_ALLOWED_PROVIDERS=""), "Invalid provider"),
        ]:
            with self.subTest(options=options), patch.dict(os.environ, options):
                self.assertIn(reason, " ".join(inspect_config()["errors"]))
        with patch.dict(os.environ, AI_RETRIEVAL_MODE="qdrant",
                        AI_ALLOWED_EMBEDDING_URLS="http://127.0.0.1:11434/v1"):
            self.assertEqual(inspect_config()["errors"], [])

    def test_direct_call_alias_and_routing(self):
        catalog = Catalog()
        catalog.chat_provider = "ollama"
        catalog.provider_models["ollama"] = lambda env: "blocked"
        with self.assertRaisesRegex(ServiceError, "provider_model_forbidden"):
            asyncio.run(catalog.call(None, "provider", "chat.default", {}))
        with self.assertRaisesRegex(ServiceError, "provider_forbidden"):
            asyncio.run(catalog.call(None, "provider", "openai", {}))
        router = Mock()
        router.registry.ai = catalog
        router.policies = {"draft": {"providers": ["ollama", "openai"]}}
        with self.assertRaisesRegex(ServiceError, "provider_forbidden"):
            Router.routes(router, "draft", "ollama")

    def test_no_network_when_blocked(self):
        settings = Settings(provider_url="https://example.invalid/v1", provider_model="approved")
        provider = Provider(settings, name="ollama")
        with patch("httpx.AsyncClient") as chat, patch("httpx.Client") as embed:
            with self.assertRaisesRegex(ServiceError, "provider_url_forbidden"):
                asyncio.run(anext(provider.tokens([])))
            with self.assertRaisesRegex(ServiceError, "embedding_url_forbidden"):
                provider.embed(["private"], 1)
            chat.assert_not_called()
            embed.assert_not_called()
