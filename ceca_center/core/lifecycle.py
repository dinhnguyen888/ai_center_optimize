"""Transactional addon setup for the generic runtime."""

import ast
import re
import runpy
from importlib import import_module
from pathlib import Path


def selected(store, fallback):
    with store.connect() as db:
        if db.execute("SELECT to_regclass('ai_selection')").fetchone()[0]:
            row = db.execute("SELECT roots FROM ai_selection WHERE singleton").fetchone()
            if row:
                return row[0]
    return fallback


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d+(?:\.\d+){1,4}", value):
        raise ValueError(f"Invalid addon version: {value!r}")
    parts = tuple(map(int, value.split(".")))
    return parts + (0,) * (5 - len(parts))


def scripts(root, old, target):
    result = {"pre": [], "post": [], "end": []}
    folders = [p for p in (root / "migrations").glob("*") if p.is_dir() and not p.name.startswith("_")]
    for folder in sorted(folders, key=lambda p: (version(p.name), p.name)):
        if not version(old) < version(folder.name) <= version(target):
            continue
        for file in sorted(folder.glob("*.py")):
            if file.name == "__init__.py":
                continue
            stage, sep, _ = file.stem.partition("-")
            if not sep or stage not in result:
                raise ValueError(f"Invalid migration filename: {file}")
            result[stage].append(file)
    return result


def migrate(db, name, files, old):
    for file in files:
        runpy.run_path(str(file))["migrate"](db, old)
        db.execute("""INSERT INTO ai_migration_history(addon,previous_version,version,script)
                      VALUES (%s,%s,%s,%s)""", (name, old, file.parent.name, file.name))


def synchronize(registry, app):
    with app.state.store.atomic() as db:
        db.execute("SELECT pg_advisory_xact_lock(19761202)")
        db.execute("""CREATE TABLE IF NOT EXISTS ai_selection(
            singleton BOOLEAN PRIMARY KEY CHECK(singleton), roots TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS ai_field_owners(
            model TEXT, field TEXT, addon TEXT NOT NULL, kind TEXT NOT NULL,
            PRIMARY KEY(model,field))""")
        db.execute("""CREATE TABLE IF NOT EXISTS ai_modules (
            name TEXT PRIMARY KEY, version TEXT NOT NULL, enabled BOOLEAN NOT NULL,
            changed_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
        installed = {r["name"]: r for r in db.execute("SELECT * FROM ai_modules")}
        db.execute("""CREATE TABLE IF NOT EXISTS ai_migration_history (
            id BIGSERIAL PRIMARY KEY, addon TEXT NOT NULL, previous_version TEXT NOT NULL,
            version TEXT NOT NULL, script TEXT NOT NULL, applied_at TIMESTAMPTZ DEFAULT clock_timestamp())""")
        pending = []
        prepared = []
        for name, package in registry.plan.items():
            module = import_module(package)
            root = Path(module.__file__).parent
            manifest = ast.literal_eval((root / "__manifest__.py").read_text(encoding="utf-8"))
            target = manifest["version"]
            old = installed.get(name, {}).get("version")
            if old and version(old) > version(target):
                raise ValueError(f"Refusing downgrade of {name}: {old} -> {target}")
            version(target)
            steps = scripts(root, old, target) if old and old != target else None
            for files in (steps or {}).values():
                for file in files:
                    compile(file.read_text(encoding="utf-8"), str(file), "exec")
            prepared.append((name, module, manifest, target, old, steps))
        for name, module, manifest, target, old, steps in prepared:
            if steps:
                migrate(db, name, steps["pre"], old)
            if not old and "pre_init_hook" in manifest:
                getattr(module, manifest["pre_init_hook"])(db)
            registry.register_module(name, module, manifest, app)
            if steps:
                migrate(db, name, steps["post"], old)
                pending.append((name, steps["end"], old))
            if not old and "post_init_hook" in manifest:
                getattr(module, manifest["post_init_hook"])(db)
            db.execute("""INSERT INTO ai_modules(name, version, enabled) VALUES (%s,%s,true)
                ON CONFLICT(name) DO UPDATE SET version=excluded.version, enabled=true, changed_at=now()
                WHERE ai_modules.version <> excluded.version OR NOT ai_modules.enabled""",
                (name, target))
        from ceca_center.core.relations import finalize

        finalize(registry, db)
        for name, files, old in pending:
            migrate(db, name, files, old)
        db.execute("""UPDATE ai_modules SET enabled=false, changed_at=now()
                      WHERE enabled AND NOT (name=ANY(%s::text[]))""", (list(registry.plan),))



def change(settings, command, names):
    from ceca_center.core.registry import resolve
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


def history(db):
    if not db.execute("SELECT to_regclass('ai_migration_history')").fetchone()[0]:
        return []
    return db.execute("""
        SELECT addon,previous_version,version,script,applied_at
        FROM ai_migration_history ORDER BY id DESC LIMIT 100
    """).fetchall()


def status(db):
    roots = None
    if db.execute("SELECT to_regclass('ai_selection')").fetchone()[0]:
        roots = db.execute("SELECT roots FROM ai_selection WHERE singleton").fetchone()
    modules = []
    if db.execute("SELECT to_regclass('ai_modules')").fetchone()[0]:
        modules = db.execute("SELECT name,version,enabled FROM ai_modules ORDER BY name").fetchall()
    return roots, modules
