"""Actual body limits, shared rate limits, cookie CSRF and redacted failures."""

import psycopg

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ceca_center.models.schemas import ServiceError


def install(app):
    settings, identity = app.state.settings, app.state.registry

    def failure(error):
        return JSONResponse(
            {"error": {"code": error.code}},
            status_code=error.status,
            headers={
                "Cache-Control": "no-store",
                **({"WWW-Authenticate": "Bearer"} if error.status == 401 else {}),
                **({"Retry-After": "60"} if error.status == 429 else {}),
            },
        )

    @app.middleware("http")
    async def boundary(request, call_next):
        try:
            protected = request.url.path.startswith("/api/")
            if protected or request.url.path.startswith("/auth/"):
                host = request.client.host if request.client else "unknown"
                # Ignore caller-supplied forwarding headers. Configure trusted proxies in Uvicorn.
                await run_in_threadpool(
                    identity.rate, "ip:" + host, settings.api_requests_per_minute * 3
                )
            if protected:
                request.state.context = await run_in_threadpool(
                    identity.request_context, request
                )
                ctx = request.state.context
                await run_in_threadpool(
                    identity.rate,
                    "api:" + ctx["tenant_id"] + ":" + ctx["subject_id"],
                    settings.api_requests_per_minute,
                )
                if request.headers.get("x-ai-actor"):
                    raise ServiceError(403, "legacy_delegation_not_supported")
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                maximum = (
                    settings.max_upload_bytes + 65536
                    if request.url.path
                    in {"/api/v1/uploads", "/api/v1/datasets/imports/validate"}
                    else 65536
                )
                length = request.headers.get("content-length")
                if length and (not length.isdecimal() or int(length) > maximum):
                    raise ServiceError(413, "request_size_limit")
                body = bytearray()
                async for chunk in request.stream():
                    body.extend(chunk)
                    if len(body) > maximum:
                        raise ServiceError(413, "request_size_limit")
                # Starlette's cached request replays _body once and then forwards
                # the original disconnect channel. Do not replace _receive.
                request._body = bytes(body)
            response = await call_next(request)
        except ServiceError as error:
            response = failure(error)
        except (psycopg.Error, OSError):
            response = failure(ServiceError(503, "storage_unavailable"))
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith(("/api/", "/auth/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ServiceError)
    async def service_error(request, error):
        return failure(error)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, error):
        return failure(ServiceError(422, "invalid_request"))

    @app.exception_handler(psycopg.Error)
    @app.exception_handler(OSError)
    async def unavailable(request, error):
        return failure(ServiceError(503, "storage_unavailable"))

    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts.split(",")
    )
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins.split(","),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
        )
