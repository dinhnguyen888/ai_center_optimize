"""One durable heavy worker for model inference and optical character recognition.

A process-wide file lock prevents two workers from recovering or executing the
same queue. SQLite leases bind outcomes to their claimant. Memory admission reserves
headroom before loading a model. Handlers must enforce their remaining deadline
on every external call; the worker never launches parallel heavy stages.
"""
import fcntl
import json
import shutil
import threading
import time
import psutil
from ai_center.models.schemas import ServiceError
from ai_center.auth import require


def check_resources(settings):
    """Reject insufficient host memory/disk before a heavy stage or new admission.

    Reserves the configured next-job estimate plus minimum host memory. Returns
    sampled pressure metadata. psutil/filesystem failures propagate; no inference
    starts on an unknown resource budget. Swap is not treated as available RAM.
    """
    available=psutil.virtual_memory().available
    free=shutil.disk_usage(settings.data_dir).free
    if available<(settings.min_memory_mb+settings.job_memory_mb)*1024**2 or free<settings.min_disk_gb*1024**3:
        raise ServiceError(503,'resource_pressure')
    return dict(available_memory_bytes=available,free_disk_bytes=free)


class Worker:
    """Serialize jobs using an exclusive process lock and short durable transitions."""
    def __init__(self,store,audit,resolve,handle,maintenance=None,cleanup_job=None):
        """Bind store/audit/current-context/handler callbacks without executing work.

        resolve takes a credential digest; handle takes job, payload and fresh
        context. Both must fail closed. The handler returns JSON result and must
        bound its subprocess/network calls by job.deadline_at.
        """
        self.store,self.audit,self.resolve,self.handle=store,audit,resolve,handle
        self.stop_event=threading.Event()
        self.cleanup_job=cleanup_job
        self.maintenance=maintenance
        self.last_export=0
        self.last_maintenance=0
        self.thread=None
        self.lock_file=None

    def start(self):
        """Acquire the sole worker lock and classify interrupted jobs before processing.

        Failure to acquire aborts startup; no competing recovery is allowed.
        Starts one daemon thread; no model loads occur at startup.
        """
        self.lock_file=open(self.store.settings.data_dir/'worker.lock','a+')
        try:fcntl.flock(self.lock_file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            self.lock_file.close();raise RuntimeError('another heavy worker is active') from None
        self.store.recover()
        self.thread=threading.Thread(target=self.run,name='ai-heavy-worker',daemon=True)
        self.thread.start()

    def run(self):
        """Process one lease at a time with fresh grants and explicit terminal errors.

        Rechecks audit/resources before claiming. Errors before claim leave work
        queued and readiness degraded; post-claim storage failure leaves a running
        receipt for conservative restart recovery. No blind automatic retry occurs.
        """
        while not self.stop_event.wait(0.25):
            job=None
            try:
                if time.monotonic()-self.last_export>5:
                    self.audit.export();self.last_export=time.monotonic()
                if self.maintenance and time.monotonic()-self.last_maintenance>60:
                    self.maintenance();self.last_maintenance=time.monotonic()
                with self.store.connect() as db:
                    if not db.execute("SELECT 1 FROM requests WHERE state='queued' LIMIT 1").fetchone():continue
                self.audit.guard()
                pressure=check_resources(self.store.settings)
                job=self.store.claim()
                if not job:continue
                job['resource_pressure']=pressure
                ctx=self.resolve(job['credential_digest'])
                payload=json.loads(job['payload'])
                from ai_center.delegation import actor_context
                ctx=actor_context(ctx,payload.get('_actor_proof'),self.store.settings)
                if ctx['tenant_id']!=job['tenant_id'] or ctx['subject_id']!=job['subject_id'] or payload['company_id'] not in ctx['allowed_company_ids']:
                    raise ServiceError(403,'access_revoked')
                require(ctx,'document_admin' if job['kind']=='ingest' else 'service_user',payload['company_id'])
                job['effective_role_ids']=ctx['role_ids']
                job['policy_revision']=ctx['authorization_revision']
                result=self.handle(job,payload,ctx)
                if time.time()>job['deadline_at']:raise ServiceError(504,'deadline_exceeded')
                self.store.finish(job,'needs_input' if result.pop('_needs_input',False) else 'succeeded',result)
                self.audit.export()
            except ServiceError as error:
                if job:
                    state='denied' if error.status in (401,403,404) else 'timed_out' if error.status==504 else 'needs_input' if error.code=='insufficient_evidence' else 'failed'
                    try:self.store.finish(job,state,error_code=error.code)
                    except Exception:self.audit.degraded=True
            except Exception:
                if job:
                    try:self.store.finish(job,'failed',error_code='processing_failed')
                    except Exception:self.audit.degraded=True
                else:self.audit.degraded=True
            finally:
                if job and self.cleanup_job:
                    try:self.cleanup_job(job)
                    except Exception:self.audit.degraded=True

    def stop(self):
        """Stop admission processing and wait for the bounded active job to drain.

        OS shutdown may interrupt the process; restart recovery records that
        outcome explicitly. Do not release the worker lock while a handler runs.
        """
        self.stop_event.set()
        if self.thread:self.thread.join(timeout=self.store.settings.deadline_seconds+5)
        if self.thread and self.thread.is_alive():return
        if self.lock_file:self.lock_file.close()
