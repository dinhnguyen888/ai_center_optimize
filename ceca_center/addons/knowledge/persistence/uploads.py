"""Upload reservation shares the transaction of queue admission."""

import json
import time

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError


def record_upload(store, row, ctx, company):
    with store.connect() as db:
        db.execute(
            """INSERT INTO uploads(upload_id,tenant_id,owner_subject_id,company_id,
                   content_hash,managed_path,media_type,byte_size,page_count,state,expires_at)
               VALUES (%(upload_id)s,%(tenant_id)s,%(owner_subject_id)s,%(company_id)s,
                   %(content_hash)s,%(managed_path)s,%(media_type)s,%(byte_size)s,
                   %(page_count)s,%(state)s,%(expires_at)s)""",
            row,
        )
        store.event(
            db,
            dict(ctx, payload=json.dumps({"company_id": company}), stage="upload"),
            "succeeded",
        )


def owned_upload(store, ctx, upload_id):
    with store.connect() as db:
        row = db.execute(
            ("SELECT * FROM uploads WHERE upload_id=%s AND tenant_id=%s AND owner_subject_id=%s"),
            (upload_id, ctx["tenant_id"], ctx["subject_id"]),
        ).fetchone()
    return row


def reserve(db, ctx, payload):
    require(ctx, "document_admin", payload["company_id"])
    row = db.execute(
        "SELECT * FROM uploads WHERE upload_id=%s AND tenant_id=%s "
        "AND owner_subject_id=%s AND company_id=%s FOR UPDATE",
        (payload["upload_id"], ctx["tenant_id"], ctx["subject_id"], payload["company_id"]),
    ).fetchone()
    if not row:
        raise ServiceError(404, "not_found")
    if row["state"] != "validated" or row["expires_at"] <= time.time():
        raise ServiceError(409, "upload_unavailable")
    db.execute("UPDATE uploads SET state='reserved' WHERE upload_id=%s", (row["upload_id"],))


def consume(store, upload_id):
    with store.connect() as db:
        row = db.execute(
            "SELECT managed_path FROM uploads WHERE upload_id=%s", (upload_id,)
        ).fetchone()
        db.execute("UPDATE uploads SET state='consumed' WHERE upload_id=%s", (upload_id,))
    return row


def expired(store):
    with store.connect() as db:
        rows = db.execute(
            (
                "SELECT upload_id FROM uploads u WHERE state!='consumed'"
                " AND (expires_at<=%s OR EXISTS(SELECT 1 FROM requests r "
                "WHERE (r.payload::jsonb->>'upload_id')=u.upload_id"
                " AND r.state IN "
                "('succeeded','needs_input','denied','failed','timed_out')))"
            ),
            (time.time(),),
        ).fetchall()
    return rows
