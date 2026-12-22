import tempfile
import unittest
from pathlib import Path

from ceca_center.core.architecture import violations
from ceca_center.modules import scaffold


class SqlBoundaries(unittest.TestCase):
    def test_workspace(self):
        self.assertEqual(violations(Path(__file__).resolve().parents[1]), [])

    def test_scaffold_and_sql_locations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            custom = root / "custom_addons"
            custom.mkdir()
            addon = scaffold("demo_boundaries", custom)
            self.assertIn("class Item", (addon / "models.py").read_text(encoding="utf-8"))
            self.assertNotIn("class Item", (addon / "__init__.py").read_text(encoding="utf-8"))
            (addon / "persistence.py").write_text('db.execute("SELECT 1")', encoding="utf-8")
            (addon / "models.py").write_text(
                'class Report:\n    _view = "SELECT id FROM data"\n', encoding="utf-8"
            )
            self.assertEqual(violations(root), [])
            for name, code in [
                ("routes.py", "cursor.execute(query, args)"),
                ("service.py", 'query = "UPDATE secret SET value=%s"'),
                ("models.py", "db.executemany(statement, rows)"),
                ("__init__.py", 'db.execute("SELECT 1")'),
            ]:
                file = addon / name
                file.write_text(code, encoding="utf-8")
                self.assertIn(name, violations(root)[0])
                file.unlink()
