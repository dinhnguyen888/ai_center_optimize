"""Document lifecycle, locks and full-text retrieval on the legacy tables."""

import time
from uuid import UUID, uuid5

from ceca_center.models.schemas import ServiceError
from . import vectors


def admin_scope(store, ctx, document_id):
    with store.connect() as db:
        row = db.execute(
            "SELECT * FROM knowledge_documents WHERE document_id=%s AND tenant_id=%s",
            (document_id, ctx["tenant_id"]),
        ).fetchone()
        companies = {
            r[0]
            for r in db.execute(
                "SELECT company_id FROM access_grants WHERE document_id=%s",
                (document_id,),
            )
        }
    return row, companies


def stage_version(store, ctx, payload, document_id, version_id, managed, upload):
    with store.connect() as db:
        if not payload["replace"]:
            db.execute(
                "INSERT INTO knowledge_documents VALUES(%s,%s,%s,%s,%s,%s)",
                (
                    document_id,
                    ctx["tenant_id"],
                    ctx["subject_id"],
                    payload["title"],
                    None,
                    "staged",
                ),
            )
        db.execute(
            "INSERT INTO document_versions VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                version_id,
                document_id,
                upload["content_hash"],
                str(managed),
                upload["media_type"],
                time.time(),
                "indexing",
                upload["page_count"],
                None,
            ),
        )


def index_chunks(store, ctx, document_id, version_id, chunks, page_count, normalize):
    with store.connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(19761201)")
        previous = db.execute(
            ("SELECT current_version_id,status FROM knowledge_documents WHERE document_id=%s"),
            (document_id,),
        ).fetchone()
        if previous["status"] == "withdrawn":
            raise ServiceError(409, "document_withdrawn")
        count = db.execute(
            (
                "SELECT COUNT(*) FROM knowledge_documents WHERE "
                "status='active' AND document_id!=%s AND tenant_id=%s"
            ),
            (document_id, ctx["tenant_id"]),
        ).fetchone()[0]
        pages = db.execute(
            (
                "SELECT COALESCE(SUM(v.page_count),0) FROM "
                "knowledge_documents d JOIN document_versions v ON "
                "v.version_id=d.current_version_id WHERE "
                "d.status='active' AND d.document_id!=%s AND d.tenant_id=%s"
            ),
            (document_id, ctx["tenant_id"]),
        ).fetchone()[0]
        document_limit = store.settings.knowledge_document_limit
        page_limit = store.settings.knowledge_page_limit
        if count >= document_limit or pages + page_count > page_limit:
            raise ServiceError(409, "corpus_capacity")
        for page, sequence, text in chunks:
            rowid = db.execute(
                "INSERT INTO chunk_fts(text) VALUES(%s) RETURNING rowid", (normalize(text),)
            ).fetchone()[0]
            db.execute(
                "INSERT INTO chunks VALUES(%s,%s,%s,%s,%s,%s)",
                (
                    str(uuid5(UUID(version_id), f"{page}:{sequence}")),
                    version_id,
                    f"page {page}",
                    sequence,
                    text,
                    rowid,
                ),
            )


def activate(store, ctx, payload, document_id, version_id, job, collection):
    with store.connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(19761201)")
        previous = db.execute(
            ("SELECT current_version_id,status FROM knowledge_documents WHERE document_id=%s"),
            (document_id,),
        ).fetchone()
        if previous["status"] == "withdrawn":
            raise ServiceError(409, "document_withdrawn")
        vectors.schedule(db,version_id,collection)
        if previous["current_version_id"]:
            vectors.retire(db,previous["current_version_id"])
            db.execute(
                ("UPDATE document_versions SET ingestion_state='withdrawn' WHERE version_id=%s"),
                (previous["current_version_id"],),
            )
        db.execute(
            ("UPDATE document_versions SET ingestion_state='active' WHERE version_id=%s"),
            (version_id,),
        )
        db.execute(
            (
                "UPDATE knowledge_documents SET "
                "current_version_id=%s,status='active' WHERE "
                "document_id=%s"
            ),
            (version_id, document_id),
        )
        if not payload["replace"]:
            for grant in payload["grants"]:
                db.execute(
                    "INSERT INTO access_grants VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    (
                        document_id,
                        ctx["tenant_id"],
                        grant["company_id"],
                        grant["role_id"],
                    ),
                )
        store.event(
            db,
            dict(
                job,
                stage="document_activation",
                source_refs=[
                    {
                        "document_id": document_id,
                        "version_id": version_id,
                        "location": "page 1",
                    }
                ],
            ),
            "succeeded",
        )


def fail_version(store, payload, document_id, version_id, error):
    with store.connect() as db:
        db.execute(
            (
                "UPDATE document_versions SET "
                "ingestion_state='failed',failure_code=%s WHERE "
                "version_id=%s"
            ),
            (
                error.code if isinstance(error, ServiceError) else "ingestion_failed",
                version_id,
            ),
        )
        if not payload["replace"]:
            db.execute(
                ("UPDATE knowledge_documents SET status='failed' WHERE document_id=%s"),
                (document_id,),
            )


