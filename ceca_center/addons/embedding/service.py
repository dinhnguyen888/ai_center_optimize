import math
from ceca_center.models.schemas import ServiceError


def embed(engine, texts, seconds, settings):
    if not settings.embedding_model or not callable(getattr(engine, "embed", None)):
        raise ServiceError(503, "embedding_not_configured")
    if not texts or len(texts) > 32 or any(
        not isinstance(t, str) or len(t.encode()) > 8192 for t in texts
    ):
        raise ServiceError(422, "embedding_input_limit")
    vectors = engine.embed(texts, seconds)
    if not isinstance(vectors, list) or len(vectors) != len(texts) or any(
        not isinstance(v, (list, tuple)) or len(v) != settings.embedding_dimensions
        or any(type(x) not in (int, float) or not math.isfinite(x) for x in v)
        for v in vectors
    ):
        raise ServiceError(503, "embedding_invalid")
    return vectors
