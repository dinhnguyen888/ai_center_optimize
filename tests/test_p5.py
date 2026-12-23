import os
import io
import json
from contextlib import redirect_stdout
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ceca_center.addons.knowledge.rag.retrieval import fuse
from ceca_center.settings import Settings


class P5Tests(unittest.TestCase):
    def check_config(self, root, content, **env):
        from ceca_center.cli import main

        path = Path(root) / "ceca.conf"
        path.write_text(content, encoding="utf-8")
        output = io.StringIO()
        with patch.dict(os.environ, {"CECA_CONFIG": str(path), **env}, clear=True), \
                redirect_stdout(output):
            try:
                main(["config", "check", "--json"])
            except SystemExit as exc:
                self.assertEqual(exc.code, 1)
                self.assertFalse(json.loads(output.getvalue())["ok"])
            else:
                self.assertTrue(json.loads(output.getvalue())["ok"])
        self.assertNotIn("private-value", output.getvalue())
        return json.loads(output.getvalue())

    def test_offline_check_without_login_or_database(self):
        with tempfile.TemporaryDirectory() as root:
            result = self.check_config(
                root, "AI_ADDONS=knowledge\nAI_DATABASE_URL=dbname=offline\n"
                "AI_EMBEDDING_DIMENSIONS=12\nAI_PROVIDER_API_KEY=private-value\n",
                AI_EMBEDDING_DIMENSIONS="42", CECA_CONTAINER="1",
            )
            self.assertTrue(result["ok"])
            self.assertIn("vector_qdrant", result["configured_plan"])
            self.assertEqual(result["embedding_dimensions"], 42)
            self.assertEqual(result["overrides"], ["AI_EMBEDDING_DIMENSIONS"])
            self.assertTrue(any("AI_EMBEDDING_PROVIDER_URL" in w for w in result["warnings"]))

    def test_offline_check_errors_are_redacted(self):
        for content in ("AI_EMBEDDING_DIMENSIONS=private-value",
                        "AI_PROVIDER_API_KEY=private-value\nAI_PROVIDER_API_KEY=x",
                        "AI_ADDONS=knowledge\nAI_DATABASE_URL="):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as root:
                self.assertFalse(self.check_config(root, content)["ok"])

    def test_rank_fusion(self):
        def ranked(keys):
            return [dict(chunk_id=key) for key in keys]
        result = fuse(ranked("abcdef"),ranked("xyzfea"))
        self.assertEqual(len(result), 6)
        self.assertIn("x", result)
        self.assertEqual(set(result[:3]),set("aef"))
        self.assertEqual(fuse(ranked("aabb"), ranked("cc")),["a","c","b"])

    def test_conf_and_environment(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "ceca.conf"
            path.write_text("AI_PROVIDER_MODEL=Tài liệu 日本語\nAI_EMBEDDING_MODEL=local\n"
                            "AI_EMBEDDING_DIMENSIONS=42\nAI_PROVIDER_API_KEY=x%secret=1\n"
                            "AI_QDRANT_URL=http://localhost:6333\nAI_VECTOR_FALLBACK=false\n",
                            encoding="utf-8")
            with patch.dict(os.environ, {"CECA_CONFIG":str(path),"AI_EMBEDDING_DIMENSIONS":"4"},clear=True):
                settings = Settings.from_env()
                self.assertEqual(settings.retrieval_mode,"qdrant")
                self.assertEqual(settings.provider_model,"Tài liệu 日本語")
                self.assertEqual(settings.embedding_dimensions,4)
                self.assertEqual(settings.provider_api_key,"x%secret=1")
                self.assertNotIn("x%secret",repr(settings))
                self.assertNotIn("AI_PROVIDER_API_KEY",os.environ)
                self.assertFalse(settings.vector_fallback)

    def test_config_error_without_secret(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bad.conf"
            path.write_text("AI_PROVIDER_API_KEY=first\nAI_PROVIDER_API_KEY=second",encoding="utf-8")
            with patch.dict(os.environ, {"CECA_CONFIG":str(path)}, clear=True):
                with self.assertRaises(ValueError) as error:
                    Settings.from_env()
                self.assertNotIn("second",str(error.exception))
