"""Check actual imports in a clean interpreter, independent of test order."""

from pathlib import Path
import subprocess
import sys
import unittest
import tempfile

from ceca_center.core.redaction import redact


class AddonBoundaries(unittest.TestCase):
    def test_architecture_detects_relative_and_absolute_dependencies(self):
        from ceca_center.core.architecture import violations

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("first", "second"):
                addon = root / "ceca_center/addons" / name
                addon.mkdir(parents=True)
                (addon / "__manifest__.py").write_text(
                    "{'depends': []}", encoding="utf-8")
            source = root / "ceca_center/addons/first/__init__.py"
            source.write_text("from ..second import model\n", encoding="utf-8")
            core = root / "ceca_center/core"
            core.mkdir()
            (core / "bad.py").write_text(
                "import ceca_center.addons.second\n", encoding="utf-8")
            self.assertEqual(len(violations(root)), 2)
            (source.parent / "__manifest__.py").write_text(
                "{'depends': ['second']}", encoding="utf-8")
            self.assertEqual(len(violations(root)), 1)

    def test_declared_architecture_dependencies(self):
        from ceca_center.core.architecture import violations

        self.assertEqual(violations(Path(__file__).resolve().parents[1]), [])

    def test_optional_features_are_loaded_only_when_selected(self):
        subprocess.run(
            [sys.executable, "-B", "-c", """
import sys
from importlib import import_module
from ceca_center.core import app
from ceca_center.core.registry import resolve

def loaded():
    return {key.split(".")[2] for key in sys.modules
            if key.startswith("ceca_center.addons.")}

assert not loaded(), loaded()
for selection in ("feedback", "datasets"):
    for module in resolve(selection).values():
        import_module(module)
    if selection == "feedback":
        assert loaded() <= set(resolve(selection)), loaded()
        assert "datasets" not in loaded() and "openpyxl" not in sys.modules
    else:
        assert "datasets" in loaded() and "knowledge" in loaded()
"""],
            cwd=Path(__file__).resolve().parents[1],
            check=True,
        )

    def test_shared_redaction_filters_nested_secrets(self):
        data = {"api_key": "secret", "items": [{"password": "secret",
                "text": "Bearer token user@example.com"}]}
        self.assertEqual(redact(data), {"items": [{"text": "[REDACTED] [EMAIL]"}]})
