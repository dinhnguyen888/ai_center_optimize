def initialize(store):
    with store.connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS knowledge_provenance(
                document_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
                source TEXT NOT NULL, license TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS request_sources (
                request_pk TEXT NOT NULL REFERENCES requests(request_pk) ON DELETE CASCADE,
                document_id TEXT NOT NULL, version_id TEXT NOT NULL, location TEXT NOT NULL,
                PRIMARY KEY(request_pk,document_id,version_id,location));
        """)


def documents(store):
    with store.connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS knowledge_documents (
                document_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                owner TEXT NOT NULL,
                display_name TEXT NOT NULL,
                current_version_id TEXT,
                status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS document_versions (
                version_id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL
                    REFERENCES knowledge_documents(document_id),
                checksum TEXT NOT NULL,
                managed_path TEXT NOT NULL,
                media_type TEXT NOT NULL,
                created_at DOUBLE PRECISION NOT NULL,
                ingestion_state TEXT NOT NULL,
                page_count INTEGER NOT NULL,
                failure_code TEXT
            );
            DO $$ BEGIN
                ALTER TABLE knowledge_documents ADD CONSTRAINT current_version_fk
                    FOREIGN KEY (current_version_id) REFERENCES document_versions(version_id);
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$;
            CREATE TABLE IF NOT EXISTS knowledge_vector_work (
                version_id TEXT REFERENCES document_versions(version_id) ON DELETE CASCADE,
                collection TEXT NOT NULL, generation BIGINT NOT NULL DEFAULT 0,
                cursor_id TEXT NOT NULL DEFAULT '', due DOUBLE PRECISION DEFAULT 0,
                attempts INT NOT NULL DEFAULT 0, obsolete BOOLEAN NOT NULL DEFAULT FALSE,
                PRIMARY KEY(version_id,collection)
            );
            CREATE INDEX IF NOT EXISTS vector_pending ON knowledge_vector_work(collection, due)
                WHERE due IS NOT NULL;
            CREATE TABLE IF NOT EXISTS chunks (
                chunk_id TEXT PRIMARY KEY,
                version_id TEXT NOT NULL REFERENCES document_versions(version_id),
                page_or_section TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                text TEXT NOT NULL,
                fts_rowid BIGINT NOT NULL UNIQUE
            );
            CREATE INDEX IF NOT EXISTS chunks_version ON chunks(version_id,chunk_id);
            CREATE TABLE IF NOT EXISTS access_grants (
                document_id TEXT NOT NULL
                    REFERENCES knowledge_documents(document_id),
                tenant_id TEXT NOT NULL,
                company_id TEXT NOT NULL,
                role_id TEXT NOT NULL,
                UNIQUE(document_id,tenant_id,company_id,role_id)
            );
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS chunk_fts (
                rowid BIGSERIAL PRIMARY KEY, text TEXT NOT NULL,
                terms TSVECTOR GENERATED ALWAYS AS (to_tsvector('simple', text)) STORED);
            CREATE INDEX IF NOT EXISTS chunk_terms ON chunk_fts USING gin(terms);
        """)


def uploads(store):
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
