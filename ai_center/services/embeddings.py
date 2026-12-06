"""Configured Ollama embeddings for retrieval-augmented generation.

An embedding maps text to a fixed-size numeric vector. Documents and queries must
use the same configured embedding model/dimension. This optional model is distinct
from Qwen; it is loaded serially and unloaded after each bounded call on this VPS.
"""

import math

from ai_center.models.schemas import ServiceError


def embed(engine, texts, seconds):
    """Embed at most 32 bounded strings through the existing loopback transport.

    engine supplies settings and a deadline-bounded JSON client. Returns finite
    dimension-checked vectors. Missing configuration/invalid output fails rather
    than substituting fake/hash embeddings. Qwen is unloaded before this work.
    """
    settings = engine.settings
    if not settings.embedding_model:
        raise ServiceError(503, "embedding_not_configured")
    if (
        not texts
        or len(texts) > 32
        or any(not isinstance(t, str) or len(t.encode()) > 8192 for t in texts)
    ):
        raise ServiceError(422, "embedding_input_limit")
    engine.unload(seconds=min(seconds, 10))
    value = engine.request(
        "/api/embed",
        {
            "model": settings.embedding_model,
            "input": texts,
            "truncate": False,
            "keep_alive": 0,
            "options": {"num_thread": 2, "num_batch": 32, "num_ctx": 2048},
        },
        timeout=max(0.01, seconds),
    )
    vectors = value.get("embeddings", [])
    if len(vectors) != len(texts) or any(
        len(v) != settings.embedding_dimensions
        or any(not isinstance(x, (float, int)) or not math.isfinite(x) for x in v)
        for v in vectors
    ):
        raise ServiceError(503, "embedding_invalid")
    return vectors
