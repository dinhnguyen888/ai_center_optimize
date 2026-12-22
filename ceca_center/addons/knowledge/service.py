from datetime import UTC, datetime

from ceca_center.auth import require
from ceca_center.core.orchestration.worker import check_resources

from .persistence.provenance import record_origin


def enqueue(store, ctx, payload, *, origin=None):
    require(ctx, "document_admin", payload["company_id"])
    with store.atomic() as db:
        row = store.admit(ctx, payload, ctx["credential_digest"])
        if origin is not None:
            record_origin(db, payload["document_id"], ctx["tenant_id"], *origin)
        return row


def publish(documents, audit, body, ctx):
    store = documents.store
    require(ctx, "document_admin", body.workspace_id)
    audit.guard()
    check_resources(store.settings)
    # Store source/license alongside the document; never fetch user-supplied URLs.
    reference = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_" + str(body.request_id)
    upload = documents.uploads.create(ctx, body.workspace_id, body.markdown.encode(), "document.md")
    try:
        payload = documents.ingest_payload(
            ctx,
            {
                "request_id": reference,
                "company_id": body.workspace_id,
                "upload_id": upload["upload_id"],
                "title": body.title,
                "grants": [{"company_id": body.workspace_id, "role_id": "service_user"}],
            },
        )
        row = enqueue(store, ctx, payload, origin=(body.source, body.license))
        return {
            "document_id": payload["document_id"],
            "request_id": reference,
            "state": row["state"],
        }
    except BaseException:
        documents.uploads.consume(upload["upload_id"])
        raise


def enqueue_ingestion(documents, audit, body, ctx, document_id=None):
    store = documents.store
    payload = documents.ingest_payload(ctx, body.model_dump(), document_id)
    row = store.replay(ctx, payload)
    if row is None:
        audit.guard()
        check_resources(store.settings)
        row = enqueue(store, ctx, payload)
    return {
        "request_id": row["request_id"],
        "state": row["state"],
        "document_id": payload["document_id"],
    }
