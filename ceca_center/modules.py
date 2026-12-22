"""CLI and public imports for CECA Center modules."""
import argparse
import ast
import json
from ceca_center.config import option, required_option
import re

from ceca_center.core.registry import PATHS, Registry, resolve
from ceca_center.core.lifecycle import change, history, status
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
    (folder / "models.py").write_text(
        'from ceca_center.orm import Field, Model\n\n\n'
        'class Item(Model):\n'
        f'    _name = "{name}.item"\n'
        '    _acl = {"service_user": {"create", "read", "write", "unlink"}}\n'
        '    title = Field(required=True)\n', encoding="utf-8")
    (folder / "__init__.py").write_text(
        'from .models import Item\n\n\n'
        'def register(app, registry):\n    registry.model(Item)\n', encoding="utf-8")
    return folder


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
            for name in resolve(option("AI_ADDONS", Settings().addons)):
                emit(name)
        elif args.command in ("history", "status"):
            import psycopg
            with psycopg.connect(required_option("AI_DATABASE_URL")) as db:
                if args.command == "history":
                    for row in history(db):
                        emit(*row)
                else:
                    roots, modules = status(db)
                    emit("selection:", "database " + roots[0] if roots else "AI_ADDONS")
                    for name, version, enabled in modules:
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
