import json

from . import documents as document_routes
from . import requests, routes
from .models import Document, RequestSource
from .persistence.schema import initialize
from .rag.documents import Documents
from .rag.uploads import Uploads
from .rag.retrieval import Retrieval
from .schemas import Query


def register(app, registry):
    store = app.state.store
    initialize(store)
    uploads = Uploads(store)
    settings = store.settings
    collection = None
    fingerprint = None
    if settings.retrieval_mode == "qdrant" and settings.qdrant_url:
        fingerprint = registry.service("embedding.fingerprint")()
        collection = registry.service("vector_qdrant.collection")(
            "knowledge", settings.embedding_dimensions, fingerprint
        )
    retrieval = Retrieval(store, registry.service("embedding.encode"), collection)
    registry.health_checks["retrieval"] = retrieval.health
    registry.provide("knowledge.vectors",retrieval.manage)
    if collection:
        registry.background.append(retrieval.tick)
    documents = Documents(store, uploads, retrieval)
    app.state.uploads = uploads
    app.state.documents = documents
    registry.model(RequestSource)
    registry.provide("knowledge.citations_allowed", documents.citations_allowed)

    def retrieve(env, args):
        return documents.retrieve(env.current(), env.workspace, args.question)

    def search(env, args):
        if collection:
            registry.ai.evaluations.observe(embedding=fingerprint)
        return retrieval.search(env, args.question, retrieve(env,args))

    registry.ai.add("rag", "knowledge.lexical", Query, lambda env,args: retrieve(env,args)[:6], role="service_user")
    registry.ai.add("rag", "knowledge.search", Query, search, role="service_user")
    registry.cleanups.extend([uploads.cleanup, documents.cleanup])

    def ingest(job, payload, ctx):
        store.stage(job, "document_ingestion")
        return documents.ingest(job, payload, ctx)

    def consume(job):
        upload_id = json.loads(job["payload"]).get("upload_id")
        if upload_id:
            uploads.consume(upload_id)

    registry.job(
        "ingest",
        ingest,
        consume,
        role="document_admin",
        admit=uploads.reserve,
        receipt_fields=("company_id", "kind", "upload_id"),
    )
    registry.model(Document)
    app.include_router(requests.build_router(app))
    app.include_router(document_routes.build_router(app))
    app.include_router(routes.build_router(app, registry))
