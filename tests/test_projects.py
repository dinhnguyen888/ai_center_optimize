"""Offline discovery and independent customer lifecycles on the same CECA build."""

import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.conninfo import make_conninfo

from ceca_center import __version__
from ceca_center.cli import main
from ceca_center.core.registry import resolve
from ceca_center.preflight import inspect_config
from ceca_center.project import initialize
from ceca_center.settings import Settings


class Projects(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.database = os.environ.get("AI_TEST_DATABASE_URL")
        self.enterContext(patch.dict(os.environ, {
            "CECA_CONFIG": str(self.root / "ceca-abc/ceca.conf"),
            "AI_DATABASE_URL": "dbname=offline",
        }, clear=True))

    def cli(self, *args):
        stream = io.StringIO()
        with redirect_stdout(stream):
            main([*args, "--json"])
        return json.loads(stream.getvalue())

    def test_template_and_scaffold(self):
        info = self.cli("project", "init", "abc", "--dest", str(self.root))
        project = Path(info["project"])
        self.assertEqual(info["core_version"], __version__)
        self.assertIn("Cài wheel", (project / "README.md").read_text(encoding="utf-8"))
        self.assertIn("abc_base", self.cli("addons", "plan"))
        folder, = self.cli("scaffold", "abc_inventory")
        self.assertEqual(Path(folder), project / "custom_addons/abc_inventory")
        self.assertIn("abc_inventory", [row[0] for row in self.cli("addons", "list")])
        with self.assertRaises(FileExistsError):
            initialize("abc", self.root)
        with self.assertRaises(ValueError):
            initialize("../abc", self.root)
        self.assertTrue((project / "ceca.conf").exists())

    def test_multiple_paths_settings_and_no_execution(self):
        project = initialize("abc", self.root)
        external = project / "shared" / "other"
        external.mkdir(parents=True)
        (external / "__init__.py").write_text("raise AssertionError('imported')", encoding="utf-8")
        (external / "__manifest__.py").write_text(
            repr(dict(version="1.0", depends=["abc_base"])), encoding="utf-8")
        with patch.dict(os.environ, AI_ADDONS_PATH="shared, custom_addons",
                        AI_ADDONS="other", AI_ABC_LABEL="Kho 日本語"):
            report = self.cli("config", "check")
            self.assertEqual(report["configured_plan"], ["abc_base", "other"])
            self.assertEqual(report["external_roots"], 2)
            self.assertEqual(Settings.from_env().abc_label, "Kho 日本語")
            self.assertNotIn(resolve("other")["other"], sys.modules)
            self.assertNotIn("Kho", json.dumps(report))

    def test_reject_missing_duplicate_and_shadowing(self):
        project = initialize("abc", self.root)
        for paths in ("absent", "custom_addons,", "custom_addons,./custom_addons"):
            with patch.dict(os.environ, AI_ADDONS_PATH=paths):
                self.assertIn("AI_ADDONS_PATH", inspect_config()["errors"][0])
        (project / "custom_addons/abc_base").rename(project / "custom_addons/chat")
        self.assertIn("duplicate", inspect_config()["errors"][0])

    def test_core_and_dependency_bounds_before_import(self):
        project = initialize("abc", self.root)
        addon = project / "custom_addons/abc_base"
        (addon / "__init__.py").write_text("raise AssertionError()", encoding="utf-8")
        with patch.dict(os.environ, CECA_CORE_VERSION="999.0"):
            self.assertIn("CECA_CORE_VERSION", inspect_config()["errors"][0])
        for extra in (
            dict(core_min="999.0"), dict(core_max_exclusive=__version__),
            dict(depends_min={"ai_base": "1.10"}),
            dict(depends_max_exclusive={"ai_base": "1.3"}),
            dict(depends_max_exclusive={"undeclared": "2.0"}),
        ):
            (addon / "__manifest__.py").write_text(
                repr(dict(version="1.0", depends=["ai_base"], **extra)), encoding="utf-8")
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                resolve("abc_base")

    def schema(self):
        schema = "customer_" + uuid4().hex
        with psycopg.connect(self.database) as db:
            db.execute(f"CREATE SCHEMA {schema}")

        def cleanup():
            with psycopg.connect(self.database) as db:
                db.execute(f"DROP SCHEMA {schema} CASCADE")

        self.addCleanup(cleanup)
        return make_conninfo(self.database, options=f"-c search_path={schema}")

    @unittest.skipUnless(os.getenv("AI_TEST_DATABASE_URL"), "requires dedicated PostgreSQL")
    def test_same_named_addon_two_projects_and_migration(self):
        from ceca_center.main import create_app

        apps = []
        before = sys.path.copy()
        for customer in ("abc", "xyz"):
            project = initialize(customer, self.root)
            root = project / "custom_addons"
            addon = root / "inventory"
            addon.mkdir()
            manifest = addon / "__manifest__.py"
            base = customer + "_base"
            manifest.write_text(repr(dict(version="1.0", depends=[base])), encoding="utf-8")
            (addon / "stock.py").write_text(f'CODE = "{customer}"', encoding="utf-8")
            (addon / "__init__.py").write_text(
                'from .stock import CODE\ndef register(app, registry):\n'
                f'    label = registry.service("{base}.label")\n'
                '    registry.provide("inventory.info", lambda: (CODE, label()))\n',
                encoding="utf-8")
            with patch.dict(os.environ, CECA_CONFIG=str(project / "ceca.conf"),
                            AI_DATABASE_URL=self.schema(), AI_DATA_DIR=str(self.root / customer),
                            AI_ADDONS="inventory"):
                settings = Settings.from_env()
                apps.append(create_app(settings))
                scripts = addon / "migrations/1.1"
                scripts.mkdir(parents=True)
                (scripts / "post-check.py").write_text(
                    'def migrate(db, old):\n    assert old == "1.0"\n', encoding="utf-8")
                manifest.write_text(repr(dict(version="1.1", depends=[base])), encoding="utf-8")
                self.assertEqual(self.cli("addons", "upgrade"), [base, "inventory"])
                self.assertEqual(len(self.cli("addons", "history")), 1)
                manifest.write_text(repr(dict(version="1.0", depends=[base])), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "downgrade"):
                    create_app(settings)
        self.assertEqual(sys.path, before)
        self.assertEqual([a.state.addons.services["inventory.info"]() for a in apps],
                         [("abc", "abc"), ("xyz", "xyz")])
