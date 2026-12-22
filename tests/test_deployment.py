import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from ceca_center.deployment import FILES, Stack, digest, verify


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / FILES[0]).write_bytes(b"PGDMP")

    def bundle(self, entry):
        with tarfile.open(self.root / FILES[1], "w") as stream:
            stream.addfile(tarfile.TarInfo(entry))
        manifest = {"format": "ceca.compose.1", "sha256": {
            name: digest(self.root / name) for name in FILES}}
        (self.root / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")

    def test_backup_integrity(self):
        self.bundle("Tiếng Việt/日本語")
        verify(self.root)
        (self.root / FILES[0]).write_bytes(b"incorrect")
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            verify(self.root)

    def test_reject_traversal(self):
        self.bundle("../outside")
        with self.assertRaisesRegex(ValueError, "Unsafe volume"):
            verify(self.root)

    def test_refuse_running_api(self):
        stack = object.__new__(Stack)
        with patch.object(stack, "running", return_value={"api"}):
            with self.assertRaisesRegex(ValueError, "Stop the API"):
                stack.backup(self.root / "new")

