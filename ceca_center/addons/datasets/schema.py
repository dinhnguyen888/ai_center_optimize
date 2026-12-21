"""Dataset and training tables shared with the compatibility runtime."""


def migrate(store):
    with store.connect() as db:
        db.execute("""
        CREATE TABLE IF NOT EXISTS training_samples (
          sample_id TEXT PRIMARY KEY, request_pk TEXT NOT NULL UNIQUE,
          tenant_id TEXT NOT NULL, company_id TEXT NOT NULL, subject_id TEXT NOT NULL,
          source_revision TEXT NOT NULL, content TEXT NOT NULL, created_at
DOUBLE PRECISION NOT NULL,
          expires_at DOUBLE PRECISION NOT NULL, review_state TEXT NOT NULL DEFAULT 'pending',
          reviewed_by TEXT, reviewed_at DOUBLE PRECISION, review_reason TEXT,
corrected_answer TEXT);
        CREATE TABLE IF NOT EXISTS dataset_exports (
          export_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
          subject_id TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
          expires_at DOUBLE PRECISION NOT NULL, content TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS dataset_imports (
          import_id TEXT PRIMARY KEY, export_id TEXT NOT NULL,
          tenant_id TEXT NOT NULL, subject_id TEXT NOT NULL,
          created_at DOUBLE PRECISION NOT NULL, expires_at DOUBLE PRECISION NOT NULL,
          state TEXT NOT NULL, file_sha256 TEXT NOT NULL, content TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS dataset_releases (
          release_id TEXT PRIMARY KEY, import_id TEXT NOT NULL,
          purpose TEXT NOT NULL, tenant_id TEXT NOT NULL, subject_id TEXT NOT NULL,
          created_at DOUBLE PRECISION NOT NULL, content TEXT NOT NULL,
          UNIQUE(import_id,purpose));
        CREATE TABLE IF NOT EXISTS extraction_checkpoints (
          source_id TEXT NOT NULL, source_revision TEXT NOT NULL,
          extraction_version TEXT NOT NULL, run_id TEXT NOT NULL,
          output_path TEXT NOT NULL, output_hash TEXT NOT NULL, completed_at
DOUBLE PRECISION NOT NULL,
          PRIMARY KEY(source_id,source_revision,extraction_version));
        CREATE TABLE IF NOT EXISTS extraction_runs (
          run_id TEXT PRIMARY KEY, created_at DOUBLE PRECISION NOT NULL, snapshot_at DOUBLE PRECISION NOT NULL,
          state TEXT NOT NULL, manifest TEXT NOT NULL);
        """)
