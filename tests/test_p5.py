import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ceca_center.addons.knowledge.rag.retrieval import fuse
from ceca_center.settings import Settings


class P5Tests(unittest.TestCase):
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
