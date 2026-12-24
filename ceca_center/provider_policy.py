"""Instance-wide provider restrictions shared by preflight and the AI catalog."""
from dataclasses import dataclass
import json
from urllib.parse import urlsplit

from .config import option
from .models.schemas import ServiceError


def _allowed(key, *, urls=False):
    raw = option(key)
    if raw is None:
        return None
    items = {item.strip() for item in raw.split(",")}
    if "" in items or "*" in items:
        raise ValueError(f"Invalid {key}")
    if urls:
        for item in items:
            p = urlsplit(item)
            if (p.scheme not in ("http", "https") or not p.hostname or p.username is not None
                    or p.password is not None or p.query or p.fragment):
                raise ValueError(f"Invalid {key}")
        items = {item.rstrip("/") for item in items}
    return frozenset(items)


@dataclass(frozen=True)
class ProviderPolicy:
    providers: frozenset | None
    models: frozenset | None
    chat_urls: frozenset | None
    embedding_urls: frozenset | None

    @classmethod
    def read(cls):
        providers = _allowed("AI_ALLOWED_PROVIDERS")
        embedding = _allowed("AI_ALLOWED_EMBEDDING_URLS", urls=True)
        return cls(providers, _allowed("AI_ALLOWED_CHAT_MODELS"),
                   _allowed("AI_ALLOWED_CHAT_URLS", urls=True),
                   frozenset() if providers is not None and embedding is None else embedding)

    def check(self, name, *, model=None, url=None):
        if self.providers is not None and name not in self.providers:
            raise ServiceError(403, "provider_forbidden")
        if self.models is not None and model is not None and model not in self.models:
            raise ServiceError(403, "provider_model_forbidden")
        if self.chat_urls is not None and url is not None and url.rstrip("/") not in self.chat_urls:
            raise ServiceError(403, "provider_url_forbidden")

    def check_embedding(self, url):
        if self.embedding_urls is not None and url.rstrip("/") not in self.embedding_urls:
            raise ServiceError(403, "embedding_url_forbidden")

    def validate(self, plan, settings):
        providers = {name.removeprefix("provider_") for name in plan if name.startswith("provider_")}
        if "chat" in plan:
            providers.add(option("AI_CHAT_PROVIDER", "chat.default"))
        policies = json.loads(option("AI_AGENT_POLICIES", "{}"))
        if not isinstance(policies, dict):
            raise ValueError("Invalid AI_AGENT_POLICIES")
        for policy in policies.values():
            if not isinstance(policy, dict) or not isinstance(policy.get("providers", []), list):
                raise ValueError("Invalid AI_AGENT_POLICIES")
            providers.update(policy.get("providers", []))
        for name in providers:
            if not isinstance(name, str) or not name:
                raise ValueError("Invalid provider name")
            if name == "chat.default":
                url = option("AI_CHAT_PROVIDER_URL", settings.provider_url)
                model = option("AI_CHAT_PROVIDER_MODEL", settings.provider_model)
                namespace = "CHAT"
            else:
                prefix = f"AI_{name.upper()}_"
                url, model = option(prefix + "URL", ""), option(prefix + "MODEL", "")
                namespace = "PROVIDER_" + name.upper()
            model = option(f"AI_PARAM_{namespace}__MODEL", model)
            # An endpoint allowlist requires explicit configuration, including named adapters.
            self.check(name, url=url, model=model or None)
        if ("knowledge" in plan and settings.retrieval_mode == "qdrant" and settings.qdrant_url):
            url = (option("AI_EMBEDDING_PROVIDER_URL") or option("AI_KNOWLEDGE_PROVIDER_URL")
                   or "http://127.0.0.1:11434/v1")
            self.check_embedding(url)
