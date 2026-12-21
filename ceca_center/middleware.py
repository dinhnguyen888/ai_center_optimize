import psycopg

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ceca_center.models.schemas import ServiceError, reference_time


def guard(request, settings, registry):
    ctx = registry.authenticate(request.headers.get("authorization"))
    if request.method in ("POST", "PUT"):
        raw = request.headers.get("content-length")
        if raw is None:
            raise ServiceError(411, "content_length_required")
        try:
            length = int(raw)
        except ValueError:
            raise ServiceError(422, "invalid_content_length") from None
        maximum = (
            settings.max_upload_bytes + 65536
            if request.url.path
            in {"/api/v1/uploads", "/api/v1/datasets/imports/validate"}
            else 65536
        )
        if not 0 <= length <= maximum:
            raise ServiceError(413, "request_size_limit")
    return ctx


def install_boundary(app):
    settings = app.state.settings
    store = app.state.store
    audit = app.state.audit
    registry = app.state.registry

    @app.middleware("http")
    async def ingress_guard(request, call_next):
        if request.url.path.startswith("/api/"):
            try:
                request.state.context = guard(request, settings, registry)
            except ServiceError as error:
                error = record_rejection(request, error)
                return JSONResponse(
                    status_code=error.status,
                    content={
                        "request_id": getattr(request.state, "safe_request_id", None),
                        "error": {"code": error.code},
                    },
                )
        return await call_next(request)

    def record_rejection(request, error, reference=None):
        reference = reference or getattr(request.state, "request_id", None)
        try:
            if not isinstance(reference, str) or len(reference) > 60:
                reference = None
            elif reference_time(reference) is None:
                reference = None
        except ValueError:
            reference = None
        request.state.safe_request_id = reference
        if error.code == "audit_unavailable":
            return error
        try:
            audit.guard()
            ctx = getattr(request.state, "context", {})
            with store.connect() as db:
                store.event(
                    db,
                    dict(ctx, request_id=reference, stage="admission"),
                    "denied" if error.status in (401, 403, 404) else "rejected",
                    error.code,
                )
        except Exception:
            return ServiceError(503, "audit_unavailable")
        return error

    @app.exception_handler(ServiceError)
    async def service_error(request, error):
        error = record_rejection(request, error)
        return JSONResponse(
            status_code=error.status,
            content={
                "request_id": getattr(request.state, "safe_request_id", None),
                "error": {"code": error.code},
            },
            headers=(
                {"WWW-Authenticate": 'Basic realm="CECA Center docs"'}
                if error.status == 401
                and request.url.path in {"/docs", "/openapi.json"}
                else {"Retry-After": "5"}
                if error.status in (429, 503)
                else {}
            ),
        )

    @app.exception_handler(psycopg.Error)
    @app.exception_handler(OSError)
    async def persistence_error(request, error):
        audit.degraded = True
        return JSONResponse(
            status_code=503, content={"error": {"code": "audit_unavailable"}}
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        reference = (
            error.body.get("request_id") if isinstance(error.body, dict) else None
        )
        failure = record_rejection(
            request, ServiceError(422, "invalid_request"), reference
        )
        return JSONResponse(
            status_code=failure.status,
            content={
                "request_id": getattr(request.state, "safe_request_id", None),
                "error": {"code": failure.code},
                "fields": [
                    {
                        "field": ".".join(str(v) for v in item["loc"]),
                        "reason": item["type"],
                    }
                    for item in error.errors()
                ],
            },
        )
