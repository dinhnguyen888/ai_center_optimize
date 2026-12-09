"""Private HTTP boundary for authenticated, durable AI/OCR jobs.

Inference generates text; optical character recognition (OCR) extracts page text.
Neither grants authority. Liveness checks process availability; readiness is a
separate fail-closed admission gate. Heavy work runs outside HTTP threads.
"""

from fastapi import FastAPI
from ai_center.settings import Settings
from ai_center.models.store import Store
from ai_center.services.orchestration.audit import Audit
from ai_center.models.schemas import ServiceError
from ai_center.auth import Registry
from ai_center.services.orchestration.worker import Worker
from ai_center.services.adapters.inference import Inference
from ai_center.services.rag.uploads import Uploads
from ai_center.services.adapters.ocr import OCR
from ai_center.services.rag.documents import Documents
from contextlib import asynccontextmanager
import json
import time
from ai_center.services.orchestration.streaming import Streams
from ai_center.services.orchestration.execution import Execution


def create_app(settings=None):
    """Build a private service shell with sanitized errors and durable state.

    settings overrides environment values for isolated tests. Returns FastAPI app.
    Creates private SQLite/audit directories but never loads a model. Missing auth
    currently closes user work; dependency failures never expose upstream details.
    """
    settings = settings or Settings.from_env()
    store = Store(settings)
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
    app.state.ocr = OCR(store, uploads, app.state.engine)
    documents = Documents(store, uploads, app.state.ocr, app.state.engine)
    app.state.documents = documents
    streams = Streams()
    execution = Execution(
        store, audit, registry, app.state.engine, app.state.ocr, documents, streams
    )
    app.state.execution = execution
    app.state.streams = streams

    def handle(job, payload, ctx):
        """Execute a permitted original-model job inside the single heavy worker.

        The explicit switch accepts base answers, document questions, OCR and
        administrator-only ingestion; unknown kinds fail closed. It records stage/digest before CPU work and bounds calls by remaining
        deadline. Model text never dispatches an operation or changes permissions.
        """
        if payload["kind"] == "ingest":
            store.stage(job, "document_ingestion")
            return documents.ingest(job, payload, ctx)
        if settings.workflow_enabled:
            return execution.run(job, payload, ctx)
        if payload["kind"] == "document_question":
            store.stage(job, "retrieval")
            return documents.answer(job, payload, ctx)
        if payload["kind"] == "ocr":
            store.stage(job, "ocr")
            try:
                return app.state.ocr.extract(job, payload, ctx)
            finally:
                uploads.consume(payload["upload_id"])
        if payload["kind"] != "answer":
            raise ServiceError(503, "stage_unavailable")
        job["model_digest"] = settings.model_digest
        store.stage(job, "inference")
        return app.state.engine.answer(
            payload["question"], seconds=job["deadline_at"] - time.time()
        )

    def cleanup_job(job):
        """Remove private working upload bytes after any terminal/denied execution.

        Takes server-owned job metadata. Conservative zero-retry recovery does
        not require retaining failed inputs; the durable receipt remains intact.
        """
        upload_id = json.loads(job["payload"]).get("upload_id")
        if upload_id:
            uploads.consume(upload_id)

    def maintenance():
        """Expire private working data/receipts and reconcile retired document versions.

        Uses the configured stores and retention policy; returns nothing. Runs
        minutely outside HTTP handlers. Active corpus data and pending audit intent
        are preserved. Cleanup IO errors degrade the worker rather than being hidden."""
        uploads.cleanup()
        documents.cleanup()
        execution.samples.cleanup()
        store.cleanup()

    @asynccontextmanager
    async def lifespan(application):
        """Start one worker for this app and drain bounded work at shutdown.

        application is the FastAPI lifespan object. Startup reconciles durable
        state under the worker lock without loading models. Shutdown stops new
        claims and waits at most the configured job deadline plus drain allowance.
        Interrupted work is explicitly classified on restart; no write is retried."""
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

    from .middleware import install_boundary
    from .routes import requests, documents as document_routes, samples, health

    install_boundary(app)
    for routes in (requests, document_routes, samples, health):
        app.include_router(routes.build_router(app))
    return app
