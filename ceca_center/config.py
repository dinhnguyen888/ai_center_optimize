"""Deployment options, without copying credentials into process-global os.environ."""
import os
import re
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType


@lru_cache(maxsize=8)
def _read(path, required):
    if not required and not path.exists():
        return {}
    return read_config(path)


def read_config(path):
    options = {}
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        key, sep, value = line.partition("=")
        key = key.strip().upper()
        if not sep or not re.fullmatch(r"(AI|CECA)_[A-Z0-9_]+", key) or key in options:
            raise ValueError(f"Invalid or duplicate CECA option at {path}:{line_number}")
        options[key] = value.strip()
    return MappingProxyType(options)


def options():
    explicit = os.getenv("CECA_CONFIG")
    return _read(Path(explicit or "ceca.conf").resolve(), bool(explicit))


def option(name, default=None):
    return os.environ.get(name, options().get(name, default))


def required_option(name):
    value = option(name)
    if not value:
        raise KeyError(name)
    return value


def deployment_defaults():
    """Defaults for the installed process, not for explicit test constructors."""
    host = "qdrant" if option("CECA_CONTAINER") == "1" else "127.0.0.1"
    return {
        "AI_QDRANT_URL": f"http://{host}:6333",
        "AI_EMBEDDING_MODEL": "bge-m3",
        "AI_EMBEDDING_DIMENSIONS": "1024",
    }


def validate_deployment(settings):
    if settings.retrieval_mode not in ("qdrant","lexical"):
        raise ValueError("AI_RETRIEVAL_MODE must be qdrant or lexical")
    if settings.retrieval_mode == "qdrant" and bool(settings.qdrant_url) != bool(settings.embedding_model):
        raise ValueError("Set AI_QDRANT_URL and AI_EMBEDDING_MODEL together")
