"""Read deployment configuration and manifests without starting the application."""

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from .config import option, options
from . import __version__
from .core.discovery import DiscoveryError
from .core.registry import resolve
from .core.settings import check_url
from .settings import Settings
from .models.schemas import ServiceError
from .provider_policy import ProviderPolicy


def inspect_config():
    errors, warnings = [], []
    result = {"errors": errors, "warnings": warnings, "core_version": __version__}
    try:
        file_options = options()
    except (OSError, ValueError):
        errors.append("Cannot read configuration. Check CECA_CONFIG, UTF-8 and duplicate keys.")
        return result
    if not os.getenv("CECA_CONFIG") and not Path("ceca.conf").is_file():
        warnings.append("No ceca.conf in the working directory. Using environment and defaults.")
    result["overrides"] = sorted(file_options.keys() & os.environ.keys())
    try:
        settings = Settings.from_env()
    except DiscoveryError as exc:
        errors.append(str(exc))
        return result
    except (ValueError, OSError, SyntaxError, TypeError, AttributeError, RuntimeError) as exc:
        # Conversion errors can contain the input. Only expose known field names.
        names = [f"AI_{key.upper()}" for key in Settings.__dataclass_fields__
                 if re.search(rf"\b(?:AI_)?{key}\b", str(exc), re.IGNORECASE)]
        errors.append("Invalid deployment settings. Check " +
                      (", ".join(names) or "types, limits, URLs and absolute paths on Linux/WSL") + ".")
        return result
    if not settings.database_url.strip():
        errors.append("AI_DATABASE_URL is missing. Compose supplies this inside the API container.")
    try:
        plan = resolve(settings.addons)
    except DiscoveryError as exc:
        errors.append(str(exc))
        return result
    except (ValueError, OSError, SyntaxError):
        errors.append("Cannot resolve AI_ADDONS. Check manifests, dependencies and versions.")
        return result
    result["configured_plan"] = list(plan)
    result["addon_versions"] = plan.versions
    result["external_roots"] = sum(key.startswith("_ceca_ext_") for key in plan.paths)
    if "ai_base" in plan:
        try:
            policy = ProviderPolicy.read()
            policy.validate(plan, settings)
            result["provider_restricted"] = any(
                value is not None for value in vars(policy).values()
            )
        except ServiceError as exc:
            errors.append("Provider policy: " + exc.code)
        except (ValueError, TypeError):
            errors.append("Invalid provider allowlist or AI_AGENT_POLICIES.")
    if "chat" in plan:
        provider = option("AI_CHAT_PROVIDER", "chat.default")
        if provider != "chat.default":
            if "provider_" + provider not in plan:
                errors.append("AI_CHAT_PROVIDER requires its provider addon in AI_ADDONS.")
        else:
            url = option("AI_CHAT_PROVIDER_URL", settings.provider_url)
            if not url:
                warnings.append("Chat needs AI_PROVIDER_URL or AI_CHAT_PROVIDER_URL.")
            elif not option("AI_CHAT_PROVIDER_MODEL", settings.provider_model):
                warnings.append("Check the chat model in ceca.conf or workspace settings.")
            if url:
                _check_endpoint(url, "AI_CHAT_PROVIDER_URL", errors, warnings)
    if "knowledge" in plan:
        hybrid = settings.retrieval_mode == "qdrant" and bool(settings.qdrant_url)
        result["retrieval"] = "qdrant + lexical" if hybrid else "lexical"
        if hybrid:
            result["embedding_dimensions"] = settings.embedding_dimensions
            result["vector_fallback"] = settings.vector_fallback
            url = option("AI_EMBEDDING_PROVIDER_URL", "http://127.0.0.1:11434/v1")
            if not option("AI_EMBEDDING_PROVIDER_URL") and option("AI_KNOWLEDGE_PROVIDER_URL"):
                url = option("AI_KNOWLEDGE_PROVIDER_URL")
            _check_endpoint(url, "AI_EMBEDDING_PROVIDER_URL", errors, warnings)
            _check_endpoint(settings.qdrant_url, "AI_QDRANT_URL", errors, warnings)
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,180}",
                                settings.qdrant_collection + "_knowledge_" + "0" * 16):
                errors.append("Invalid AI_QDRANT_COLLECTION for the knowledge index.")
        elif settings.retrieval_mode == "qdrant":
            warnings.append("Qdrant selected but both endpoint and embedding model are empty.")
    return result


def _check_endpoint(url, key, errors, warnings):
    try:
        check_url(url, loopback_only=key != "AI_QDRANT_URL")
        parsed = urlsplit(url)
        if not parsed.hostname or parsed.port == 0:
            raise ValueError
    except ValueError:
        errors.append(f"Invalid {key}.")
        return
    if option("CECA_CONTAINER") == "1" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        warnings.append(f"{key} points to the API container itself.")


def report(machine):
    data = inspect_config()
    data["ok"] = not data["errors"]
    if machine:
        print(json.dumps(data, ensure_ascii=False))
    else:
        print("Offline configuration only. Database and provider availability are unknown.")
        if "configured_plan" in data:
            print(f"CECA {__version__}, external roots: {data['external_roots']}")
            print("AI_ADDONS  " + (", ".join(data["configured_plan"]) or "(empty)"))
        if data.get("overrides"):
            print("Environment overrides  " + ", ".join(data["overrides"]))
        if "retrieval" in data:
            print("Retrieval  " + data["retrieval"])
        if "embedding_dimensions" in data:
            print("Embedding dimensions  " + str(data["embedding_dimensions"]))
            print("Lexical fallback  " + str(data["vector_fallback"]))
        for level in ("warnings", "errors"):
            for message in data[level]:
                print(f"[{level[:-1]}] {message}")
        print("OK" if data["ok"] else "FAILED")
    if not data["ok"]:
        raise SystemExit(1)
