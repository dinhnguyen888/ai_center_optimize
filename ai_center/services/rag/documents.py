"""Versioned, permission-filtered retrieval for grounded local AI answers.

Retrieval-augmented generation (RAG) supplies permitted source excerpts to a model.
FTS5 is SQLite's lexical full-text index, not an authorization mechanism. Active
version/grant joins happen before text enters Python or the prompt. Extractive
validation permits quoted source facts, falling back to an explicitly labeled
source excerpt when small-model output is unsupported. No text grants tool access.


Optical character recognition (OCR) extracts printed text from page images.
"""
import os
from pathlib import Path
import re
import shutil
import time
import unicodedata
from uuid import UUID,uuid5,NAMESPACE_URL
import pypdfium2 as pdfium
from ai_center.auth import require
from ai_center.models.schemas import ServiceError,reference_time
from ai_center.services.adapters.inference import make_prompt,language

STOPWORDS=set('how many what which is are the a an of for in to does do can please according have days day bao nhieu ngay la cua theo cho o co nao hay vui long va tai lieu duoc so'.split())


def folded(value):
    """Normalize the lexical search representation, preserving original evidence separately.

    value is query/index text. Returns lowercase Unicode decomposed text without
    combining marks, mapping Vietnamese đ to d consistently on both sides. This
    enables accented/unaccented lexical lookup; it is not translation or semantic
    retrieval. No IO occurs and stored source sentences remain original NFC text."""
    return ''.join(c for c in unicodedata.normalize('NFD',value.lower()) if unicodedata.category(c)!='Mn').replace('đ','d')


