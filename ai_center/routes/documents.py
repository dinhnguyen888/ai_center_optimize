"""HTTP routes for documents; heavy work stays in the durable worker."""

from fastapi import Depends, Request
from ai_center.models.schemas import DocumentIngest, DocumentAccess
from ai_center.services.orchestration.worker import check_resources


from fastapi import APIRouter
from .dependencies import context


def build_router(app):
    """Bind routes to one application instance without process-global state."""
    router = APIRouter()
    settings = app.state.settings
    store = app.state.store
    audit = app.state.audit
    documents = app.state.documents

    def enqueue_ingestion(body, ctx, document_id=None):
        """Persist an admin-only internal ingestion receipt with immutable upload identity.

        Body is validated JSON; all source selection and grants remain server-owned.
        Does not index or publish before durable worker execution. Returns identifiers
        only after request/audit commit and atomic upload reservation.
        """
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
        """Queue explicit administrator ingestion; OCR uploads are never implicitly shared.

        body carries a client reference, owned upload, title and explicit grants;
        ctx supplies current server-owned authority. Returns identifiers after
        durable admission. Extraction/publication occurs only in the heavy worker;
        schema, permission, capacity or audit failures prevent acknowledgment."""
        request.state.request_id = body.request_id
        return enqueue_ingestion(body, ctx)

    @router.put("/api/v1/documents/{document_id}/version", status_code=202)
    def replace_document(
        document_id: str, body: DocumentIngest, request: Request, ctx=Depends(context)
    ):
        """Queue a version replacement; old content remains active until full activation.

        document_id selects an administrable tenant/company resource; body supplies
        a new owned upload/reference. Existing grants/title are preserved. Returns
        the durable ingestion reference. Missing scope or failed extraction never
        publishes partial new content; no business operation or model runs here."""
        request.state.request_id = body.request_id
        return enqueue_ingestion(body, ctx, document_id)

    @router.put("/api/v1/documents/{document_id}/access")
    def restrict_document(document_id: str, body: DocumentAccess, ctx=Depends(context)):
        """Apply explicit current grants and audit atomically; future reads recheck them.

        document_id and body select a complete grant replacement within ctx's
        current admin/company scope. Returns updated status; an empty list denies
        content. Required audit failure blocks mutation. No content cache exists,
        and administration does not implicitly grant the caller source visibility."""
        audit.guard()
        documents.set_access(
            ctx, document_id, [grant.model_dump() for grant in body.grants]
        )
        return {"status": "updated"}

    @router.delete("/api/v1/documents/{document_id}")
    def withdraw_document(document_id: str, ctx=Depends(context)):
        """Withdraw local corpus visibility under explicit current administrator authority.

        document_id is tenant/company checked using ctx. Returns withdrawn status
        after the metadata/audit transaction. Retrieval and cached disclosure stop
        immediately; maintenance retires local source files/index rows. Missing
        authority or audit storage fails closed. This makes no Odoo call."""
        audit.guard()
        documents.withdraw(ctx, document_id)
        return {"status": "withdrawn"}

    return router
