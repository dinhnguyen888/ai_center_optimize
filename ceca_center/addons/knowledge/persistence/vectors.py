"""Durable vector work. Single CECA worker, resumable after any batch."""
import time


def schedule(db, version, collection):
    if not collection:
        return
    db.execute("""
        INSERT INTO knowledge_vector_work(version_id, collection) VALUES (%s,%s)
        ON CONFLICT(version_id,collection) DO UPDATE SET
        generation=knowledge_vector_work.generation+1, cursor_id='', due=0, attempts=0
    """, (version, collection))


def retire(db, version):
    db.execute("""UPDATE knowledge_vector_work SET obsolete=true, due=0, attempts=0,
                  generation=generation+1 WHERE version_id=%s""", (version,))


def manage(store, ctx, workspace, collection, reindex):
    with store.atomic() as db:
        if reindex:
            db.execute("SELECT pg_advisory_xact_lock(19761201)")
        rows = db.execute("""
            SELECT d.current_version_id AS version_id, w.due, w.attempts
            FROM knowledge_documents d
            LEFT JOIN knowledge_vector_work w ON w.version_id=d.current_version_id
              AND w.collection=%s
            WHERE d.tenant_id=%s AND d.status='active'
              AND EXISTS(SELECT 1 FROM access_grants g WHERE g.document_id=d.document_id
                  AND g.tenant_id=d.tenant_id AND g.company_id=%s)
              AND NOT EXISTS(SELECT 1 FROM access_grants g WHERE g.document_id=d.document_id
                  AND g.tenant_id=d.tenant_id AND NOT (g.company_id=ANY(%s)))
        """, (collection, ctx["tenant_id"], workspace, list(ctx["allowed_company_ids"]))).fetchall()
        if reindex:
            for row in rows:
                schedule(db, row["version_id"], collection)
            store.event(db, dict(ctx, stage="knowledge_reindex"), "succeeded")
            return {"queued": len(rows)}
        return {"documents": len(rows),
                "indexed": sum(r["attempts"] is not None and r["due"] is None for r in rows),
                "pending": sum(r["due"] is not None for r in rows),
                "missing": sum(r["attempts"] is None for r in rows),
                "retrying": sum(bool(r["attempts"]) for r in rows)}


def batch(store, collection, size):
    with store.connect() as db:
        job = db.execute("""
            SELECT w.*, d.tenant_id FROM knowledge_vector_work w
            JOIN document_versions v USING(version_id)
            JOIN knowledge_documents d USING(document_id)
            WHERE w.collection=%s AND w.due <= %s
              AND (w.obsolete OR (d.status='active' AND d.current_version_id=w.version_id))
            ORDER BY w.obsolete DESC,w.due,w.version_id LIMIT 1
        """, (collection,time.time())).fetchone()
        if not job or job["obsolete"]:
            return job, []
        rows = db.execute("""
            SELECT chunk_id, text FROM chunks WHERE version_id=%s AND chunk_id>%s
            ORDER BY chunk_id LIMIT %s
        """, (job["version_id"], job["cursor_id"], size)).fetchall()
        return job, rows


def checkpoint(store, job, *, cursor="", more=False, failed=False):
    # Lost race with reindex or withdrawal? The newer generation owns the next action.
    key = (job["version_id"],job["collection"],job["generation"])
    with store.connect() as db:
        if job["obsolete"] and not failed:
            db.execute("DELETE FROM knowledge_vector_work WHERE version_id=%s AND collection=%s AND generation=%s", key)
            return
        attempts = job["attempts"]+1 if failed else 0
        due = time.time() + min(300, 2 ** min(9, attempts)) if failed else (time.time() if more else None)
        db.execute("""UPDATE knowledge_vector_work SET attempts=%s,due=%s,cursor_id=%s
                      WHERE version_id=%s AND collection=%s AND generation=%s""",
                   (attempts, due, job["cursor_id"] if failed else cursor, *key))


def visible_versions(store, ctx, company):
    with store.connect() as db:
        return [r[0] for r in db.execute("""
            SELECT DISTINCT d.current_version_id FROM knowledge_documents d
            JOIN access_grants g ON g.document_id=d.document_id AND g.tenant_id=d.tenant_id
            WHERE d.tenant_id=%s AND d.status='active' AND g.company_id=%s AND g.role_id=ANY(%s)
        """,(ctx["tenant_id"],company,list(ctx["role_ids"])))]


def authorized_chunks(store, ctx, company, ids):
    if not ids or company not in ctx["allowed_company_ids"]:
        return []
    with store.connect() as db:
        rows = db.execute("""
            SELECT c.*,d.document_id,d.display_name FROM chunks c
            JOIN knowledge_documents d ON d.current_version_id=c.version_id
            JOIN document_versions v ON v.version_id=c.version_id AND v.document_id=d.document_id
            WHERE c.chunk_id=ANY(%s) AND d.tenant_id=%s AND d.status='active'
              AND v.ingestion_state='active' AND EXISTS(
                SELECT 1 FROM access_grants g WHERE g.document_id=d.document_id
                AND g.tenant_id=d.tenant_id AND g.company_id=%s AND g.role_id=ANY(%s))
        """, (ids,ctx["tenant_id"],company,list(ctx["role_ids"])))
        by_id = {row["chunk_id"]: dict(row) for row in rows}
    return [by_id[key] for key in ids if key in by_id]
