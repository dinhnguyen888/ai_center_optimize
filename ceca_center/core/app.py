"""FastAPI composition root. No Odoo, Codex CLI, routing artifact or local model required."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

from ceca_center.models.schemas import ServiceError
from ceca_center.models.store import Store
from ceca_center.routes import docs, common
from ceca_center.core.registry import Registry, resolve
from ceca_center.runtime import boundary, login
from ceca_center.runtime.identity import Identity
from ceca_center.services.orchestration.audit import Audit
from ceca_center.services.orchestration.streaming import Streams
from ceca_center.services.orchestration.worker import Worker


def create_app(settings, *, overrides=None, store=None, selection=None):
    store = store or Store(settings)
    if selection is None:
        from ceca_center.core.lifecycle import selected
        selection = selected(store, settings.addons)
    addons = Registry(resolve(selection))
    addons.overrides.update(overrides or {})
    identity = Identity(store)
    audit = Audit(store)

    def maintenance():
        for cleanup in addons.cleanups:
            cleanup()
        store.cleanup()

    def handle(job, payload, ctx):
        if job["kind"] not in addons.jobs:
            raise ServiceError(422, "unsupported_generic_job")
        handler, _ = addons.jobs[job["kind"]]
        return handler(job, payload, ctx)

    def cleanup_job(job):
        _, cleanup = addons.jobs.get(job["kind"], (None, None))
        if cleanup:
            cleanup(job)

    @asynccontextmanager
    async def run_worker(app):
        maintenance()
        worker = Worker(
            store,
            audit,
            identity.resolve,
            handle,
            maintenance=maintenance,
            cleanup_job=cleanup_job,
            job_roles=addons.job_roles,
            background=addons.background,
        )
        app.state.worker = worker
        if settings.worker_enabled:
            worker.start()
        try:
            yield
        finally:
            if settings.worker_enabled:
                worker.stop()

    @asynccontextmanager
    async def lifespan(app):
        with store.pooled():
            async with addons.running(app), run_worker(app):
                yield

    app = FastAPI(
        title="CECA Center",
        version="0.2.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    for key, value in {
        "settings": settings,
        "store": store,
        "registry": identity,
        "audit": audit,
        "streams": Streams(),
    }.items():
        setattr(app.state, key, value)
    boundary.install(app)
    if settings.google_client_id:
        app.add_middleware(
            SessionMiddleware,
            secret_key=settings.oauth_session_secret,
            session_cookie="ceca_center_oauth",
            max_age=600,
            same_site="lax",
            https_only=settings.cookie_secure,
        )
    app.include_router(login.router(app))
    app.include_router(docs.build_router(app))

    @app.get("/api/v1/me")
    def me(ctx=common.authenticated):
        return {
            "subject_id": ctx["subject_id"],
            "tenant_id": ctx["tenant_id"],
            "role_ids": ctx["role_ids"],
            "workspace_ids": ctx["allowed_company_ids"],
        }

    @app.get("/health/live", tags=["Health"])
    def live():
        return {"status": "alive", "profile": "generic"}

    @app.get("/health/ready", tags=["Health"])
    def ready():
        audit.guard()
        with store.connect() as db:
            db.execute("SELECT 1").fetchone()
        return {"status": "ready", **{k: check() for k, check in addons.health_checks.items()}}

    app.state.addons = addons
    addons.load(app)
    return app
