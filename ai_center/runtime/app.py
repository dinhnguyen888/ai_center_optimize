"""FastAPI composition root. No Odoo, Codex CLI, routing artifact or local model required."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

from ai_center.models.schemas import ServiceError
from ai_center.models.store import Store
from ai_center.routes import datasets, docs, requests
from ai_center.routes import documents as document_routes
from ai_center.runtime import api, boundary, login
from ai_center.runtime.conversations import Conversations
from ai_center.runtime.graph import ChatGraph
from ai_center.runtime.identity import Identity
from ai_center.runtime.provider import Provider
from ai_center.services.orchestration.audit import Audit
from ai_center.services.orchestration.streaming import Streams
from ai_center.services.orchestration.worker import Worker
from ai_center.services.rag.documents import Documents
from ai_center.services.rag.uploads import Uploads
from ai_center.services.tools.training_samples import Samples


def create_app(settings, *, provider=None):
    store = Store(settings)
    identity = Identity(store)
    engine = provider or Provider(settings)
    uploads = Uploads(store)
    documents = Documents(store, uploads, engine)
    conversations = Conversations(store, documents, identity)
    samples = Samples(store)
    audit = Audit(store)
    with store.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS knowledge_provenance(document_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,source TEXT NOT NULL,license TEXT NOT NULL)"
        )

    def maintenance():
        uploads.cleanup()
        documents.cleanup()
        samples.cleanup()
        app.state.datasets.cleanup()
        store.cleanup()
        conversations.cleanup()

    def handle(job, payload, ctx):
        if payload["kind"] != "ingest":
            raise ServiceError(422, "unsupported_generic_job")
        store.stage(job, "document_ingestion")
        return documents.ingest(job, payload, ctx)

    def cleanup_job(job):
        import json

        upload = json.loads(job["payload"]).get("upload_id")
        if upload:
            uploads.consume(upload)

    @asynccontextmanager
    async def lifespan(app):
        maintenance()
        worker = Worker(
            store,
            audit,
            identity.resolve,
            handle,
            maintenance=maintenance,
            cleanup_job=cleanup_job,
        )
        app.state.worker = worker
        if settings.worker_enabled:
            worker.start()
        try:
            yield
        finally:
            if settings.worker_enabled:
                worker.stop()

    app = FastAPI(
        title="AI Center",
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
        "engine": engine,
        "uploads": uploads,
        "documents": documents,
        "conversations": conversations,
        "audit": audit,
        "streams": Streams(),
        "chat_graph": ChatGraph(conversations, documents, engine),
    }.items():
        setattr(app.state, key, value)
    boundary.install(app)
    if settings.google_client_id:
        app.add_middleware(
            SessionMiddleware,
            secret_key=settings.oauth_session_secret,
            session_cookie="ai_center_oauth",
            max_age=600,
            same_site="lax",
            https_only=settings.cookie_secure,
        )
    app.include_router(login.router(app))
    app.include_router(api.router(app))
    # Retain reusable ingestion receipts, document ACLs and reviewed dataset releases.
    # The Odoo invoke endpoint is intentionally not mounted in the generic application.
    receipt_routes = requests.build_router(app)
    receipt_routes.routes[:] = [
        r for r in receipt_routes.routes if r.path != "/api/v1/ai/invoke"
    ]
    app.include_router(receipt_routes)
    for module in (document_routes, datasets, docs):
        app.include_router(module.build_router(app))

    @app.get("/health/live", tags=["Health"])
    def live():
        return {"status": "alive", "profile": "generic"}

    @app.get("/health/ready", tags=["Health"])
    def ready():
        audit.guard()
        with store.connect() as db:
            db.execute("SELECT 1").fetchone()
        if not settings.provider_url or not settings.provider_model:
            raise ServiceError(503, "provider_not_configured")
        return {
            "status": "ready",
            "retrieval": "hybrid" if settings.qdrant_url else "lexical",
            "provider_check": "configured; inference not probed",
        }

    return app
