"""Native instance operations against disposable PostgreSQL databases."""
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from ceca_center.cli import main
from ceca_center.instances import compare
from ceca_center.project import initialize


class Instances(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def invoke(self, *args, success=True):
        out = io.StringIO()
        with redirect_stdout(out):
            try:
                main(["instance", *map(str, args), "--json"])
            except SystemExit as exc:
                self.assertEqual(exc.code, 1, out.getvalue())
                self.assertFalse(success, out.getvalue())
        self.assertNotIn("test-password", out.getvalue())
        result = json.loads(out.getvalue())
        self.assertEqual(result["ok"], success, result)
        return result

    def test_collisions_and_redaction(self):
        first = dict(CECA_INSTANCE_ID="abc", AI_DATABASE_URL="postgresql://x:test-password@localhost/a",
                     AI_DATA_DIR=str(self.root / "data"), AI_REGISTRY=str(self.root / "registry"),
                     CECA_MASTER_KEY_FILE=str(self.root / "master"))
        second = dict(first, CECA_INSTANCE_ID="xyz", AI_DATABASE_URL="dbname=a host=127.0.0.1",
                      AI_DATA_DIR=str(self.root / "data" / "sub"))
        paths = []
        for cfg in (first, second):
            file = self.root / cfg["CECA_INSTANCE_ID"]
            file.write_text("".join(f"{k}={v}\n" for k, v in cfg.items()), encoding="utf-8")
            paths.append(file)
        with patch.dict(os.environ, AI_DATABASE_URL="dbname=ignored"):
            result = self.invoke("check", *paths, success=False)
        self.assertEqual(set(result["conflicts"][0]["fields"]), {
            "AI_DATA_DIR", "AI_REGISTRY", "AI_DATABASE_URL", "AI_QDRANT_COLLECTION",
            "CECA_HTTP_PORT", "CECA_MASTER_KEY_FILE",
        })
        second.update(AI_DATABASE_URL="dbname=b host=localhost", CECA_HTTP_PORT="8101",
                      AI_DATA_DIR=str(self.root / "xyz_data"), AI_REGISTRY=str(self.root / "keys"),
                      CECA_MASTER_KEY_FILE=str(self.root / "xyz_master"), AI_RETRIEVAL_MODE="lexical")
        self.assertTrue(compare([first, second])["ok"])
        second["AI_REGISTRY"] = str(self.root / "data/keys")
        self.assertFalse(compare([first, second])["ok"])

    def test_serve_checks_peers_first(self):
        first = initialize("abc", self.root)
        second = initialize("xyz", self.root)
        peer = second / "ceca.conf"
        peer.write_text(peer.read_text(encoding="utf-8").replace("AI_DATABASE_URL=",
                        "AI_DATABASE_URL=dbname=xyz"), encoding="utf-8")
        with patch.dict(os.environ, {"CECA_CONFIG": str(first / "ceca.conf"),
                                     "AI_DATABASE_URL": "dbname=abc"}, clear=True), \
                patch("uvicorn.run") as serve:
            self.invoke("serve", "--peer", peer, success=False)
            serve.assert_not_called()
            os.environ["CECA_HTTP_PORT"] = "8101"
            main(["instance", "serve", "--peer", str(peer)])
            self.assertEqual(serve.call_args.kwargs["port"], 8101)

    @unittest.skipUnless(os.getenv("AI_TEST_MAINTENANCE_URL"), "requires disposable cluster with CREATEDB")
    def test_upgrade_rollback_and_neighbor(self):
        admin_url = os.environ["AI_TEST_MAINTENANCE_URL"]
        admin = self.enterContext(psycopg.connect(admin_url, autocommit=True))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        projects = {}

        def cleanup(name):
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))

        for name in ("abc", "xyz"):
            dbname = "test_" + uuid4().hex
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
            self.addCleanup(cleanup, dbname)
            url = make_conninfo(admin_url, dbname=dbname)
            project = initialize(name, self.root)
            data = self.root / ("data_" + name)
            config = project / "ceca.conf"
            config.write_text(f"CECA_INSTANCE_ID={name}\nAI_ADDONS_PATH=custom_addons\n"
                              f"AI_ADDONS={name}_base\nAI_DATABASE_URL={url}\n"
                              f"AI_DATA_DIR={data}\nAI_REGISTRY={data}/clients.json\n",
                              encoding="utf-8")
            projects[name] = config, url, data
            os.environ["CECA_CONFIG"] = str(config)
            with redirect_stdout(io.StringIO()):
                main(["addons", "upgrade"])
            (data / "marker").write_text(name + " 日本語", encoding="utf-8")

        cfg, url, data = projects["abc"]
        os.environ["CECA_CONFIG"] = str(cfg)
        backup = self.root / "snapshot"
        with psycopg.connect(url):
            self.invoke("backup", backup, "--offline", success=False)
        self.assertFalse(backup.exists())
        self.invoke("backup", data / "invalid", "--offline", success=False)
        manifest = cfg.parent / "custom_addons/abc_base/__manifest__.py"
        old = manifest.read_text(encoding="utf-8")
        manifest.write_text(old.replace("1.0", "1.1"), encoding="utf-8")
        self.invoke("upgrade", backup, "--offline")
        self.invoke("verify", backup)
        self.invoke("backup", backup, "--offline", success=False)
        self.invoke("rollback", backup, "--offline", success=False)
        (data / "marker").write_text("changed", encoding="utf-8")
        os.environ["CECA_CONFIG"] = str(projects["xyz"][0])
        self.invoke("rollback", backup, "--offline", success=False)
        os.environ["CECA_CONFIG"] = str(cfg)
        manifest.write_text(old, encoding="utf-8")
        result = self.invoke("rollback", backup, "--offline")
        self.addCleanup(cleanup, result["retained_database"])
        self.assertEqual((Path(result["retained_data"]) / "marker").read_text(encoding="utf-8"), "changed")
        for name, (_, current, files) in projects.items():
            self.assertEqual((files / "marker").read_text(encoding="utf-8"), name + " 日本語")
            with psycopg.connect(current) as db:
                self.assertEqual(db.execute("SELECT name, version FROM ai_modules").fetchall(),
                                 [(name + "_base", "1.0")])
        with psycopg.connect(admin_url, dbname=result["retained_database"]) as db:
            self.assertEqual(db.execute("SELECT version FROM ai_modules").fetchone()[0], "1.1")
        (backup / "data/marker").write_text("tampered", encoding="utf-8")
        self.invoke("verify", backup, success=False)
