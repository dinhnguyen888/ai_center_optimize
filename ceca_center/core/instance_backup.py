"""Offline PostgreSQL and data-directory snapshots for a single trusted deployment."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from ceca_center import __version__
from ceca_center.config import option
from ceca_center.settings import Settings
from .lifecycle import change, status
from .registry import resolve


class OperationError(ValueError):
    pass


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def tree_digest(root):
    if root.is_symlink() or not root.is_dir():
        raise OperationError("Expected a regular data directory")
    digest = hashlib.sha256()
    for item in sorted(root.rglob("*")):
        if item.is_symlink() or not (item.is_file() or item.is_dir()):
            raise OperationError("Only regular files and directories can be backed up")
        digest.update(os.fsencode(item.relative_to(root)) + b"\0")
        digest.update(checksum(item).encode() if item.is_file() else b"dir")
    return digest.hexdigest()


def pg_tool(command, params, *args):
    # No database passwords in argv, logs or the snapshot manifest.
    keys = {"host", "port", "hostaddr", "user", "password", "dbname", "sslmode",
            "sslrootcert", "sslcert", "sslkey", "connect_timeout", "passfile", "application_name"}
    if params.keys() - keys:
        raise OperationError("Unsupported PostgreSQL connection option for backup")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PG", "AI_", "CECA_"))}
    names = {"dbname": "PGDATABASE", "connect_timeout": "PGCONNECT_TIMEOUT",
             "application_name": "PGAPPNAME"}
    env.update({names.get(k, "PG" + k.upper()): v for k, v in params.items()})
    result = subprocess.run([command, "--no-password", *args], env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    if result.returncode:
        raise OperationError(f"{command} failed. Check local PostgreSQL tools and access")


def installed(params):
    with psycopg.connect(**params) as db:
        if not db.execute("SELECT to_regclass('ai_modules')").fetchone()[0]:
            raise OperationError("Expected an initialized CECA database")
        _, modules = status(db)
        return {name: version for name, version, enabled in modules if enabled}


def snapshot(folder, data, params, identity):
    if folder.exists() or folder.is_symlink():
        raise OperationError("Backup destination already exists")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder.parent) as tmp:
        stage = Path(tmp) / "snapshot"
        stage.mkdir(mode=0o700)
        modules = installed(params)
        original = tree_digest(data)
        dump = stage / "database.dump"
        pg_tool("pg_dump", params, "--format=custom", "--no-owner", "--no-acl", "--file", dump)
        shutil.copytree(data, stage / "data", symlinks=True)
        if tree_digest(stage / "data") != original or tree_digest(data) != original:
            raise OperationError("Data changed during backup")
        manifest = dict(identity, modules=modules, tool_version=__version__,
                        database_sha256=checksum(dump), data_sha256=original)
        (stage / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
        stage.rename(folder)
    return manifest


def verify(folder, identity):
    if any(p.is_symlink() for p in (folder, folder / "manifest.json", folder / "database.dump")):
        raise OperationError("Invalid backup path")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or any(manifest.get(k) != v for k, v in identity.items()):
        raise OperationError("Snapshot belongs to another instance, database or data directory")
    if (checksum(folder / "database.dump") != manifest["database_sha256"]
            or tree_digest(folder / "data") != manifest["data_sha256"]):
        raise OperationError("Backup checksum mismatch")
    return manifest


def idle(admin, name):
    if admin.execute(
        "SELECT 1 FROM pg_stat_activity WHERE datname=%s LIMIT 1",
        (name,),
    ).fetchone():
        raise OperationError("Database still has active clients. Stop this instance and its workers")


def rollback(admin, folder, data, params, manifest):
    modules = manifest["modules"]
    if resolve(",".join(modules)).versions != modules:
        raise OperationError("Restore the matching addon source before rollback")
    name = params["dbname"]
    if not admin.execute(
        "SELECT 1 FROM pg_database WHERE datname=%s AND pg_get_userbyid(datdba)=current_user",
        (name,),
    ).fetchone():
        raise OperationError("Run rollback as the owner of the target database")
    suffix = uuid4().hex[:16]
    restored, previous = "ceca_restore_" + suffix, "ceca_previous_" + suffix
    saved = data.with_name(data.name + ".before-" + suffix)
    if saved.exists() or saved.is_symlink():
        raise OperationError("Recovery destination already exists")
    with TemporaryDirectory(dir=data.parent) as tmp:
        stage = Path(tmp) / "data"
        shutil.copytree(folder / "data", stage, symlinks=True)
        if tree_digest(stage) != manifest["data_sha256"]:
            raise OperationError("Staged data differs from snapshot")
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(restored)))
        try:
            target = dict(params, dbname=restored)
            pg_tool("pg_restore", target, "--single-transaction", "--no-owner", "--no-acl",
                    "--dbname", restored, folder / "database.dump")
            if installed(target) != modules:
                raise OperationError("Restored modules differ from manifest")
            idle(admin, name)
            with admin.transaction():
                rename = sql.SQL("ALTER DATABASE {} RENAME TO {}")
                admin.execute(rename.format(sql.Identifier(name), sql.Identifier(previous)))
                admin.execute(rename.format(sql.Identifier(restored), sql.Identifier(name)))
                data.rename(saved)
                stage.rename(data)
        except Exception as exc:
            # Keep both databases and the displaced data for operator recovery.
            if saved.exists():
                if data.exists():
                    data.rename(data.with_name(data.name + ".restore-" + suffix))
                saved.rename(data)
            raise OperationError(f"Rollback failed. Inspect retained database {restored}") from exc
    return {"retained_database": previous, "retained_data": str(saved),
            "reindex_required": "knowledge" in modules}


def operate(action, folder, instance):
    settings = Settings.from_env()
    params = conninfo_to_dict(settings.database_url)
    name = params["dbname"]
    data = settings.data_dir.resolve()
    if (name in ("postgres", "template0", "template1") or not data.name
            or data != settings.data_dir or not settings.registry.resolve().is_relative_to(data)):
        raise OperationError("Use a dedicated database and canonical data directory containing the registry")
    key = option("CECA_MASTER_KEY_FILE")
    if key and Path(key).resolve().is_relative_to(data):
        raise OperationError("Keep the master key outside the data directory")
    if Path(os.environ.get("CECA_CONFIG", "ceca.conf")).resolve().is_relative_to(data):
        raise OperationError("Keep ceca.conf outside the data directory")
    if folder.is_symlink() or folder.resolve().is_relative_to(data) or data.is_relative_to(folder.resolve()):
        raise OperationError("Keep backups separate from live data")
    identity = {"format": "ceca.instance.1", "instance": instance, "database": name,
                "data_dir": str(data), "registry": str(settings.registry.resolve())}
    result = dict(ok=True, action=action, instance=instance)
    if action in ("verify", "rollback"):
        manifest = verify(folder, identity)
        if action == "verify":
            return dict(result, modules=manifest["modules"])
    with psycopg.connect(**dict(params, dbname="postgres"), autocommit=True) as admin:
        params.update(host=admin.info.host, port=str(admin.info.port), user=admin.info.user)
        if not admin.execute("SELECT pg_try_advisory_lock(19761203, hashtext(%s))", (name,)).fetchone()[0]:
            raise OperationError("Another maintenance operation is running")
        idle(admin, name)
        if action == "rollback":
            return dict(result, **rollback(admin, folder, data, params, manifest))
        manifest = snapshot(folder, data, params, identity)
        result["modules"] = manifest["modules"]
        if action == "upgrade":
            try:
                result["upgraded"] = change(settings, "upgrade", [])
            except Exception as exc:
                raise OperationError("Upgrade failed. Snapshot retained. Check code and migration versions") from exc
    return result
