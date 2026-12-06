"""Private bounded inputs for OCR and administrator document ingestion.

OCR extracts printed text from raster images; rasterization turns a PDF page into
such an image. Validate signatures/page geometry before allocating raster buffers.
Uploads remain owner scoped and are never implicitly published to the shared corpus.


Optical character recognition (OCR) extracts printed text from page images.
"""
from io import BytesIO
from pathlib import Path
import hashlib
import json
import os
import time
from uuid import uuid4
import warnings
import shutil
from PIL import Image
import pypdfium2 as pdfium
from ai_center.auth import require
from ai_center.models.schemas import ServiceError


class Uploads:
    """Manage immutable upload metadata and private, server-selected file paths."""
    def __init__(self,store):
        """Initialize private upload paths and globally linked OCR result tables.

        store supplies the durable database and trusted limits. Creates the private
        working directory and foreign-key-backed metadata only; no image, PDF or
        model is loaded. Startup IO/schema failures propagate instead of using an
        untracked temporary location or weakening owner checks."""
        self.store=store;self.settings=store.settings
        self.directory=self.settings.data_dir/'uploads'
        self.directory.mkdir(mode=0o700,exist_ok=True)
        with store.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS uploads (
              upload_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,owner_subject_id TEXT NOT NULL,
              company_id TEXT NOT NULL,content_hash TEXT NOT NULL,managed_path TEXT NOT NULL,
              media_type TEXT NOT NULL,byte_size INTEGER NOT NULL,page_count INTEGER NOT NULL,
              state TEXT NOT NULL,expires_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS ocr_results (
              request_pk TEXT NOT NULL REFERENCES requests(request_pk),request_id TEXT NOT NULL,
              upload_id TEXT NOT NULL REFERENCES uploads(upload_id),page_number INTEGER NOT NULL,
              extracted_text TEXT NOT NULL,text_boxes TEXT,recognition_scores TEXT,
              page_status TEXT NOT NULL,warning_code TEXT,PRIMARY KEY(request_pk,page_number));''')

    def inspect(self,data,filename,allow_text=False):
        """Validate bytes/signature/geometry and return canonical media type/page count.

        data is already size bounded; filename is used only to permit explicit text
        ingestion by admins, never as a path. PDF uses metadata without rasterizing.
        Image decompression bombs, encrypted/malformed PDFs and excess pages fail
        explicitly before inference. No network URL is opened or OCR model loaded.
        """
        if not data or len(data)>self.settings.max_upload_bytes:raise ServiceError(413,'upload_size_limit')
        try:
            if data.startswith(b'%PDF-'):
                document=pdfium.PdfDocument(data)
                try:
                    count=len(document)
                    if not 0<count<=self.settings.max_pages:raise ServiceError(422,'page_limit')
                    for index in range(count):
                        page=document[index]
                        try:
                            width,height=page.get_size();self.geometry(int(width*2),int(height*2))
                        finally:page.close()
                finally:document.close()
                return 'application/pdf',count
            if data.startswith(b'\x89PNG\r\n\x1a\n') or data.startswith(b'\xff\xd8\xff'):
                with warnings.catch_warnings():
                    warnings.simplefilter('error',Image.DecompressionBombWarning)
                    with Image.open(BytesIO(data)) as image:
                        self.geometry(*image.size)
                        if getattr(image,'n_frames',1)!=1:raise ServiceError(422,'animated_image_unsupported')
                        kind=image.format;image.verify()
                return ('image/png' if kind=='PNG' else 'image/jpeg'),1
            if allow_text and Path(filename).suffix.lower() in ('.txt','.md'):
                text=data.decode('utf-8')
                if '\x00' in text:raise ValueError()
                return ('text/markdown' if filename.lower().endswith('.md') else 'text/plain'),1
        except ServiceError:raise
        except Exception:raise ServiceError(422,'invalid_or_encrypted_file') from None
        raise ServiceError(415,'unsupported_media')

    def geometry(self,width,height):
        """Reject nonpositive or excessive pixel geometry before raster allocation.

        width/height are parsed file dimensions, compared with trusted per-side
        and total-pixel settings. Returns None or raster_limit before decode/render.
        This does not predict OCR accuracy; the child additionally bounds neural
        detector dimensions. No file mutation, retry or model call occurs here."""
        if min(width,height)<=0 or max(width,height)>self.settings.max_dimension or width*height>self.settings.max_pixels:
            raise ServiceError(422,'raster_limit')

    def create(self,ctx,company,data,filename):
        """Persist validated private bytes and immutable metadata, returning its record.

        ctx/company must be current authorized service scope. Text/Markdown requires
        document_admin as well. File and metadata failure removes the working file.
        Paths are UUID-based, 0600, outside Git; filename never selects a directory.
        No extraction, URL fetch, corpus sharing or model call occurs here.
        """
        require(ctx,'service_user',company)
        media,count=self.inspect(data,filename,'document_admin' in ctx['role_ids'])
        upload_id=str(uuid4());path=self.directory/upload_id
        row=dict(upload_id=upload_id,tenant_id=ctx['tenant_id'],owner_subject_id=ctx['subject_id'],company_id=company,
                 content_hash=hashlib.sha256(data).hexdigest(),managed_path=str(path),media_type=media,
                 byte_size=len(data),page_count=count,state='validated',expires_at=time.time()+86400)
        try:
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'wb') as out:out.write(data);out.flush();os.fsync(out.fileno())
            directory=os.open(self.directory,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(directory)
            finally:os.close(directory)
            with self.store.connect() as db:
                db.execute(f'INSERT INTO uploads({",".join(row)}) VALUES({",".join("?" for _ in row)})',tuple(row.values()))
                self.store.event(db,dict(ctx,payload=json.dumps({'company_id':company}),stage='upload'), 'succeeded')
        except BaseException:path.unlink(missing_ok=True);raise
        return row

    def get(self,ctx,upload_id,require_working=True):
        """Return only an owned current-company upload; absent/inaccessible IDs use 404.

        Receipt replay may request metadata without requiring live working bytes.
        New jobs still atomically reserve validated, unexpired uploads at admission.
        """
        with self.store.connect() as db:
            row=db.execute('SELECT * FROM uploads WHERE upload_id=? AND tenant_id=? AND owner_subject_id=?',(upload_id,ctx['tenant_id'],ctx['subject_id'])).fetchone()
        if not row or row['company_id'] not in ctx['allowed_company_ids']:raise ServiceError(404,'not_found')
        if require_working and (row['expires_at']<=time.time() or row['state']=='consumed' or not Path(row['managed_path']).is_file()):raise ServiceError(410,'upload_expired')
        return dict(row)

    def consume(self,upload_id):
        """Remove a terminal job's private working upload bytes while preserving its receipt.

        upload_id is a server-resolved immutable identifier. Reads only its managed
        path, unlinks the working file if present and marks metadata consumed. It
        never publishes to the corpus or deletes OCR receipt text. IO errors remain
        explicit for maintenance retry; ownership is checked before invocation."""
        with self.store.connect() as db:
            row=db.execute('SELECT managed_path FROM uploads WHERE upload_id=?',(upload_id,)).fetchone()
            if row:Path(row['managed_path']).unlink(missing_ok=True)
            db.execute("UPDATE uploads SET state='consumed' WHERE upload_id=?",(upload_id,))

    def cleanup(self):
        """Delete expired/interrupted working files within the 24-hour retention bound.

        Called periodically by the worker and on startup. Failed job uploads are
        consumed immediately; orphan files from a crash expire by file timestamp.
        No active document corpus files are stored in this working directory.
        """
        with self.store.connect() as db:
            rows=db.execute("SELECT upload_id FROM uploads u WHERE state!='consumed' AND (expires_at<=? OR EXISTS(SELECT 1 FROM requests r WHERE json_extract(r.payload,'$.upload_id')=u.upload_id AND r.state IN ('succeeded','needs_input','denied','failed','timed_out')))",(time.time(),)).fetchall()
        for row in rows:self.consume(row['upload_id'])
        for path in self.settings.data_dir.glob('ocr-*'):
            if path.is_dir() and path.stat().st_mtime<time.time()-86400:shutil.rmtree(path)
        for path in self.directory.iterdir():
            if path.is_file() and path.stat().st_mtime<time.time()-86400:path.unlink(missing_ok=True)
