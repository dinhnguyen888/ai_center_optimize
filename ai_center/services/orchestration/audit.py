import os
import threading
import time
from datetime import datetime, timezone

from ai_center.models.schemas import ServiceError


class Audit:
    def __init__(self, store):
        self.store = store
        self.path = store.settings.data_dir / "audit"
        self.path.mkdir(mode=0o700, exist_ok=True)
        self.lock = threading.RLock()
        self.degraded = False

    def rotate(self, reserve=0):
        settings = self.store.settings
        with self.store.connect() as db:
            pending = db.execute(
                (
                    "SELECT "
                    "COALESCE(SUM(length(CAST(serialized_redacted_event AS "
                    "BLOB))),0) FROM audit_outbox"
                )
            ).fetchone()[0]

        def file_time(path):
            try:
                return (
                    datetime.strptime(path.stem, "audit-%Y%m%d-%H")
                    .replace(tzinfo=timezone.utc)
                    .timestamp()
                )
            except ValueError:
                return path.stat().st_mtime

        files = sorted(self.path.glob("*.jsonl"), key=file_time)
        total = pending + sum(p.stat().st_size for p in files)
        for path in files:
            if (
                file_time(path) < time.time() - settings.audit_days * 86400
                or total + reserve > settings.audit_cap_bytes
            ):
                total -= path.stat().st_size
                path.unlink()
        if total + reserve > settings.audit_cap_bytes:
            raise OSError("audit capacity exhausted")

    def export(self):
        with self.lock:
            self.rotate()
            with self.store.connect() as db:
                rows = db.execute(
                    "SELECT * FROM audit_outbox ORDER BY timestamp LIMIT 100"
                ).fetchall()
            for row in rows:
                data = (row["serialized_redacted_event"] + "\n").encode()
                self.rotate(len(data))
                path = self.path / datetime.now(timezone.utc).strftime(
                    "audit-%Y%m%d-%H.jsonl"
                )
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE audit_outbox SET attempts=attempts+1 WHERE event_id=?",
                        (row["event_id"],),
                    )
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, "ab") as file:
                    file.write(data)
                    file.flush()
                    os.fsync(file.fileno())
                directory = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
                with self.store.connect() as db:
                    db.execute(
                        "DELETE FROM audit_outbox WHERE event_id=?", (row["event_id"],)
                    )

    def guard(self):
        try:
            with self.lock:
                self.export()
                self.rotate(65536)
                fd = os.open(
                    self.path / ".write-probe",
                    os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                    0o600,
                )
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
                (self.path / ".write-probe").unlink()
            self.degraded = False
        except Exception:
            self.degraded = True
            raise ServiceError(503, "audit_unavailable") from None
