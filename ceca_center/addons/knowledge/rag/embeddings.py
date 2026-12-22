import math

from ceca_center.models.schemas import ServiceError


def embed(engine, texts, seconds):
    settings = engine.settings
    if not settings.embedding_model:
        raise ServiceError(503, "embedding_not_configured")
    if (
        not texts
        or len(texts) > 32
        or any(not isinstance(t, str) or len(t.encode()) > 8192 for t in texts)
    ):
        raise ServiceError(422, "embedding_input_limit")
    if hasattr(engine, "embed"):
        vectors = engine.embed(texts, seconds)
        if len(vectors) != len(texts) or any(
            len(v) != settings.embedding_dimensions
            or any(not isinstance(x, (int, float)) or not math.isfinite(x) for x in v)
            for v in vectors
        ):
            raise ServiceError(503, "embedding_invalid")
        return vectors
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
