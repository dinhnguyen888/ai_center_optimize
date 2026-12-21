import os
import re
import shutil
import time
import unicodedata
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from ai_center.auth import require
from ai_center.models.schemas import ServiceError, reference_time

STOPWORDS = {
    "how",
    "many",
    "what",
    "which",
    "is",
    "are",
    "the",
    "a",
    "an",
    "of",
    "for",
    "in",
    "to",
    "does",
    "do",
    "can",
    "please",
    "according",
    "have",
    "days",
    "day",
    "bao",
    "nhieu",
    "ngay",
    "la",
    "cua",
    "theo",
    "cho",
    "o",
    "co",
    "nao",
    "hay",
    "vui",
    "long",
    "va",
    "tai",
    "lieu",
    "duoc",
    "so",
}


def folded(value):
    return "".join(
        c
        for c in unicodedata.normalize("NFD", value.lower())
        if unicodedata.category(c) != "Mn"
    ).replace("đ", "d")


class Documents:
    def __init__(self, store, uploads, engine):
        self.store, self.uploads, self.engine = store, uploads, engine
        self.path = store.settings.data_dir / "corpus"
        self.path.mkdir(mode=0o700, exist_ok=True)
        with store.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS knowledge_documents (
                    document_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    current_version_id TEXT REFERENCES document_versions(version_id),
                    status TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS document_versions (
                    version_id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL
                        REFERENCES knowledge_documents(document_id),
                    checksum TEXT NOT NULL,
                    managed_path TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    ingestion_state TEXT NOT NULL,
                    page_count INTEGER NOT NULL,
                    failure_code TEXT
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    chunk_id TEXT PRIMARY KEY,
                    version_id TEXT NOT NULL REFERENCES document_versions(version_id),
                    page_or_section TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    fts_rowid INTEGER NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS access_grants (
                    document_id TEXT NOT NULL
                        REFERENCES knowledge_documents(document_id),
                    tenant_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    role_id TEXT NOT NULL,
                    UNIQUE(document_id,tenant_id,company_id,role_id)
                );
            """)
            db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts "
                "USING fts5(text,tokenize='unicode61 remove_diacritics 2')"
            )
            if db.execute("PRAGMA user_version").fetchone()[0] < 1:
                db.execute("DELETE FROM chunk_fts")
                for chunk in db.execute("SELECT fts_rowid,text FROM chunks"):
                    db.execute(
                        "INSERT INTO chunk_fts(rowid,text) VALUES(?,?)",
                        (chunk["fts_rowid"], folded(chunk["text"])),
                    )
                db.execute("PRAGMA user_version=1")

    def validate_grants(self, ctx, grants):
        clean = []
        for grant in grants:
            company, role = grant.get("company_id"), grant.get("role_id")
            if (
                company not in ctx["allowed_company_ids"]
                or not isinstance(role, str)
                or not 0 < len(role) <= 100
            ):
                raise ServiceError(403, "forbidden_grant")
            clean.append({"company_id": company, "role_id": role})
        return clean

    def admin_document(self, ctx, document_id):
        require(ctx, "document_admin")
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM knowledge_documents WHERE document_id=? AND tenant_id=?",
                (document_id, ctx["tenant_id"]),
            ).fetchone()
            companies = {
                r[0]
                for r in db.execute(
                    "SELECT company_id FROM access_grants WHERE document_id=?",
                    (document_id,),
                )
            }
        if (
            not row
            or not companies.issubset(set(ctx["allowed_company_ids"]))
            or (not companies and row["owner"] != ctx["subject_id"])
        ):
            raise ServiceError(404, "not_found")
        return dict(row)

    def ingest_payload(self, ctx, body, document_id=None):
        require(ctx, "document_admin", body["company_id"])
        try:
            reference_time(body["request_id"])
        except ValueError:
            raise ServiceError(422, "invalid_request_id") from None
        upload = self.uploads.get(ctx, body["upload_id"], require_working=False)
        if upload["company_id"] != body["company_id"]:
            raise ServiceError(403, "forbidden")
        if document_id:
            current = self.admin_document(ctx, document_id)
            if current["status"] == "withdrawn":
                raise ServiceError(409, "document_withdrawn")
            if body.get("grants") is not None:
                raise ServiceError(422, "use_access_route")
            title = current["display_name"]
            grants = None
            replace = True
        else:
            title = body.get("title")
            if (
                not isinstance(title, str)
                or not title.strip()
                or len(title) > 200
                or body.get("grants") is None
            ):
                raise ServiceError(422, "title_and_explicit_grants_required")
            grants = self.validate_grants(ctx, body["grants"])
            replace = False
            document_id = str(
                uuid5(
                    NAMESPACE_URL,
                    "\0".join(
                        (ctx["tenant_id"], ctx["subject_id"], body["request_id"])
                    ),
                )
            )
        return {
            "request_id": body["request_id"],
            "kind": "ingest",
            "company_id": body["company_id"],
            "upload_id": upload["upload_id"],
            "upload_content_hash": upload["content_hash"],
            "document_id": document_id,
            "title": title,
            "grants": grants,
            "replace": replace,
        }

    def pages(self, upload):
        if upload["media_type"] != "text/markdown":
            raise ServiceError(415, "markdown_required")
        text = Path(upload["managed_path"]).read_text(encoding="utf-8-sig")
        if not text.strip() or len(text) > 500000:
            raise ServiceError(422, "document_text_limit")
        return [text]

    def ingest(self, job, payload, ctx):
        require(ctx, "document_admin", payload["company_id"])
        upload = self.uploads.get(ctx, payload["upload_id"])
        document_id, version_id = payload["document_id"], job["request_pk"]
        managed = self.path / version_id
        if payload["replace"]:
            self.admin_document(ctx, document_id)
        else:
            self.validate_grants(ctx, payload["grants"])
        with self.store.connect() as db:
            if not payload["replace"]:
                db.execute(
                    "INSERT INTO knowledge_documents VALUES(?,?,?,?,?,?)",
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
                "INSERT INTO document_versions VALUES(?,?,?,?,?,?,?,?,?)",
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
        try:
            texts = self.pages(upload)
            shutil.copyfile(upload["managed_path"], managed)
            managed.chmod(0o600)
            with managed.open("rb") as source:
                os.fsync(source.fileno())
            directory = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
            chunks = []
            for page, text in enumerate(texts, 1):
                heading, current, fence, opening = "", [], None, ""
                blocks = []
                for line in text.splitlines(keepends=True):
                    stripped = line.lstrip()
                    marker = re.match(r"(`{3,}|~{3,})", stripped)
                    if marker and fence is None:
                        if current:
                            blocks.append(heading + "".join(current))
                            current = []
                        fence, opening = marker.group(1)[0], marker.group(1)
                        current.append(line)
                    elif fence is not None:
                        current.append(line)
                        if re.fullmatch(
                            re.escape(fence) + "{" + str(len(opening)) + ",}\\s*",
                            stripped,
                        ):
                            blocks.append(heading + "".join(current))
                            current, fence = [], None
                    elif re.match(r"#{1,6}\s", line):
                        if current:
                            blocks.append(heading + "".join(current))
                            current = []
                        heading = line
                    elif not line.strip():
                        if current:
                            blocks.append(heading + "".join(current))
                            current = []
                    else:
                        current.append(line)
                if fence is not None:
                    raise ServiceError(422, "markdown_unclosed_fence")
                if current:
                    blocks.append(heading + "".join(current))
                if not blocks and heading:
                    blocks.append(heading)
                for sequence, piece in enumerate(blocks):
                    if len(piece.encode()) > 8192:
                        raise ServiceError(422, "markdown_block_limit")
                    chunks.append((page, sequence, piece.strip()))
            if not chunks or len(chunks) > 5000:
                raise ServiceError(422, "document_chunk_limit")
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                previous = db.execute(
                    (
                        "SELECT current_version_id,status FROM "
                        "knowledge_documents WHERE document_id=?"
                    ),
                    (document_id,),
                ).fetchone()
                if previous["status"] == "withdrawn":
                    raise ServiceError(409, "document_withdrawn")
                count = db.execute(
                    (
                        "SELECT COUNT(*) FROM knowledge_documents WHERE "
                        "status='active' AND document_id!=? AND tenant_id=?"
                    ),
                    (document_id, ctx["tenant_id"]),
                ).fetchone()[0]
                pages = db.execute(
                    (
                        "SELECT COALESCE(SUM(v.page_count),0) FROM "
                        "knowledge_documents d JOIN document_versions v ON "
                        "v.version_id=d.current_version_id WHERE "
                        "d.status='active' AND d.document_id!=? AND d.tenant_id=?"
                    ),
                    (document_id, ctx["tenant_id"]),
                ).fetchone()[0]
                document_limit = (
                    self.store.settings.knowledge_document_limit
                    if self.store.settings.profile == "generic"
                    else 50
                )
                page_limit = (
                    self.store.settings.knowledge_page_limit
                    if self.store.settings.profile == "generic"
                    else 250
                )
                if count >= document_limit or pages + len(texts) > page_limit:
                    raise ServiceError(409, "corpus_capacity")
                for page, sequence, text in chunks:
                    rowid = db.execute(
                        "INSERT INTO chunk_fts(text) VALUES(?)", (folded(text),)
                    ).lastrowid
                    db.execute(
                        "INSERT INTO chunks VALUES(?,?,?,?,?,?)",
                        (
                            str(uuid5(UUID(version_id), f"{page}:{sequence}")),
                            version_id,
                            f"page {page}",
                            sequence,
                            text,
                            rowid,
                        ),
                    )
            if self.store.settings.qdrant_url:
                from ai_center.services.rag.vector_store import Vectors

                Vectors(self).index(version_id, ctx["tenant_id"], job["deadline_at"])
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                previous = db.execute(
                    (
                        "SELECT current_version_id,status FROM "
                        "knowledge_documents WHERE document_id=?"
                    ),
                    (document_id,),
                ).fetchone()
                if previous["current_version_id"]:
                    db.execute(
                        (
                            "UPDATE document_versions SET "
                            "ingestion_state='withdrawn' WHERE version_id=?"
                        ),
                        (previous["current_version_id"],),
                    )
                db.execute(
                    (
                        "UPDATE document_versions SET ingestion_state='active' "
                        "WHERE version_id=?"
                    ),
                    (version_id,),
                )
                db.execute(
                    (
                        "UPDATE knowledge_documents SET "
                        "current_version_id=?,status='active' WHERE "
                        "document_id=?"
                    ),
                    (version_id, document_id),
                )
                if not payload["replace"]:
                    for grant in payload["grants"]:
                        db.execute(
                            "INSERT OR IGNORE INTO access_grants VALUES(?,?,?,?)",
                            (
                                document_id,
                                ctx["tenant_id"],
                                grant["company_id"],
                                grant["role_id"],
                            ),
                        )
                self.store.event(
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
            return {
                "document_id": document_id,
                "version_id": version_id,
                "citation": {
                    "document_id": document_id,
                    "version_id": version_id,
                    "location": "page 1",
                },
            }
        except BaseException as error:
            managed.unlink(missing_ok=True)
            with self.store.connect() as db:
                db.execute(
                    (
                        "UPDATE document_versions SET "
                        "ingestion_state='failed',failure_code=? WHERE "
                        "version_id=?"
                    ),
                    (
                        error.code
                        if isinstance(error, ServiceError)
                        else "ingestion_failed",
                        version_id,
                    ),
                )
                if not payload["replace"]:
                    db.execute(
                        (
                            "UPDATE knowledge_documents SET status='failed' WHERE "
                            "document_id=?"
                        ),
                        (document_id,),
                    )
            raise

    def set_access(self, ctx, document_id, grants):
        self.admin_document(ctx, document_id)
        grants = self.validate_grants(ctx, grants)
        with self.store.connect() as db:
            db.execute("DELETE FROM access_grants WHERE document_id=?", (document_id,))
            for grant in grants:
                db.execute(
                    "INSERT OR IGNORE INTO access_grants VALUES(?,?,?,?)",
                    (
                        document_id,
                        ctx["tenant_id"],
                        grant["company_id"],
                        grant["role_id"],
                    ),
                )
            self.store.event(
                db,
                dict(
                    ctx,
                    stage="document_access",
                    source_refs=[{"document_id": document_id}],
                ),
                "succeeded",
            )

    def withdraw(self, ctx, document_id):
        self.admin_document(ctx, document_id)
        with self.store.connect() as db:
            db.execute(
                "UPDATE knowledge_documents SET status='withdrawn' WHERE document_id=?",
                (document_id,),
            )
            db.execute(
                (
                    "UPDATE document_versions SET "
                    "ingestion_state='withdrawn' WHERE document_id=?"
                ),
                (document_id,),
            )
            self.store.event(
                db,
                dict(
                    ctx,
                    stage="document_withdrawal",
                    source_refs=[{"document_id": document_id}],
                ),
                "succeeded",
            )

    def retrieve(self, ctx, company, question):
        if company not in ctx["allowed_company_ids"] or not ctx["role_ids"]:
            return []
        lexical = re.sub(
            r"\b(in english|in vietnamese|bang tieng anh|bang tieng viet)\b",
            " ",
            folded(question),
        )
        terms = list(
            dict.fromkeys(
                word for word in re.findall(r"\w+", lexical) if word not in STOPWORDS
            )
        )
        if not terms or (len(terms) > 12 and self.store.settings.profile != "generic"):
            return []
        terms = terms[:12]
        clauses = ['"' + term + '"' for term in terms]
        original = re.findall(r"\w+", lexical)
        for index, word in enumerate(original):
            if (
                word.isdigit()
                and index
                and original[index - 1] not in STOPWORDS
                and not original[index - 1].isdigit()
            ):
                clauses.append('NEAR("' + original[index - 1] + '" "' + word + '", 1)')
        query = (" OR " if self.store.settings.profile == "generic" else " AND ").join(
            clauses
        )
        placeholders = ",".join("?" for _ in ctx["role_ids"])
        sql = f"""SELECT c.*,d.document_id,d.display_name FROM chunk_fts
          JOIN chunks c ON c.fts_rowid=chunk_fts.rowid
          JOIN document_versions v ON v.version_id=c.version_id
          JOIN knowledge_documents d ON d.document_id=v.document_id
          WHERE chunk_fts MATCH ? AND d.tenant_id=? AND d.status='active'
            AND d.current_version_id=v.version_id AND v.ingestion_state='active'
            AND EXISTS(SELECT 1 FROM access_grants g WHERE g.document_id=d.document_id
              AND g.tenant_id=? AND g.company_id=? AND g.role_id IN ({placeholders}))
          ORDER BY bm25(chunk_fts) LIMIT 6"""
        with self.store.connect() as db:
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

    def citations_allowed(self, ctx, company, citations):
        if company not in ctx["allowed_company_ids"] or not ctx["role_ids"]:
            return False
        placeholders = ",".join("?" for _ in ctx["role_ids"])
        with self.store.connect() as db:
            for citation in citations:
                row = db.execute(
                    f"""SELECT 1 FROM knowledge_documents d JOIN document_versions v ON
              v.version_id=d.current_version_id
JOIN chunks c ON c.version_id=v.version_id WHERE d.document_id=? AND v.version_id=?
              AND c.page_or_section=?
                  AND d.tenant_id=? AND d.status='active' AND v.ingestion_state='active'
AND EXISTS(SELECT 1 FROM access_grants g WHERE g.document_id=d.document_id AND
              g.tenant_id=? AND g.company_id=? AND g.role_id IN ({placeholders}))
              LIMIT 1""",
                    (
                        citation["document_id"],
                        citation["version_id"],
                        citation["location"],
                        ctx["tenant_id"],
                        ctx["tenant_id"],
                        company,
                        *ctx["role_ids"],
                    ),
                ).fetchone()
                if not row:
                    return False
        return True

    def cleanup(self):
        with self.store.connect() as db:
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
                    "SELECT fts_rowid FROM chunks WHERE version_id=?",
                    (version["version_id"],),
                ).fetchall():
                    db.execute(
                        "DELETE FROM chunk_fts WHERE rowid=?", (chunk["fts_rowid"],)
                    )
                db.execute(
                    "DELETE FROM chunks WHERE version_id=?", (version["version_id"],)
                )
        for version in retired:
            Path(version["managed_path"]).unlink(missing_ok=True)
