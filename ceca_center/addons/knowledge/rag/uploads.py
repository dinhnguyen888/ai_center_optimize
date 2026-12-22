import hashlib
import json
import os
import time
from pathlib import Path
from uuid import uuid4

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError


class Uploads:
    def __init__(self, store):
        self.store = store
        self.settings = store.settings
        self.directory = self.settings.data_dir / "uploads"
        self.directory.mkdir(mode=0o700, exist_ok=True)
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS uploads (
              upload_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,owner_subject_id
              TEXT NOT NULL,
              company_id TEXT NOT NULL,content_hash TEXT NOT NULL,managed_path TEXT
              NOT NULL,
              media_type TEXT NOT NULL,byte_size INTEGER NOT NULL,page_count
              INTEGER NOT NULL,
              state TEXT NOT NULL,expires_at DOUBLE PRECISION NOT NULL);
            """)

    def inspect(self, data, filename, allow_text=False):
        if not data or len(data) > self.settings.max_upload_bytes:
            raise ServiceError(413, "upload_size_limit")
        if not allow_text:
            raise ServiceError(403, "document_admin_required")
        if Path(filename).suffix.lower() != ".md":
            raise ServiceError(415, "markdown_required")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ServiceError(422, "markdown_utf8_required") from None
        if not text.strip() or "\x00" in text:
            raise ServiceError(422, "invalid_markdown")
        return "text/markdown", 1

    def create(self, ctx, company, data, filename):
        require(ctx, "service_user", company)
        media, count = self.inspect(data, filename, "document_admin" in ctx["role_ids"])
        upload_id = str(uuid4())
        path = self.directory / upload_id
        row = dict(
            upload_id=upload_id,
            tenant_id=ctx["tenant_id"],
            owner_subject_id=ctx["subject_id"],
            company_id=company,
            content_hash=hashlib.sha256(data).hexdigest(),
            managed_path=str(path),
            media_type=media,
            byte_size=len(data),
            page_count=count,
            state="validated",
            expires_at=time.time() + 86400,
        )
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            directory = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
            with self.store.connect() as db:
                db.execute(
                    f"INSERT INTO uploads({','.join(row)}) "
                    f"VALUES({','.join('%s' for _ in row)})",
                    tuple(row.values()),
                )
                self.store.event(
                    db,
                    dict(
                        ctx, payload=json.dumps({"company_id": company}), stage="upload"
                    ),
                    "succeeded",
                )
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return row

    def get(self, ctx, upload_id, require_working=True):
        with self.store.connect() as db:
            row = db.execute(
                (
                    "SELECT * FROM uploads WHERE upload_id=%s AND tenant_id=%s"
                    " AND owner_subject_id=%s"
                ),
                (upload_id, ctx["tenant_id"], ctx["subject_id"]),
            ).fetchone()
        if not row or row["company_id"] not in ctx["allowed_company_ids"]:
            raise ServiceError(404, "not_found")
        if require_working and (
            row["expires_at"] <= time.time()
            or row["state"] == "consumed"
            or not Path(row["managed_path"]).is_file()
        ):
            raise ServiceError(410, "upload_expired")
        return dict(row)

    def reserve(self, db, ctx, payload):
        """Reserve exactly once in the queue admission transaction.

        Specialized repository SQL keeps legacy tables and row policies together.
        The row lock also protects callers outside the queue's advisory lock.
        """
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

    def consume(self, upload_id):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT managed_path FROM uploads WHERE upload_id=%s", (upload_id,)
            ).fetchone()
            if row:
                Path(row["managed_path"]).unlink(missing_ok=True)
            db.execute(
                "UPDATE uploads SET state='consumed' WHERE upload_id=%s", (upload_id,)
            )

    def cleanup(self):
        with self.store.connect() as db:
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
        for row in rows:
            self.consume(row["upload_id"])
        for path in self.directory.iterdir():
            if path.is_file() and path.stat().st_mtime < time.time() - 86400:
                path.unlink(missing_ok=True)
