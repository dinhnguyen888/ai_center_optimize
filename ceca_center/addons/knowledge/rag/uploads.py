import hashlib
import os
import time
from pathlib import Path
from uuid import uuid4

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError

from ..persistence import schema
from ..persistence import uploads as queries


class Uploads:
    def __init__(self, store):
        self.store = store
        self.settings = store.settings
        self.directory = self.settings.data_dir / "uploads"
        self.directory.mkdir(mode=0o700, exist_ok=True)
        schema.uploads(store)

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
            queries.record_upload(self.store, row, ctx, company)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return row

    def get(self, ctx, upload_id, require_working=True):
        row = queries.owned_upload(self.store, ctx, upload_id)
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
        queries.reserve(db, ctx, payload)

    def consume(self, upload_id):
        row = queries.consume(self.store, upload_id)
        if row:
            Path(row["managed_path"]).unlink(missing_ok=True)

    def cleanup(self):
        rows = queries.expired(self.store)
        for row in rows:
            self.consume(row["upload_id"])
        for path in self.directory.iterdir():
            if path.is_file() and path.stat().st_mtime < time.time() - 86400:
                path.unlink(missing_ok=True)
