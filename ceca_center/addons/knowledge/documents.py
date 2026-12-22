from fastapi import APIRouter, Depends, Request

from ceca_center.routes.dependencies import context

from .schemas import DocumentAccess, DocumentIngest
from .service import enqueue_ingestion


def build_router(app):
    router = APIRouter()
    audit = app.state.audit
    documents = app.state.documents

    @router.post("/api/v1/documents", status_code=202)
    def ingest_document(body: DocumentIngest, request: Request, ctx=Depends(context)):
        request.state.request_id = body.request_id
        return enqueue_ingestion(documents, audit, body, ctx)

    @router.put("/api/v1/documents/{document_id}/version", status_code=202)
    def replace_document(
        document_id: str, body: DocumentIngest, request: Request, ctx=Depends(context)
    ):
        request.state.request_id = body.request_id
        return enqueue_ingestion(documents, audit, body, ctx, document_id)

    @router.put("/api/v1/documents/{document_id}/access")
    def restrict_document(document_id: str, body: DocumentAccess, ctx=Depends(context)):
        audit.guard()
        documents.set_access(ctx, document_id, [grant.model_dump() for grant in body.grants])
        return {"status": "updated"}

    @router.delete("/api/v1/documents/{document_id}")
    def withdraw_document(document_id: str, ctx=Depends(context)):
        audit.guard()
        documents.withdraw(ctx, document_id)
        return {"status": "withdrawn"}

    return router
