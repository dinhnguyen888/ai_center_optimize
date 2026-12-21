from fastapi import APIRouter, Depends, Request

from ceca_center.models.schemas import DocumentAccess, DocumentIngest
from ceca_center.services.orchestration.worker import check_resources

from .dependencies import context


def build_router(app):
    router = APIRouter()
    settings = app.state.settings
    store = app.state.store
    audit = app.state.audit
    documents = app.state.documents

    def enqueue_ingestion(body, ctx, document_id=None):
        payload = documents.ingest_payload(ctx, body.model_dump(), document_id)
        row = store.replay(ctx, payload)
        if row is None:
            audit.guard()
            check_resources(settings)
            row = store.admit(ctx, payload, ctx["credential_digest"])
        return {
            "request_id": row["request_id"],
            "state": row["state"],
            "document_id": payload["document_id"],
        }

    @router.post("/api/v1/documents", status_code=202)
    def ingest_document(body: DocumentIngest, request: Request, ctx=Depends(context)):
        request.state.request_id = body.request_id
        return enqueue_ingestion(body, ctx)

    @router.put("/api/v1/documents/{document_id}/version", status_code=202)
    def replace_document(
        document_id: str, body: DocumentIngest, request: Request, ctx=Depends(context)
    ):
        request.state.request_id = body.request_id
        return enqueue_ingestion(body, ctx, document_id)

    @router.put("/api/v1/documents/{document_id}/access")
    def restrict_document(document_id: str, body: DocumentAccess, ctx=Depends(context)):
        audit.guard()
        documents.set_access(
            ctx, document_id, [grant.model_dump() for grant in body.grants]
        )
        return {"status": "updated"}

    @router.delete("/api/v1/documents/{document_id}")
    def withdraw_document(document_id: str, ctx=Depends(context)):
        audit.guard()
        documents.withdraw(ctx, document_id)
        return {"status": "withdrawn"}

    return router
