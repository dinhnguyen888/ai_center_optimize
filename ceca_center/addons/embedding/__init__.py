"""Embedding is independent of document ingestion and vector storage."""
from hashlib import sha256

from ceca_center.config import option
from .service import embed


def register(app, registry):
    # Accept the original per-knowledge provider override on existing installations.
    namespace = "knowledge" if option("AI_KNOWLEDGE_PROVIDER_URL") and not option("AI_EMBEDDING_PROVIDER_URL") else "embedding"
    settings, engine = registry.service("ai_base.provider")(namespace)
    identity = (settings.provider_url, settings.embedding_model, settings.embedding_dimensions)
    fingerprint = sha256(repr(identity).encode()).hexdigest()[:16]

    def encode(texts, timeout):
        registry.ai.policy.check_embedding(settings.provider_url)
        return embed(engine, texts, timeout, settings)

    registry.provide("embedding.encode", encode)
    registry.provide("embedding.fingerprint", lambda: fingerprint)
