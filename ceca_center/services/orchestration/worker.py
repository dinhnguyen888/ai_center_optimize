import fcntl
import json
import shutil
import threading
import time

import psutil

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError


def check_resources(settings):
    available = psutil.virtual_memory().available
    free = shutil.disk_usage(settings.data_dir).free
    if (
        available < (settings.min_memory_mb + settings.job_memory_mb) * 1024**2
        or free < settings.min_disk_gb * 1024**3
    ):
        raise ServiceError(503, "resource_pressure")
    return dict(available_memory_bytes=available, free_disk_bytes=free)


class Worker:
    def __init__(
        self, store, audit, resolve, handle, maintenance=None, cleanup_job=None, job_roles=None,
        background=()
    ):
        self.store, self.audit, self.resolve, self.handle = (
            store,
            audit,
            resolve,
            handle,
        )
        self.stop_event = threading.Event()
        self.cleanup_job = cleanup_job
        self.background = background
        self.job_roles = job_roles if job_roles is not None else {"ingest": "document_admin"}
        self.maintenance = maintenance
        self.last_export = 0
        self.last_maintenance = 0
        self.thread = None
        self.lock_file = None

    def start(self):
        self.lock_file = open(self.store.settings.data_dir / "worker.lock", "a+")
        try:
            fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock_file.close()
            raise RuntimeError("another heavy worker is active") from None
        self.store.recover()
        self.thread = threading.Thread(
            target=self.run, name="ai-heavy-worker", daemon=True
        )
        self.thread.start()

    def run(self):
        while not self.stop_event.wait(0.25):
            job = None
            try:
                if time.monotonic() - self.last_export > 5:
                    self.audit.export()
                    self.last_export = time.monotonic()
                if self.maintenance and time.monotonic() - self.last_maintenance > 60:
                    self.maintenance()
                    self.last_maintenance = time.monotonic()
                if self.background:
                    self.audit.guard()
                    check_resources(self.store.settings)
                    for tick in self.background:
                        tick()
                with self.store.connect() as db:
                    if not db.execute(
                        "SELECT 1 FROM requests WHERE state='queued' LIMIT 1"
                    ).fetchone():
                        continue
                self.audit.guard()
                pressure = check_resources(self.store.settings)
                job = self.store.claim()
                if not job:
                    continue
                job["resource_pressure"] = pressure
                ctx = self.resolve(job["credential_digest"])
                payload = json.loads(job["payload"])
                from ceca_center.delegation import actor_context

                ctx = actor_context(
                    ctx, payload.get("_actor_proof"), self.store.settings
                )
                if (
                    ctx["tenant_id"] != job["tenant_id"]
                    or ctx["subject_id"] != job["subject_id"]
                    or payload["company_id"] not in ctx["allowed_company_ids"]
                ):
                    raise ServiceError(403, "access_revoked")
                require(
                    ctx,
                    self.job_roles.get(job["kind"], "service_user"),
                    payload["company_id"],
                )
                job["effective_role_ids"] = ctx["role_ids"]
                job["policy_revision"] = ctx["authorization_revision"]
                result = self.handle(job, payload, ctx)
                if time.time() > job["deadline_at"]:
                    raise ServiceError(504, "deadline_exceeded")
                self.store.finish(
                    job,
                    "needs_input" if result.pop("_needs_input", False) else "succeeded",
                    result,
                )
                self.audit.export()
            except ServiceError as error:
                if job:
                    state = (
                        "denied"
                        if error.status in (401, 403, 404)
                        else "timed_out"
                        if error.status == 504
                        else "needs_input"
                        if error.code == "insufficient_evidence"
                        else "failed"
                    )
                    try:
                        self.store.finish(job, state, error_code=error.code)
                    except Exception:
                        self.audit.degraded = True
            except Exception:
                if job:
                    try:
                        self.store.finish(job, "failed", error_code="processing_failed")
                    except Exception:
                        self.audit.degraded = True
                else:
                    self.audit.degraded = True
            finally:
                if job and self.cleanup_job:
                    try:
                        self.cleanup_job(job)
                    except Exception:
                        self.audit.degraded = True

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=self.store.settings.deadline_seconds + 5)
        if self.thread and self.thread.is_alive():
            return
        if self.lock_file:
            self.lock_file.close()
