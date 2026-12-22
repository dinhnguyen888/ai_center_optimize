import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ceca_center.models.store import Store
from ceca_center.core.registry import Registry, resolve
from ceca_center.settings import Settings
from pg_fixture import isolated_database


class LifecycleTests(unittest.TestCase):
    def test_dependency_minimum(self):
        for name, manifest in [
            ("base", dict(version="1.9")),
            ("demo", dict(version="1.0", depends=["base"], depends_min={"base": "1.10"})),
        ]:
            folder = self.root / name
            folder.mkdir()
            (folder / "__manifest__.py").write_text(repr(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "requires base"):
            resolve("demo", {"test": self.root})
        (self.root / "base" / "__manifest__.py").write_text(repr(dict(version="1.10")), encoding="utf-8")
        self.assertEqual(list(resolve("demo", {"test": self.root})), ["base", "demo"])

    def test_empty_install_has_no_ai_schema(self):
        from dataclasses import replace
        from ceca_center.main import create_app

        app = create_app(replace(self.store.settings, addons="", worker_enabled=False))
        self.assertEqual(app.state.addons.plan, {})
        with self.store.connect() as db:
            for table in ("training_samples", "chat_turns", "knowledge_documents"):
                self.assertIsNone(db.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = Store(Settings(data_dir=self.root, database_url=isolated_database(self)))
        self.app = SimpleNamespace(state=SimpleNamespace(store=self.store))

    def test_savepoint_and_pool(self):
        with self.store.pooled():
            with self.store.atomic() as db:
                pid = db.info.backend_pid
                db.execute("CREATE TABLE probe(n int)")
                with self.assertRaises(RuntimeError):
                    with self.store.atomic() as nested:
                        self.assertIs(nested, db)
                        nested.execute("INSERT INTO probe VALUES(1)")
                        raise RuntimeError()
                db.execute("INSERT INTO probe VALUES(2)")
            with self.store.connect() as db:
                self.assertEqual(db.info.backend_pid, pid)
                self.assertEqual(db.execute("SELECT sum(n) FROM probe").fetchone()[0], 2)

    def test_upgrade_disable_reenable_and_rollback(self):
        root = self.root / "demo"
        root.mkdir()
        module = SimpleNamespace(
            __file__=str(root / "__init__.py"),
            before=lambda db: db.execute("CREATE TABLE history(id serial, stage text)"),
            after=lambda db: db.execute("INSERT INTO history(stage) VALUES('installed')"),
            register=lambda app, registry: None,
        )

        def boot(target):
            manifest = dict(version=target, pre_init_hook="before", post_init_hook="after")
            (root / "__manifest__.py").write_text(repr(manifest), encoding="utf-8")
            with patch("ceca_center.core.lifecycle.import_module", return_value=module):
                Registry(resolve("demo", {"test": self.root})).load(self.app)

        def script(version, stage, body):
            path = root / "migrations" / version
            path.mkdir(parents=True, exist_ok=True)
            (path / f"{stage}-test.py").write_text(
                "def migrate(db, old):\n    " + body, encoding="utf-8"
            )

        boot("1.0")
        Registry({}).load(self.app)
        with self.store.connect() as db:
            self.assertFalse(db.execute("SELECT enabled FROM ai_modules").fetchone()[0])
        boot("1.0")
        for v, stage in [("1.10", "post"), ("1.2", "pre"), ("1.2", "end"), ("1.2", "post")]:
            script(v, stage, f'db.execute("INSERT INTO history(stage) VALUES(%s)", ("{stage}{v}",))')
        boot("1.10")
        boot("1.10")
        script("1.11", "pre", 'raise AssertionError("pre ran before preflight")')
        script("1.11", "post", 'invalid syntax here')
        with self.assertRaises(SyntaxError):
            boot("1.11")
        script("1.11", "pre", "pass")
        script("1.11", "post", "pass")
        script("2.0", "pre", 'db.execute("CREATE TABLE rolled_back(id int)")')
        script("2.0", "end", 'raise RuntimeError("broken migration")')
        with self.assertRaisesRegex(RuntimeError, "broken migration"):
            boot("2.0")
        with self.assertRaisesRegex(ValueError, "downgrade"):
            boot("1.0")
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT version FROM ai_modules").fetchone()[0], "1.10")
            self.assertIsNone(db.execute("SELECT to_regclass('rolled_back')").fetchone()[0])
            self.assertEqual([r[0] for r in db.execute("SELECT version FROM ai_migration_history ORDER BY id")],
                             ["1.2", "1.2", "1.10", "1.2"])
            self.assertEqual([r[0] for r in db.execute("SELECT stage FROM history ORDER BY id")],
                             ["installed", "pre1.2", "post1.2", "post1.10", "end1.2"])