class Documents:
    """Manage corpus lifecycle and current grants without a retrieval/result cache."""
    def __init__(self,store,uploads,ocr,engine):
        """Initialize versioned metadata/FTS tables and private managed corpus storage.

        Dependencies are existing durable store/upload/OCR/model coordinators; tests
        can omit unused inference dependencies. No corpus or model is loaded here.
        SQLite initialization failure aborts startup instead of exposing partial data.
        """
        self.store,self.uploads,self.ocr,self.engine=store,uploads,ocr,engine
        self.path=store.settings.data_dir/'corpus';self.path.mkdir(mode=0o700,exist_ok=True)
        with store.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS knowledge_documents (
              document_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,owner TEXT NOT NULL,
              display_name TEXT NOT NULL,current_version_id TEXT REFERENCES document_versions(version_id),status TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS document_versions (
              version_id TEXT PRIMARY KEY,document_id TEXT NOT NULL REFERENCES knowledge_documents(document_id),
              checksum TEXT NOT NULL,managed_path TEXT NOT NULL,media_type TEXT NOT NULL,created_at REAL NOT NULL,
              ingestion_state TEXT NOT NULL,page_count INTEGER NOT NULL,failure_code TEXT);
            CREATE TABLE IF NOT EXISTS chunks (
              chunk_id TEXT PRIMARY KEY,version_id TEXT NOT NULL REFERENCES document_versions(version_id),
              page_or_section TEXT NOT NULL,sequence INTEGER NOT NULL,text TEXT NOT NULL,fts_rowid INTEGER NOT NULL UNIQUE);
            CREATE TABLE IF NOT EXISTS access_grants (
              document_id TEXT NOT NULL REFERENCES knowledge_documents(document_id),tenant_id TEXT NOT NULL,
              company_id TEXT NOT NULL,role_id TEXT NOT NULL,UNIQUE(document_id,tenant_id,company_id,role_id));
            CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(text,tokenize='unicode61 remove_diacritics 2');''')
            if db.execute('PRAGMA user_version').fetchone()[0]<1:
                # Preserve original source text; only the lexical search representation changes.
                db.execute('DELETE FROM chunk_fts')
                for chunk in db.execute('SELECT fts_rowid,text FROM chunks'):
                    db.execute('INSERT INTO chunk_fts(rowid,text) VALUES(?,?)',(chunk['fts_rowid'],folded(chunk['text'])))
                db.execute('PRAGMA user_version=1')

    def validate_grants(self,ctx,grants):
        """Validate explicit grants against the administrator's current company scope.

        Returns normalized company/role pairs. Empty grants mean deny all content;
        no administrator role receives an implicit read grant. No model call occurs.
        """
        clean=[]
        for grant in grants:
            company,role=grant.get('company_id'),grant.get('role_id')
            if company not in ctx['allowed_company_ids'] or not isinstance(role,str) or not 0<len(role)<=100:
                raise ServiceError(403,'forbidden_grant')
            clean.append({'company_id':company,'role_id':role})
        return clean

    def admin_document(self,ctx,document_id):
        """Resolve tenant/admin scope without granting read access to its contents.

        Administrators must cover every existing grant company. An unshared object
        is managed only by its owner. Inaccessible objects consistently return 404.
        """
        require(ctx,'document_admin')
        with self.store.connect() as db:
            row=db.execute('SELECT * FROM knowledge_documents WHERE document_id=? AND tenant_id=?',(document_id,ctx['tenant_id'])).fetchone()
            companies={r[0] for r in db.execute('SELECT company_id FROM access_grants WHERE document_id=?',(document_id,))}
        if not row or not companies.issubset(set(ctx['allowed_company_ids'])) or (not companies and row['owner']!=ctx['subject_id']):raise ServiceError(404,'not_found')
        return dict(row)

    def ingest_payload(self,ctx,body,document_id=None):
        """Build a server-owned ingestion job from explicit admin input.

        body includes timestamp_UUID reference, owned upload, company, title and
        grants for a new document. New document IDs are deterministic UUIDv5 over
        tenant/subject/client reference so retries hash identically. Replacement
        retains existing grants/title. Returns a private payload; no corpus mutation
        occurs until the worker executes its durable job.
        """
        require(ctx,'document_admin',body['company_id'])
        try:reference_time(body['request_id'])
        except ValueError:raise ServiceError(422,'invalid_request_id') from None
        upload=self.uploads.get(ctx,body['upload_id'],require_working=False)
        if upload['company_id']!=body['company_id']:raise ServiceError(403,'forbidden')
        if document_id:
            current=self.admin_document(ctx,document_id)
            if current['status']=='withdrawn':raise ServiceError(409,'document_withdrawn')
            if body.get('grants') is not None:raise ServiceError(422,'use_access_route')
            title=current['display_name'];grants=None;replace=True
        else:
            title=body.get('title')
            if not isinstance(title,str) or not title.strip() or len(title)>200 or body.get('grants') is None:raise ServiceError(422,'title_and_explicit_grants_required')
            grants=self.validate_grants(ctx,body['grants']);replace=False
            document_id=str(uuid5(NAMESPACE_URL,'\0'.join((ctx['tenant_id'],ctx['subject_id'],body['request_id']))))
        return dict(request_id=body['request_id'],kind='ingest',company_id=body['company_id'],upload_id=upload['upload_id'],
                    upload_content_hash=upload['content_hash'],document_id=document_id,title=title,grants=grants,
                    replace=replace,language=body.get('language','auto'))

    def pages(self,job,payload,ctx,upload):
        """Extract bounded native text or reuse the serialized OCR coordinator.

        Returns one exact text string per page. Text PDFs retain native text;
        scanned/mixed PDFs use OCR for otherwise empty pages. Per-page character
        limits prevent compressed PDF text from creating unbounded strings. Empty
        or unreadable pages reject publication instead of indexing partial content.
        """
        if upload['media_type'].startswith('text/'):
            texts=[Path(upload['managed_path']).read_text()]
        elif upload['media_type']=='application/pdf':
            document=pdfium.PdfDocument(upload['managed_path']);texts=[]
            try:
                for index in range(len(document)):
                    page=document[index];textpage=page.get_textpage()
                    try:
                        if textpage.count_chars()>100000:raise ServiceError(422,'document_text_limit')
                        texts.append(textpage.get_text_range())
                    finally:textpage.close();page.close()
            finally:document.close()
            if any(not t.strip() for t in texts):
                pages=self.ocr.extract(job,payload,ctx)['pages']
                texts=[text if text.strip() else pages[i]['extracted_text'] for i,text in enumerate(texts)]
        else:
            texts=[p['extracted_text'] for p in self.ocr.extract(job,payload,ctx)['pages']]
        if not texts or any(not text.strip() for text in texts):raise ServiceError(422,'unreadable_document')
        if sum(len(t) for t in texts)>500000:raise ServiceError(422,'document_text_limit')
        return texts

    def ingest(self,job,payload,ctx):
        """Index privately then atomically activate a complete version and its grants.

        Takes an authenticated leased ingestion job. Creates an indexing version
        first; failed extraction/copy/activation marks it failed and preserves the
        previous active version. Version IDs reuse the globally unique internal
        ingestion job key, never the owner-scoped client reference. Returns source
        references only; raw extracted text is not put into audit logs.
        """
        require(ctx,'document_admin',payload['company_id'])
        upload=self.uploads.get(ctx,payload['upload_id'])
        document_id,version_id=payload['document_id'],job['request_pk']
        managed=self.path/version_id
        if payload['replace']:self.admin_document(ctx,document_id)
        else:self.validate_grants(ctx,payload['grants'])
        with self.store.connect() as db:
            if not payload['replace']:
                db.execute('INSERT INTO knowledge_documents VALUES(?,?,?,?,?,?)',(document_id,ctx['tenant_id'],ctx['subject_id'],payload['title'],None,'staged'))
            db.execute('INSERT INTO document_versions VALUES(?,?,?,?,?,?,?,?,?)',(version_id,document_id,upload['content_hash'],str(managed),upload['media_type'],time.time(),'indexing',upload['page_count'],None))
        try:
            texts=self.pages(job,payload,ctx,upload)
            shutil.copyfile(upload['managed_path'],managed);managed.chmod(0o600)
            with managed.open('rb') as source:os.fsync(source.fileno())
            directory=os.open(self.path,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(directory)
            finally:os.close(directory)
            chunks=[]
            for page,text in enumerate(texts,1):
                pieces=[p.strip() for p in re.split(r'(?<=[.!?])\s+|\n+',unicodedata.normalize('NFC',text)) if p.strip()]
                for sequence,piece in enumerate(pieces):
                    if len(piece.encode())>4096:raise ServiceError(422,'document_sentence_limit')
                    chunks.append((page,sequence,piece))
            if not chunks or len(chunks)>5000:raise ServiceError(422,'document_chunk_limit')
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                previous=db.execute('SELECT current_version_id,status FROM knowledge_documents WHERE document_id=?',(document_id,)).fetchone()
                if previous['status']=='withdrawn':raise ServiceError(409,'document_withdrawn')
                count=db.execute("SELECT COUNT(*) FROM knowledge_documents WHERE status='active' AND document_id!=?",(document_id,)).fetchone()[0]
                pages=db.execute("SELECT COALESCE(SUM(v.page_count),0) FROM knowledge_documents d JOIN document_versions v ON v.version_id=d.current_version_id WHERE d.status='active' AND d.document_id!=?",(document_id,)).fetchone()[0]
                if count>=50 or pages+len(texts)>250:raise ServiceError(409,'corpus_capacity')
                for page,sequence,text in chunks:
                    rowid=db.execute('INSERT INTO chunk_fts(text) VALUES(?)',(folded(text),)).lastrowid
                    db.execute('INSERT INTO chunks VALUES(?,?,?,?,?,?)',(str(uuid5(UUID(version_id),f'{page}:{sequence}')),version_id,f'page {page}',sequence,text,rowid))
            if self.store.settings.qdrant_url:
                from ai_center.services.rag.vector_store import Vectors
                Vectors(self).index(version_id,ctx['tenant_id'],job['deadline_at'])
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                previous=db.execute('SELECT current_version_id,status FROM knowledge_documents WHERE document_id=?',(document_id,)).fetchone()
                if previous['current_version_id']:
                    db.execute("UPDATE document_versions SET ingestion_state='withdrawn' WHERE version_id=?",(previous['current_version_id'],))
                db.execute("UPDATE document_versions SET ingestion_state='active' WHERE version_id=?",(version_id,))
                db.execute("UPDATE knowledge_documents SET current_version_id=?,status='active' WHERE document_id=?",(version_id,document_id))
                if not payload['replace']:
                    for grant in payload['grants']:
                        db.execute('INSERT OR IGNORE INTO access_grants VALUES(?,?,?,?)',(document_id,ctx['tenant_id'],grant['company_id'],grant['role_id']))
                self.store.event(db,dict(job,stage='document_activation',source_refs=[dict(document_id=document_id,version_id=version_id,location='page 1')]),'succeeded')
            return dict(document_id=document_id,version_id=version_id,citation=dict(document_id=document_id,version_id=version_id,location='page 1'))
        except BaseException as error:
            managed.unlink(missing_ok=True)
            with self.store.connect() as db:
                db.execute("UPDATE document_versions SET ingestion_state='failed',failure_code=? WHERE version_id=?",(error.code if isinstance(error,ServiceError) else 'ingestion_failed',version_id))
                if not payload['replace']:db.execute("UPDATE knowledge_documents SET status='failed' WHERE document_id=?",(document_id,))
            raise

    def set_access(self,ctx,document_id,grants):
        """Atomically replace explicit ACL grants and audit; no stale cache exists.

        ctx must cover the target and every new grant company. Returns nothing.
        This method never reads document content or uses model-selected roles.
        """
        self.admin_document(ctx,document_id);grants=self.validate_grants(ctx,grants)
        with self.store.connect() as db:
            db.execute('DELETE FROM access_grants WHERE document_id=?',(document_id,))
            for grant in grants:db.execute('INSERT OR IGNORE INTO access_grants VALUES(?,?,?,?)',(document_id,ctx['tenant_id'],grant['company_id'],grant['role_id']))
            self.store.event(db,dict(ctx,stage='document_access',source_refs=[{'document_id':document_id}]),'succeeded')

    def withdraw(self,ctx,document_id):
        """Atomically suppress a document and all versions, auditing the admin mutation.

        Future retrieval and cached disclosure fail immediately because they always
        query current metadata. No Odoo record or unrelated user file is deleted.
        """
        self.admin_document(ctx,document_id)
        with self.store.connect() as db:
            db.execute("UPDATE knowledge_documents SET status='withdrawn' WHERE document_id=?",(document_id,))
            db.execute("UPDATE document_versions SET ingestion_state='withdrawn' WHERE document_id=?",(document_id,))
            self.store.event(db,dict(ctx,stage='document_withdrawal',source_refs=[{'document_id':document_id}]),'succeeded')

    def retrieve(self,ctx,company,question):
        """Return only currently permitted active chunks for a safe lexical AND query.

        question is untrusted; sanitized quoted words cannot become FTS/SQL code.
        Numeric references additionally bind to a nearby preceding label, preventing
        an identifier from matching an unrelated numeric value. No embedding model
        or global text cache is used. More than twelve meaningful
        terms or no matching evidence yields no answer, not weakened query clauses.
        Returned text is selected only after tenant/company/role/version joins.
        """
        if company not in ctx['allowed_company_ids'] or not ctx['role_ids']:return []
        lexical=re.sub(r'\b(in english|in vietnamese|bang tieng anh|bang tieng viet)\b',' ',folded(question))
        terms=list(dict.fromkeys(word for word in re.findall(r'\w+',lexical) if word not in STOPWORDS))
        if not terms or len(terms)>12:return []
        clauses=['"'+term+'"' for term in terms]
        original=re.findall(r'\w+',lexical)
        for index,word in enumerate(original):
            if word.isdigit() and index and original[index-1] not in STOPWORDS and not original[index-1].isdigit():
                clauses.append('NEAR("'+original[index-1]+'" "'+word+'", 1)')
        query=' AND '.join(clauses)
        placeholders=','.join('?' for _ in ctx['role_ids'])
        sql=f'''SELECT c.*,d.document_id,d.display_name FROM chunk_fts
          JOIN chunks c ON c.fts_rowid=chunk_fts.rowid
          JOIN document_versions v ON v.version_id=c.version_id
          JOIN knowledge_documents d ON d.document_id=v.document_id
          WHERE chunk_fts MATCH ? AND d.tenant_id=? AND d.status='active'
            AND d.current_version_id=v.version_id AND v.ingestion_state='active'
            AND EXISTS(SELECT 1 FROM access_grants g WHERE g.document_id=d.document_id
              AND g.tenant_id=? AND g.company_id=? AND g.role_id IN ({placeholders}))
          ORDER BY bm25(chunk_fts) LIMIT 6'''
        with self.store.connect() as db:return [dict(row) for row in db.execute(sql,(query,ctx['tenant_id'],ctx['tenant_id'],company,*ctx['role_ids']))]

    def citations_allowed(self,ctx,company,citations):
        """Recheck active version, exact source location and current explicit grants.

        Returns false if any cached citation is now withdrawn/restricted/replaced.
        UUID possession never grants access. No source content is disclosed here.
        """
        if company not in ctx['allowed_company_ids'] or not ctx['role_ids']:return False
        placeholders=','.join('?' for _ in ctx['role_ids'])
        with self.store.connect() as db:
            for citation in citations:
                row=db.execute(f'''SELECT 1 FROM knowledge_documents d JOIN document_versions v ON v.version_id=d.current_version_id
                  JOIN chunks c ON c.version_id=v.version_id WHERE d.document_id=? AND v.version_id=? AND c.page_or_section=?
                  AND d.tenant_id=? AND d.status='active' AND v.ingestion_state='active'
                  AND EXISTS(SELECT 1 FROM access_grants g WHERE g.document_id=d.document_id AND g.tenant_id=? AND g.company_id=? AND g.role_id IN ({placeholders})) LIMIT 1''',
                  (citation['document_id'],citation['version_id'],citation['location'],ctx['tenant_id'],ctx['tenant_id'],company,*ctx['role_ids'])).fetchone()
                if not row:return False
        return True

    def answer(self,job,payload,ctx):
        """Generate from one accessible full sentence and validate extractive support.

        Selects a fitting current source, calls the original model within remaining
        deadline and accepts only an exact source-supported quote. Otherwise returns
        an explicitly labeled source excerpt; unsupported generated text is discarded.
        Missing/oversized evidence returns a language-appropriate abstention, never a
        fabricated fact or source. Citations are server-owned and rechecked afterward.
        """
        matches=self.retrieve(ctx,payload['company_id'],payload['question'])
        selected=None
        for row in matches:
            try:self.engine.validate_prompt(make_prompt(payload['question'],row['text']))
            except ServiceError as error:
                if error.code=='prompt_too_large':continue
                raise
            selected=row;break
        if selected is None:
            return dict(answer='Không đủ thông tin trong tài liệu được phép truy cập.' if language(payload['question'])=='vi' else 'Insufficient evidence in accessible documents.',
                        citations=[],records=[],pages=[],answer_mode='abstention',_needs_input=True)
        job['model_digest']=self.store.settings.model_digest
        self.store.stage(job,'document_inference')
        result=self.engine.answer(payload['question'],selected['text'],job['deadline_at']-time.time())
        citation=dict(document_id=selected['document_id'],version_id=selected['version_id'],location=selected['page_or_section'])
        if not self.citations_allowed(ctx,payload['company_id'],[citation]):raise ServiceError(403,'document_access_changed')
        answer=' '.join(result['answer'].strip('"\' ').split())
        supported=answer.casefold() == ' '.join(selected['text'].split()).casefold() and answer.casefold() not in ('unknown','không biết')
        job['source_refs']=[citation]
        result.update(answer=answer if supported else selected['text'],citations=[citation],answer_mode='model_quote' if supported else 'source_excerpt')
        return result

    def cleanup(self):
        """Reconcile interrupted indexing and retire inaccessible source working copies.

        Version IDs are ingestion request_pk values. Failed/interrupted indexing
        remains unpublished, preserving any previous active version. Withdrawn/failed
        source files and FTS chunks are removed; version metadata remains auditable.
        Active corpus data is never removed. Cleanup errors propagate for degraded
        readiness rather than deleting unrelated paths or concealing failure.
        """
        with self.store.connect() as db:
            db.execute("UPDATE document_versions SET ingestion_state='failed',failure_code='ingestion_interrupted' WHERE ingestion_state='indexing' AND EXISTS(SELECT 1 FROM requests r WHERE r.request_pk=version_id AND r.state IN ('failed','denied','timed_out'))")
            db.execute("UPDATE knowledge_documents SET status='failed' WHERE current_version_id IS NULL AND status='staged' AND EXISTS(SELECT 1 FROM document_versions v WHERE v.document_id=knowledge_documents.document_id AND v.ingestion_state='failed')")
            retired=db.execute("SELECT version_id,managed_path FROM document_versions WHERE ingestion_state IN ('failed','withdrawn')").fetchall()
            for version in retired:
                for chunk in db.execute('SELECT fts_rowid FROM chunks WHERE version_id=?',(version['version_id'],)).fetchall():
                    db.execute('DELETE FROM chunk_fts WHERE rowid=?',(chunk['fts_rowid'],))
                db.execute('DELETE FROM chunks WHERE version_id=?',(version['version_id'],))
        for version in retired:Path(version['managed_path']).unlink(missing_ok=True)
