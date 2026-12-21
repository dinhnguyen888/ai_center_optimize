import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path

from ceca_center.core.registry import Registry, resolve


class ModuleTests(unittest.IsolatedAsyncioTestCase):
    def test_scaffold(self):
        from ceca_center.modules import scaffold
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = scaffold("demo_school", root)
            self.assertEqual(list(resolve("demo_school", {"test": root})), ["demo_school"])
            compile((path / "__init__.py").read_text(encoding="utf-8"), str(path), "exec")
            with self.assertRaises(FileExistsError):
                scaffold("demo_school", root)
            with self.assertRaises(ValueError):
                scaffold("../demo", root)

    def test_extension_order_and_dependency(self):
        from types import SimpleNamespace

        registry = Registry({})

        def register(name, depends, fn):
            module = SimpleNamespace(register=lambda app, reg: fn(reg))
            registry.register_module(name, module, {"depends": depends}, None)

        register("base", [], lambda reg: reg.provide("base.fn", lambda: "base"))
        wrap = lambda reg: reg.extend("base.fn", lambda previous: "A" + previous())
        with self.assertRaisesRegex(ValueError, "must depend on base"):
            register("missing", [], wrap)
        register("a", ["base"], wrap)
        register("b", ["base", "a"], lambda reg: reg.extend(
            "base.fn", lambda previous: "B" + previous()
        ))
        self.assertEqual(registry.services["base.fn"](), "BAbase")
        self.assertEqual(registry.extensions["base.fn"], ["a", "b"])

    def test_duplicate_registration(self):
        registry = Registry({})
        registry.job("ingest", object())
        registry.provide("test.render", object())
        with self.assertRaisesRegex(ValueError, "Duplicate job"):
            registry.job("ingest", object())
        with self.assertRaisesRegex(ValueError, "Duplicate service"):
            registry.provide("test.render", object())

    def test_graph(self):
        self.assertEqual(list(resolve("education,prompts")), ["prompts", "education"])
        self.assertEqual(resolve(""), {})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, dep in (("a", "b"), ("b", "a"), ("c", "unknown")):
                (root / name).mkdir()
                (root / name / "__manifest__.py").write_text(
                    repr({"depends": [dep]}), encoding="utf-8"
                )
            with self.assertRaisesRegex(ValueError, "a -> b -> a"):
                resolve("a", {"test": root})
            with self.assertRaisesRegex(ValueError, "c -> unknown"):
                resolve("c", {"test": root})

    async def test_failed_startup_unwinds(self):
        events = []

        @asynccontextmanager
        async def resource(app):
            events.append("start")
            try:
                yield
            finally:
                events.append("stop")

        @asynccontextmanager
        async def broken(app):
            raise RuntimeError("broken")
            yield

        registry = Registry({})
        registry.lifespans.extend([resource, broken])
        with self.assertRaisesRegex(RuntimeError, "broken"):
            async with registry.running(None):
                self.fail()
        self.assertEqual(events, ["start", "stop"])
