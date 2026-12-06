"""Bounded redacted AI audit export with a durable transactional outbox.

An outbox preserves events until export succeeds. Events append to bounded hourly JSONL files before their database
copy is removed. Crash replay may repeat an event ID; operators deduplicate by that
ID, without an unbounded database copy. Only server-owned metadata is exported; prompts/OCR text stay private.


Optical character recognition (OCR) extracts printed text from page images.
"""
import os
import threading
import time
from datetime import datetime, timezone
from ai_center.models.schemas import ServiceError


class Audit:
    """Export/rotate required audit records; fail closed on persistence errors."""
    def __init__(self,store):
        """Bind durable audit state and its private export directory without reading payloads.

        store supplies retention/cap settings. Creates a 0700 directory and an
        in-process exporter lock, returning this coordinator only. IO errors abort
        initialization; no model is loaded and no missing event is silently waived."""
        self.store=store
        self.path=store.settings.data_dir/'audit'
        self.path.mkdir(mode=0o700,exist_ok=True)
        self.lock=threading.RLock()
        self.degraded=False

    def rotate(self, reserve=0):
        """Remove oldest exported files to meet age/combined-byte bounds.

        reserve counts a pending export. Pending database events are never deleted.
        Raises if unexported events alone exceed capacity; no silent audit loss.
        """
        settings=self.store.settings
        with self.store.connect() as db:
            pending=db.execute('SELECT COALESCE(SUM(length(CAST(serialized_redacted_event AS BLOB))),0) FROM audit_outbox').fetchone()[0]
        def file_time(path):
            """Determine an export segment's retention order without reading event contents.

            path is an operator-private JSONL export. Current hourly names encode
            their UTC start; legacy per-event files use modification time. Returns
            seconds for age/oldest-first rotation so upgrades preserve valid old
            audit history rather than treating filenames as parse failures."""
            try:return datetime.strptime(path.stem,'audit-%Y%m%d-%H').replace(tzinfo=timezone.utc).timestamp()
            except ValueError:return path.stat().st_mtime
        files=sorted(self.path.glob('*.jsonl'),key=file_time)
        total=pending+sum(p.stat().st_size for p in files)
        for path in files:
            if file_time(path)<time.time()-settings.audit_days*86400 or total+reserve>settings.audit_cap_bytes:
                total-=path.stat().st_size
                path.unlink()
        if total+reserve>settings.audit_cap_bytes:raise OSError('audit capacity exhausted')

    def export(self):
        """Atomically export pending allowlisted events and remove duplicate DB copies.

        Uses append/fsync and directory fsync before deleting an outbox row. A
        crash between these steps may repeat an event ID; audit consumers dedupe
        that ID. Hourly files keep directory overhead bounded. No private payload
        copies or unbounded retry loop occur here.
        """
        with self.lock:
            self.rotate()
            with self.store.connect() as db:
                rows=db.execute('SELECT * FROM audit_outbox ORDER BY timestamp LIMIT 100').fetchall()
            for row in rows:
                data=(row['serialized_redacted_event']+'\n').encode()
                self.rotate(len(data))
                path=self.path/datetime.now(timezone.utc).strftime('audit-%Y%m%d-%H.jsonl')
                with self.store.connect() as db:
                    db.execute('UPDATE audit_outbox SET attempts=attempts+1 WHERE event_id=?',(row['event_id'],))
                fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
                with os.fdopen(fd,'ab') as file:
                    file.write(data);file.flush();os.fsync(file.fileno())
                directory=os.open(self.path,os.O_RDONLY|os.O_DIRECTORY)
                try:os.fsync(directory)
                finally:os.close(directory)
                with self.store.connect() as db:
                    db.execute('DELETE FROM audit_outbox WHERE event_id=?',(row['event_id'],))

    def guard(self):
        """Probe required export before new work; expose a sanitized 503 on failure.

        Never accepts a mutation when pending events cannot be exported. A bounded
        reserve covers the next small redacted event; existing work can still reach
        a durable terminal state. No raw exception text reaches clients.
        """
        try:
            with self.lock:
                self.export();self.rotate(65536)
                fd=os.open(self.path/'.write-probe',os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
                try:os.fsync(fd)
                finally:os.close(fd)
                (self.path/'.write-probe').unlink()
            self.degraded=False
        except Exception:
            self.degraded=True
            raise ServiceError(503,'audit_unavailable') from None