def replace_grants(store, ctx, document_id, grants):
    with store.connect() as db:
        db.execute("DELETE FROM access_grants WHERE document_id=%s", (document_id,))
        for grant in grants:
            db.execute(
                "INSERT INTO access_grants VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (
                    document_id,
                    ctx["tenant_id"],
                    grant["company_id"],
                    grant["role_id"],
                ),
            )
        store.event(
            db,
            dict(
                ctx,
                stage="document_access",
                source_refs=[{"document_id": document_id}],
            ),
            "succeeded",
        )


def withdraw(store, ctx, document_id):
    with store.connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(19761201)")
        row = db.execute("SELECT current_version_id FROM knowledge_documents WHERE document_id=%s AND tenant_id=%s FOR UPDATE",
                         (document_id,ctx["tenant_id"])).fetchone()
        if not row:
            raise ServiceError(404,"not_found")
        vectors.retire(db,row[0])
        db.execute(
            "UPDATE knowledge_documents SET status='withdrawn' WHERE document_id=%s",
            (document_id,),
        )
        db.execute(
            ("UPDATE document_versions SET ingestion_state='withdrawn' WHERE document_id=%s"),
            (document_id,),
        )
        store.event(
            db,
            dict(
                ctx,
                stage="document_withdrawal",
                source_refs=[{"document_id": document_id}],
            ),
            "succeeded",
        )


def lexical(store, ctx, company, query):
    placeholders = ",".join("%s" for _ in ctx["role_ids"])
    sql = f"""SELECT c.*,d.document_id,d.display_name FROM chunk_fts
      JOIN chunks c ON c.fts_rowid=chunk_fts.rowid
      JOIN document_versions v ON v.version_id=c.version_id
      JOIN knowledge_documents d ON d.document_id=v.document_id
      CROSS JOIN to_tsquery('simple', %s) AS q
      WHERE chunk_fts.terms @@ q AND d.tenant_id=%s AND d.status='active'
        AND d.current_version_id=v.version_id AND v.ingestion_state='active'
        AND EXISTS(SELECT 1 FROM access_grants g WHERE g.document_id=d.document_id
          AND g.tenant_id=%s AND g.company_id=%s AND g.role_id IN ({placeholders}))
      ORDER BY ts_rank(chunk_fts.terms, q) DESC, chunk_fts.rowid LIMIT 24"""
    with store.connect() as db:
        return [
            dict(row)
            for row in db.execute(
                sql,
                (
                    query,
                    ctx["tenant_id"],
                    ctx["tenant_id"],
                    company,
                    *ctx["role_ids"],
                ),
            )
        ]


def citations_allowed(store, ctx, company, citations):
    """Check current and inherited sources in one snapshot per streamed delta."""
    if not citations:
        return True
    with store.connect() as db:
        return db.execute(
            """SELECT NOT EXISTS (
                SELECT 1 FROM unnest(%s::text[], %s::text[], %s::text[])
                    AS ref(doc, version, location)
                WHERE NOT EXISTS (
                    SELECT 1 FROM knowledge_documents d
                    JOIN document_versions v ON v.version_id=d.current_version_id
                        AND v.document_id=d.document_id
                    JOIN chunks c ON c.version_id=v.version_id
                    JOIN access_grants g ON g.document_id=d.document_id AND g.tenant_id=d.tenant_id
                    WHERE d.document_id=ref.doc AND v.version_id=ref.version
                        AND c.page_or_section=ref.location
                        AND d.tenant_id=%s AND d.status='active' AND v.ingestion_state='active'
                        AND g.company_id=%s AND g.role_id=ANY(%s)
                )
            )""",
            ([s["document_id"] for s in citations], [s["version_id"] for s in citations],
             [s["location"] for s in citations], ctx["tenant_id"], company, list(ctx["role_ids"])),
        ).fetchone()[0]


def retire_versions(store):
    with store.connect() as db:
        db.execute(
            "UPDATE document_versions SET "
            "ingestion_state='failed',failure_code='ingestion_interrupted'"
            " WHERE ingestion_state='indexing' AND EXISTS(SELECT 1 "
            "FROM requests r WHERE r.request_pk=version_id AND "
            "r.state IN ('failed','denied','timed_out'))"
        )
        db.execute(
            "UPDATE knowledge_documents SET status='failed' WHERE "
            "current_version_id IS NULL AND status='staged' AND "
            "EXISTS(SELECT 1 FROM document_versions v WHERE "
            "v.document_id=knowledge_documents.document_id AND "
            "v.ingestion_state='failed')"
        )
        retired = db.execute(
            "SELECT version_id,managed_path FROM document_versions "
            "WHERE ingestion_state IN ('failed','withdrawn')"
        ).fetchall()
        for version in retired:
            for chunk in db.execute(
                "SELECT fts_rowid FROM chunks WHERE version_id=%s",
                (version["version_id"],),
            ).fetchall():
                db.execute("DELETE FROM chunk_fts WHERE rowid=%s", (chunk["fts_rowid"],))
            db.execute("DELETE FROM chunks WHERE version_id=%s", (version["version_id"],))
    return retired
