import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ceca_center.addons.datasets.tool_schemas import DEFINITIONS
from ceca_center.routes.dependencies import context
from ceca_center.addons.knowledge.requests import build_router
from ceca_center.addons.datasets.review import serving_digest
from ceca_center.settings import Settings


class GenericProfileTests(unittest.TestCase):
    def test_reject_retired_profile(self):
        with patch.dict(os.environ, {"AI_PROFILE": "odoo"}, clear=True):
            with self.assertRaisesRegex(ValueError, "Unknown AI profile"):
                Settings.from_env()

    def test_dataset_contract_uses_generic_files(self):
        self.assertEqual(Settings().profile, "generic")
        self.assertFalse(any(name.startswith("odoo_") for name in DEFINITIONS))
        self.assertRegex(serving_digest(Settings()), r"^[a-f0-9]{64}$")

    def test_identity_comes_from_boundary(self):
        identity = {"subject_id": "verified"}
        request = SimpleNamespace(
            state=SimpleNamespace(context=identity), headers={"x-ai-actor": "spoofed"}
        )
        self.assertIs(context(request), identity)

    def test_knowledge_routes_exclude_legacy_invocation(self):
        paths = {route.path for route in build_router(Mock()).routes}
        self.assertIn("/api/v1/uploads", paths)
        self.assertNotIn("/api/v1/ai/invoke", paths)
