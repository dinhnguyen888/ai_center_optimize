"""CLI and public imports for CECA Center modules."""
import argparse
import ast
import json
import os
import re

from ceca_center.core.registry import PATHS, Registry, resolve
from ceca_center.core.lifecycle import selected
from ceca_center.settings import Settings


def scaffold(name, root=None):
    if not re.fullmatch("[a-z][a-z0-9_]*", name) or "__" in name:
        raise ValueError("Expected a lowercase Python package name")
    if any((path / name).exists() for path in PATHS.values()):
        raise ValueError(f"Addon already exists: {name}")
    folder = (root or PATHS["custom_addons"]) / name
    folder.mkdir()
    (folder / "__manifest__.py").write_text(
        repr(dict(name=name, version="1.0", depends=[])) + "\n", encoding="utf-8")
    (folder / "__init__.py").write_text(
        'from ceca_center.orm import Field, Model\n\n\n'
        'class Item(Model):\n'
        f'    _name = "{name}.item"\n'
        '    _acl = {"service_user": {"create", "read", "write", "unlink"}}\n'
        '    title = Field(required=True)\n\n\n'
        'def register(app, registry):\n    registry.model(Item)\n', encoding="utf-8")
    return folder


def change(settings, command, names):
    from ceca_center.models.store import Store
    from ceca_center.core.app import create_app

    if settings.profile != "generic":
        raise ValueError("Module commands require generic profile")
    store = Store(settings)
    with store.atomic() as db:
        db.execute("SELECT pg_advisory_xact_lock(19761202)")
        roots = list(dict.fromkeys(n.strip() for n in selected(store, settings.addons).split(",") if n.strip()))
        previous = resolve(",".join(roots))
        if command == "install":
            roots.extend(n for n in names if n not in roots)
        elif command == "uninstall":
            if set(names) - previous.keys():
                raise ValueError("Addon not enabled")
            roots = [n for n in roots if n not in names]
        elif command == "use-env":
            roots = [settings.addons]
        elif command != "upgrade":
            raise ValueError(command)
        selection = ",".join(roots)
        plan = resolve(selection)
        if command == "uninstall" and set(names).intersection(plan):
            raise ValueError("Another enabled addon requires this dependency")
        if db.execute("SELECT to_regclass('ai_modules')").fetchone()[0]:
            removed = {row[0] for row in db.execute("SELECT name FROM ai_modules WHERE enabled")} - plan.keys()
            if removed and db.execute(
                "SELECT 1 FROM requests WHERE state IN ('queued','running') LIMIT 1"
            ).fetchone():
                raise ValueError("Drain jobs before disabling addons")
        create_app(settings, store=store, selection=selection)
        if command == "use-env":
            db.execute("DELETE FROM ai_selection")
        elif command != "upgrade":
            db.execute("""INSERT INTO ai_selection VALUES(true,%s)
                ON CONFLICT(singleton) DO UPDATE SET roots=excluded.roots""", (selection,))
        return list(plan)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    sub = parser.add_subparsers(dest="command")
    for op in ("plan", "status", "list", "upgrade", "use-env", "history"):
        sub.add_parser(op)
    for op in ("install", "uninstall"):
        sub.add_parser(op).add_argument("names", nargs="+")
    sub.add_parser("scaffold").add_argument("name")
    args = parser.parse_args(argv)
    results = []
    def emit(*values):
        if args.json:
            results.append(values[0] if len(values) == 1 else values)
        else:
            print(*values)
    try:
        if args.command == "scaffold":
            emit(scaffold(args.name))
        elif args.command == "list":
            for root in PATHS.values():
                for file in sorted(root.glob("*/__manifest__.py")):
                    manifest = ast.literal_eval(file.read_text(encoding="utf-8"))
                    emit(file.parent.name, manifest.get("version"), ",".join(manifest.get("depends", [])))
        elif args.command in (None, "plan"):
            for name in resolve(os.getenv("AI_ADDONS", Settings().addons)):
                emit(name)
        elif args.command == "history":
            import psycopg
            with psycopg.connect(os.environ["AI_DATABASE_URL"]) as db:
                if db.execute("SELECT to_regclass('ai_migration_history')").fetchone()[0]:
                    for row in db.execute("""SELECT addon,previous_version,version,script,applied_at
                            FROM ai_migration_history ORDER BY id DESC LIMIT 100"""):
                        emit(*row)
        elif args.command == "status":
            import psycopg
            with psycopg.connect(os.environ["AI_DATABASE_URL"]) as db:
                roots = None
                if db.execute("SELECT to_regclass('ai_selection')").fetchone()[0]:
                    roots = db.execute("SELECT roots FROM ai_selection WHERE singleton").fetchone()
                emit("selection:", "database " + roots[0] if roots else "AI_ADDONS")
                if db.execute("SELECT to_regclass('ai_modules')").fetchone()[0]:
                    for name, version, enabled in db.execute(
                        "SELECT name,version,enabled FROM ai_modules ORDER BY name"
                    ):
                        emit(name, version, "enabled" if enabled else "disabled")
        else:
            for name in change(Settings.from_env(), args.command, getattr(args, "names", [])):
                emit(name)
        if args.json:
            print(json.dumps(results, default=str))
    except (ValueError, FileExistsError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
