import os
from dataclasses import fields, replace
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ceca_center.core.settings import compose
from ceca_center.settings import CoreSettings, Settings


class AddonSettingsTests(unittest.TestCase):
    def test_legacy_env_types_secrets_and_replace(self):
        with patch.dict(os.environ, {
            "AI_PROVIDER_API_KEY": "private-value", "AI_QDRANT_API_KEY": "private-vector",
            "AI_PROVIDER_OUTPUT_TOKENS": "2048", "AI_COLLECT_SAMPLES": "true",
            "AI_PROMPTS_DIR": "/tmp/Tiếng Việt/日本語",
        }, clear=True):
            settings = Settings.from_env()
        self.assertEqual(settings.provider_output_tokens, 2048)
        self.assertTrue(settings.collect_samples)
        self.assertEqual(settings.prompts_dir, Path("/tmp/Tiếng Việt/日本語"))
        self.assertNotIn("private-", repr(settings))
        self.assertEqual(replace(settings, provider_model="日本語").provider_model, "日本語")
        owners = {item.name: item.metadata.get("addon") for item in fields(settings)}
        self.assertEqual(owners["provider_url"], "ai_base")
        self.assertEqual(owners["collect_samples"], "feedback")
        self.assertNotIn("provider_url", CoreSettings.__dataclass_fields__)

    def test_addon_validation_retains_boundaries(self):
        for values in ({"chat_concurrency": 17}, {"conversation_days": 366},
                       {"chat_context_bytes": 4095}, {"sample_days": 0},
                       {"max_upload_bytes": 10000001}, {"embedding_dimensions": 0},
                       {"provider_output_tokens": True}, {"qdrant_url": "http://localhost:6333"},
                       {"provider_url": "http://public.example"},
                       {"qdrant_url": "https://user:secret@example", "embedding_model": "x"}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                Settings(**values)
        with patch.dict(os.environ, {"AI_COLLECT_SAMPLES": "yes"}, clear=True):
            with self.assertRaises(ValueError):
                Settings.from_env()

    def test_custom_declaration_without_importing_code(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            addon = root / "school"
            addon.mkdir()
            (addon / "__init__.py").write_text("raise RuntimeError('must not import')", encoding="utf-8")
            (addon / "__manifest__.py").write_text(
                "{'settings': '__settings__.py'}", encoding="utf-8")
            source = addon / "__settings__.py"
            source.write_text(repr({"fields": {"school_title": {
                "type": "str", "default": "Tiếng Việt 日本語"}}}), encoding="utf-8")
            config = compose(CoreSettings, paths={"custom_addons": root})
            with patch.dict(os.environ, {"AI_SCHOOL_TITLE": "Ôn tập 日本語"}, clear=True):
                self.assertEqual(config.from_env().school_title, "Ôn tập 日本語")
            source.write_text(repr({"fields": {"database_url": {
                "type": "str", "default": ""}}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "conflict"):
                compose(CoreSettings, paths={"custom_addons": root})
            source.write_text("__import__('os').getcwd()", encoding="utf-8")
            with self.assertRaises(ValueError):
                compose(CoreSettings, paths={"custom_addons": root})

    def test_settings_import_does_not_load_addons(self):
        subprocess.run([sys.executable, "-B", "-c", """
import sys
from ceca_center.settings import Settings
assert Settings().prompts_dir.joinpath('common.txt').is_file()
assert not any(name.startswith(('ceca_center.addons.', 'custom_addons.')) for name in sys.modules)
assert 'psycopg' not in sys.modules
"""], check=True, cwd=Path(__file__).resolve().parents[1])
