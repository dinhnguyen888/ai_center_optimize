"""Native per-instance operations. Peer files describe services on one host."""

import argparse
from itertools import combinations
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import psycopg
from psycopg.conninfo import conninfo_to_dict

from .config import options, read_config
from .models.schemas import ServiceError


class ResourceError(ValueError):
    """Safe to print. Do not include DSNs or values of configuration fields."""


def host(value):
    value = value.lower().rstrip(".")
    return "loopback" if value in ("localhost", "127.0.0.1", "::1") else value


def resources(values):
    name = values.get("CECA_INSTANCE_ID", "")
    if not re.fullmatch("[a-z][a-z0-9_-]{0,62}", name):
        raise ResourceError("Set a distinct CECA_INSTANCE_ID")
    db = conninfo_to_dict(values.get("AI_DATABASE_URL", ""))
    if not db.get("dbname") or db.get("service") or "," in db.get("host", ""):
        raise ResourceError("AI_DATABASE_URL must specify a single PostgreSQL database")
    address = db.get("hostaddr") or db.get("host", "")
    if not address or address.startswith("/"):
        address = "localhost"
    try:
        port = int(values.get("CECA_HTTP_PORT", "8000"))
    except ValueError:
        raise ResourceError("Invalid CECA_HTTP_PORT") from None
    if not 1 <= port <= 65535:
        raise ResourceError("Invalid CECA_HTTP_PORT")
    paths = {
        "AI_DATA_DIR": Path(values.get("AI_DATA_DIR", "/var/lib/ai-center")),
        "AI_REGISTRY": Path(values.get("AI_REGISTRY", "/var/lib/ai-center/clients.json")),
    }
    if values.get("CECA_MASTER_KEY_FILE"):
        paths["CECA_MASTER_KEY_FILE"] = Path(values["CECA_MASTER_KEY_FILE"])
    if not all(path.is_absolute() for path in paths.values()):
        raise ResourceError("Instance paths must be absolute")
    if values.get("AI_RETRIEVAL_MODE", "qdrant") not in ("lexical", "qdrant"):
        raise ResourceError("Invalid AI_RETRIEVAL_MODE")
    result = {
        "CECA_INSTANCE_ID": name, "CECA_HTTP_PORT": port,
        "AI_DATABASE_URL": (host(address), int(db.get("port") or 5432), db["dbname"]),
    }
    endpoint = values.get("AI_QDRANT_URL", "http://127.0.0.1:6333")
    if endpoint and values.get("AI_RETRIEVAL_MODE", "qdrant") == "qdrant":
        url = urlsplit(endpoint)
        if not url.hostname or url.scheme not in ("http", "https"):
            raise ResourceError("Invalid AI_QDRANT_URL")
        result["AI_QDRANT_COLLECTION"] = (
            host(url.hostname), url.port or (443 if url.scheme == "https" else 80),
            url.path.rstrip("/"), values.get("AI_QDRANT_COLLECTION", "ai_documents"),
        )
    return result, {key: path.resolve() for key, path in paths.items()}


def compare(configs):
    profiles = [resources(config) for config in configs]
    collisions = []
    for (left, a), (right, b) in combinations(profiles, 2):
        fields = {k for k in left.keys() & right.keys() if left[k] == right[k]}
        for x, p in a.items():
            for y, q in b.items():
                if p.is_relative_to(q) or q.is_relative_to(p) or (
                        p.exists() and q.exists() and p.samefile(q)):
                    fields.update((x, y))
        if fields:
            collisions.append(dict(instances=[left["CECA_INSTANCE_ID"], right["CECA_INSTANCE_ID"]],
                                   fields=sorted(fields)))
    return {"ok": not collisions, "instances": len(profiles), "conflicts": collisions}


def main(argv, machine=False):
    parser = argparse.ArgumentParser(prog="ceca instance")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("check").add_argument("configs", nargs="+", type=Path)
    for action in ("serve", "backup", "upgrade", "rollback", "verify"):
        cmd = commands.add_parser(action)
        cmd.add_argument("--peer", action="append", type=Path, default=[])
        if action != "serve":
            cmd.add_argument("folder", type=Path)
        if action not in ("serve", "verify"):
            cmd.add_argument("--offline", action="store_true", required=True,
                             help="confirm the instance and its workers have stopped")
    args = parser.parse_args(argv)
    try:
        if args.action == "check":
            if len(args.configs) < 2:
                parser.error("check requires at least two ceca.conf files")
            result = compare([read_config(p) for p in args.configs])
        else:
            current = {**options(), **os.environ}
            peers = [read_config(p) for p in args.peer]
            result = compare([current, *peers])
            if result["ok"]:
                if args.action == "serve":
                    import uvicorn
                    return uvicorn.run("ceca_center.main:create_app", factory=True,
                                       host="127.0.0.1", port=resources(current)[0]["CECA_HTTP_PORT"])
                from .core.instance_backup import operate
                for peer in peers:
                    for path in resources(peer)[1].values():
                        if args.folder.resolve().is_relative_to(path) or path.is_relative_to(args.folder.resolve()):
                            raise ResourceError("Backup directory overlaps peer resources")
                result = operate(args.action, args.folder, current["CECA_INSTANCE_ID"])
    except (OSError, ValueError, RuntimeError, psycopg.Error, ServiceError, KeyError, TypeError,
            SyntaxError) as exc:
        from .core.instance_backup import OperationError
        message = (str(exc) if isinstance(exc, (OperationError, ResourceError))
                   else "Check instance settings, paths and PostgreSQL access")
        result = {"ok": False, "error": message}
    print(json.dumps(result, ensure_ascii=False, indent=None if machine else 2))
    if not result["ok"]:
        raise SystemExit(1)
