import json
from contextlib import asynccontextmanager

from fastapi import FastAPI

from ceca_center.auth import Registry
from ceca_center.models.store import Store
from ceca_center.services.adapters.inference import Inference
from ceca_center.services.orchestration.audit import Audit
from ceca_center.services.orchestration.execution import Execution
from ceca_center.services.orchestration.streaming import Streams
from ceca_center.services.orchestration.worker import Worker
from ceca_center.services.rag.documents import Documents
from ceca_center.services.rag.uploads import Uploads
from ceca_center.settings import Settings


def create_app(settings=None):
    settings = settings or Settings.from_env()
    store = Store(settings)
    from ceca_center.addons.datasets.schema import migrate
    migrate(store)
    audit = Audit(store)
    registry = Registry(settings.registry)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.store = store
    app.state.audit = audit
    app.state.registry = registry

    app.state.engine = Inference(settings)
    uploads = Uploads(store)
    app.state.uploads = uploads
    documents = Documents(store, uploads, app.state.engine)
    app.state.documents = documents
    streams = Streams()
    execution = Execution(store, audit, registry, app.state.engine, documents, streams)
    from ceca_center.services.adapters.a2a import CodexA2A

    app.state.execution = execution
    a2a = CodexA2A(app)
    execution.a2a = a2a
    app.include_router(a2a.router())
    app.state.streams = streams

    def handle(job, payload, ctx):
        if payload["kind"] == "ingest":
            store.stage(job, "document_ingestion")
            return documents.ingest(job, payload, ctx)
        return execution.run(job, payload, ctx)

    def cleanup_job(job):
        upload_id = json.loads(job["payload"]).get("upload_id")
        if upload_id:
            uploads.consume(upload_id)

    def maintenance():
        uploads.cleanup()
        documents.cleanup()
        execution.samples.cleanup()
        app.state.datasets.cleanup()
        store.cleanup()

    @asynccontextmanager
    async def lifespan(application):
        maintenance()
        worker = Worker(
            store,
            audit,
            registry.resolve,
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

    app.router.lifespan_context = lifespan

    from ceca_center.middleware import install_boundary
    from ceca_center.routes import datasets, docs, health, requests, samples
    from ceca_center.routes import documents as document_routes

    install_boundary(app)
    for routes in (requests, document_routes, samples, datasets, docs, health):
        app.include_router(routes.build_router(app))
    return app
