"""FastAPI ingress checks for bounded authenticated AI requests.

The middleware checks service credentials and raw body size before JSON/upload
parsing. Actor delegation, roles, model tokens and owned files remain route-level
checks; a model never controls this security boundary.
"""

from ai_center.models.schemas import ServiceError


def guard(request, settings, registry):
    """Authenticate API ingress and validate Content-Length before body parsing.

    request is Starlette's request; settings/registry are server-owned. Returns the
    registered client context. Raises stable errors on missing/oversized bodies;
    no credentials/content are logged and no model is called.
    """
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
            if request.url.path == "/api/v1/uploads"
            else 65536
        )
        if not 0 <= length <= maximum:
            raise ServiceError(413, "request_size_limit")
    return ctx


from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from ai_center.models.schemas import reference_time
import sqlite3


def install_boundary(app):
    """Attach authentication/body limits and sanitized exception handlers."""
    settings = app.state.settings
    store = app.state.store
    audit = app.state.audit
    registry = app.state.registry

    @app.middleware("http")
    async def ingress_guard(request, call_next):
        """Bound body length and authenticate before multipart/JSON parsing.

        POST/PUT require explicit Content-Length; encrypted private ingress must
        preserve it. Chunked unbounded bodies are rejected. No request body/key is
        logged, and all routing dependencies still refresh context independently.
        """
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
        """Audit a rejected control request without copying its body or credentials.

        request supplies already-verified context; reference is an optional client
        label whose syntax/length is checked before logging. Returns the original
        sanitized error, or audit_unavailable if required persistence fails. An
        admission reference is not a foreign key and never grants object access.
        """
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
        """Return stable request errors after required sanitized rejection audit.

        Records current actor/reference/outcome, never raw body/upstream exception.
        Audit failure becomes 503; capacity/unavailable responses include bounded
        retry guidance. No rejected job is silently accepted or auto-retried.
        """
        error = record_rejection(request, error)
        return JSONResponse(
            status_code=error.status,
            content={
                "request_id": getattr(request.state, "safe_request_id", None),
                "error": {"code": error.code},
            },
            headers={"Retry-After": "5"} if error.status in (429, 503) else {},
        )

    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(OSError)
    async def persistence_error(request, error):
        """Fail closed on local persistence errors without reflecting raw paths/payloads.

        No admission acknowledgment is sent after a failed transaction. A required
        audit write cannot be assumed to work when storage itself failed, so the
        response explicitly reports unavailable rather than inventing an audit row.
        """
        audit.degraded = True
        return JSONResponse(
            status_code=503, content={"error": {"code": "audit_unavailable"}}
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        """Reject malformed schemas with field/type diagnostics, excluding input values.

        The optional syntactically valid client reference is auditable even when
        other fields fail validation. Missing credentials still fail earlier at
        ingress. No model/source lookup occurs on an invalid envelope.
        """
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
