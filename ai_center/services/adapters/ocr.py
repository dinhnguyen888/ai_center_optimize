"""Bounded OCR coordination and reproducible bilingual character-error scoring.

OCR means optical character recognition: detection finds text boxes, recognition
turns each box into characters. ONNX Runtime executes exported PaddleOCR graphs
on CPU. Character error rate (CER) is edit distance divided by reference characters;
per-language sums prevent short pages from outweighing long pages.


ONNX (Open Neural Network Exchange) is the exported neural-graph format used by the local CPU runtime.
"""
import re
import unicodedata


def normalize_text(value):
    """Normalize NFC/LF/horizontal spacing while preserving case, accents and punctuation.

    value is reference or extracted text. Returns normalized text without changing
    line structure. No IO or model call occurs; an extra/missing line remains an
    error under the explicit CER contract rather than being silently discarded.
    """
    value=unicodedata.normalize('NFC',value.replace('\r\n','\n').replace('\r','\n'))
    return re.sub(r'[^\S\n]+',' ',value)


def character_error_rate(pairs):
    """Compute summed character Levenshtein errors over reference lengths.

    pairs contains (reference,prediction) strings for exactly one language. Returns
    a float; raises on empty reference corpus. Uses two DP rows to bound memory;
    no OCR/model calls, file IO or page-percentage averaging occurs.
    """
    errors=characters=0
    for reference,prediction in pairs:
        reference,prediction=normalize_text(reference),normalize_text(prediction)
        row=list(range(len(prediction)+1))
        for i,left in enumerate(reference,1):
            new=[i]
            for j,right in enumerate(prediction,1):new.append(min(row[j]+1,new[-1]+1,row[j-1]+(left!=right)))
            row=new
        errors+=row[-1];characters+=len(reference)
    if not characters:raise ValueError('empty reference corpus')
    return errors/characters

import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
from ai_center.models.schemas import ServiceError


def run_child(command,seconds):
    """Run a single OCR child with a hard process-group deadline and no content logs.

    command is server-owned argv, never model text; seconds is remaining job time.
    Returns nothing on success. A timeout kills/reaps the whole group and raises
    deadline_exceeded; nonzero exits report ocr_failed. stdout/stderr are discarded
    to avoid library prints leaking OCR text/paths. No automatic retry occurs.
    """
    if seconds<=0:raise ServiceError(504,'deadline_exceeded')
    env=dict(os.environ,OMP_NUM_THREADS='2',OPENBLAS_NUM_THREADS='2',HF_HUB_OFFLINE='1',
             PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK='True')
    process=subprocess.Popen(command,start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env)
    try:
        code=process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        process.wait()
        raise ServiceError(504,'deadline_exceeded') from None
    if code:raise ServiceError(503,'ocr_failed')


class OCR:
    """Parent-side ownership, model verification and child-result persistence."""
    def __init__(self,store,uploads,engine):
        """Bind durable ownership/upload state and the loopback model unload interface.

        store, uploads and engine are server-owned coordinators. Returns the parent
        OCR controller without importing/loading Paddle models in the HTTP process.
        Actual extraction verifies current ownership, file hashes and deadline;
        construction grants no access and performs no network inference."""
        self.store,self.uploads,self.engine=store,uploads,engine
        self.settings=store.settings

    def manifest(self):
        """Verify local ONNX/config file hashes and bilingual model identity.

        Returns the pinned manifest or sanitized unavailable error. Runtime never
        downloads/replaces a model. Full CER acceptance is recorded separately;
        loading compatibility alone is not a claim of recognition correctness.
        """
        try:
            value=json.loads(self.settings.ocr_manifest.read_text())
            if set(value['languages'])!={'en','vi'} or value['profiles']['vi']['recognizer']!='PP-OCRv6_medium_rec' or value['engine']!='onnxruntime':raise ValueError()
            if not value['files'] or value.get('detector_side_limit')!=1280:raise ValueError()
            for entry in value['files']:
                path=Path(entry['path'])
                if hashlib.sha256(path.read_bytes()).hexdigest()!=entry['sha256']:raise ValueError()
            return value
        except Exception:raise ServiceError(503,'ocr_models_unavailable') from None

    def extract(self,job,payload,ctx):
        """Extract and persist only this current owner's pages within the active lease.

        job/payload are server-owned durable records; ctx was refreshed by worker.
        Verifies metadata/parent ownership and pinned models, unloads Ollama, then
        runs one disposable child with remaining deadline. Returns private page
        results/actual timings. Temporary images/result files are always removed;
        the handler consumes upload bytes on extraction exit before the worker
        commits the terminal receipt. A crash in between becomes an explicit
        interrupted outcome on recovery; consumed input is never retried.
        """
        self.manifest()
        upload=self.uploads.get(ctx,payload['upload_id'])
        if upload['company_id']!=payload['company_id']:raise ServiceError(403,'forbidden')
        parent=self.store.get(ctx,job['request_id'])
        if parent['request_pk']!=job['request_pk']:raise ServiceError(403,'forbidden')
        if upload['media_type'] not in ('image/png','image/jpeg','application/pdf'):raise ServiceError(415,'unsupported_ocr_media')
        self.engine.unload(min(10,job['deadline_at']-time.time()))
        started=time.monotonic()
        with tempfile.TemporaryDirectory(prefix='ocr-',dir=self.settings.data_dir) as directory:
            out=Path(directory)/'result.json'
            command=[self.settings.ocr_python,'-m','ai_center.services.adapters.ocr_child','--manifest',str(self.settings.ocr_manifest),
                     '--input',upload['managed_path'],'--output',str(out),'--language',payload.get('language','auto'),'--max-pages',str(self.settings.max_pages),
                     '--max-pixels',str(self.settings.max_pixels),'--max-dimension',str(self.settings.max_dimension)]
            run_child(command,job['deadline_at']-time.time())
            if not out.exists() or out.stat().st_size>2_000_000:raise ServiceError(503,'ocr_result_limit')
            value=json.loads(out.read_text())
        pages=value['pages']
        if len(pages)!=upload['page_count']:raise ServiceError(503,'ocr_page_count_mismatch')
        with self.store.connect() as db:
            for page in pages:
                db.execute('INSERT INTO ocr_results VALUES(?,?,?,?,?,?,?,?,?)',
                           (job['request_pk'],job['request_id'],upload['upload_id'],page['page_number'],page['extracted_text'],
                            json.dumps(page['text_boxes']),json.dumps(page['recognition_scores']),page['page_status'],page['warning_code']))
        return dict(answer=None,citations=[],records=[],pages=[dict(p,upload_id=upload['upload_id']) for p in pages],
                    ocr_seconds=time.monotonic()-started,peak_child_rss_kib=value['peak_rss_kib'])
