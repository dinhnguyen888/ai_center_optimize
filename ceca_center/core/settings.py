"""Compose immutable deployment settings from literal addon declarations.

Reading declarations must not import addon packages or open a database.
"""

import ast
from dataclasses import field, fields, make_dataclass
from pathlib import Path
import re
from urllib.parse import urlsplit

from ceca_center.core.registry import PATHS


TYPES = {"str": str, "int": int, "bool": bool, "path": Path}


def check_url(value, *, loopback_only=False):
    if not value:
        return
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("Invalid configured service URL")
    if loopback_only and parsed.scheme != "https" and parsed.hostname not in {
        "localhost", "127.0.0.1", "::1"
    }:
        raise ValueError("HTTP is allowed only for loopback development")


def declarations(paths=None):
    specs = {}
    pairs = []
    for root in (paths or PATHS).values():
        for manifest in sorted(root.glob("*/__manifest__.py")):
            data = ast.literal_eval(manifest.read_text(encoding="utf-8"))
            filename = data.get("settings")
            if filename is None:
                continue
            if filename != "__settings__.py":
                raise ValueError(f"Invalid settings declaration: {manifest}")
            source = manifest.parent / filename
            declaration = ast.literal_eval(source.read_text(encoding="utf-8"))
            if not isinstance(declaration, dict) or set(declaration) - {"fields", "paired"}:
                raise ValueError(f"Invalid settings declaration: {source}")
            local = declaration.get("fields", {})
            for name, spec in local.items():
                if (not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name.startswith("_")
                        or name in specs or not isinstance(spec, dict)
                        or set(spec) - {"type", "default", "secret", "min", "max", "url", "relative"}
                        or spec.get("type") not in TYPES or "default" not in spec):
                    raise ValueError(f"Invalid or duplicate setting: {name}")
                kind = TYPES[spec["type"]]
                default = spec["default"]
                if kind is Path:
                    if not isinstance(default, str):
                        raise ValueError(f"Invalid path setting: {name}")
                    default = Path(default)
                    if spec.get("relative"):
                        default = manifest.parent / default
                elif type(default) is not kind:
                    raise ValueError(f"Invalid default setting: {name}")
                if "url" in spec and (kind is not str or spec["url"] not in {"service", "origin"}):
                    raise ValueError(f"Invalid URL setting: {name}")
                specs[name] = dict(spec, default=default, owner=manifest.parent.name)
            for pair in declaration.get("paired", []):
                if not isinstance(pair, list) or len(pair) != 2 or not all(key in local for key in pair):
                    raise ValueError(f"Invalid paired settings: {source}")
                pairs.append(tuple(pair))
    return specs, pairs


def validate(settings, specs, pairs):
    for name, spec in specs.items():
        value = getattr(settings, name)
        kind = TYPES[spec["type"]]
        if (not isinstance(value, Path) if kind is Path else type(value) is not kind):
            raise ValueError(f"Invalid type for setting {name}")
        if (("min" in spec and value < spec["min"])
                or ("max" in spec and value > spec["max"])):
            raise ValueError(f"Setting {name} exceeds the accepted boundary")
        if spec.get("url"):
            try:
                check_url(value, loopback_only=spec["url"] == "origin")
            except ValueError:
                raise ValueError(f"Invalid URL for setting {name}") from None
    for first, second in pairs:
        if bool(getattr(settings, first)) != bool(getattr(settings, second)):
            raise ValueError(f"Settings {first} and {second} must be configured together")


def compose(base, *, paths=None, validator=None, module="ceca_center.settings"):
    specs, pairs = declarations(paths)
    reserved = {item.name for item in fields(base)} | set(dir(base))
    if reserved & specs.keys():
        raise ValueError(f"Addon settings conflict with core: {sorted(reserved & specs.keys())}")

    def post_init(self):
        base.__post_init__(self)
        validate(self, specs, pairs)
        if validator:
            validator(self)

    result = make_dataclass("Settings", [
        (name, TYPES[spec["type"]], field(default=spec["default"],
            repr=not spec.get("secret", False), metadata={"addon": spec["owner"]}))
        for name, spec in specs.items()
    ], bases=(base,), frozen=True, namespace={"__post_init__": post_init, "__module__": module})
    result()  # Fail immediately for malformed defaults, without exposing values.
    return result
