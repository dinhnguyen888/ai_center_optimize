"""The legacy primary key is the document ID. Never overwrite an existing origin."""

from ceca_center.models.schemas import ServiceError


def record_origin(db, document_id, tenant, source, license):
    row = db.execute(
        "INSERT INTO knowledge_provenance(document_id,tenant_id,source,license) "
        "VALUES(%s,%s,%s,%s) ON CONFLICT(document_id) DO NOTHING RETURNING document_id",
        (document_id, tenant, source, license),
    ).fetchone()
    if row is None:
        existing = db.execute(
            "SELECT 1 FROM knowledge_provenance WHERE document_id=%s AND tenant_id=%s "
            "AND source=%s AND license=%s",
            (document_id, tenant, source, license),
        ).fetchone()
        if not existing:
            raise ServiceError(409, "origin_conflict")
