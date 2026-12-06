"""Additive storage for AI decisions, training samples and nightly extraction.

A trace links model decisions to actual actions. Samples retain separately governed
redacted content; audit keeps metadata. Checkpoints identify a source revision,
not merely a timestamp, so late-completing requests cannot be skipped.
"""


def migrate(store):
    """Create extension tables using Store's durable connection; preserve old rows.

    store is the existing private SQLite ledger. Returns nothing. All changes are
    additive and idempotent; schema/IO errors abort startup before accepting work.
    No model, network request, test, or destructive database migration runs here.
    """
    with store.connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS trace_events (
          seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL,
          request_pk TEXT NOT NULL REFERENCES requests(request_pk) ON DELETE CASCADE,
          timestamp REAL NOT NULL, span_id TEXT NOT NULL, parent_span_id TEXT,
          event TEXT NOT NULL, metadata TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS trace_request ON trace_events(request_pk,seq);
        CREATE TABLE IF NOT EXISTS request_sources (
          request_pk TEXT NOT NULL REFERENCES requests(request_pk) ON DELETE CASCADE,
          document_id TEXT NOT NULL, version_id TEXT NOT NULL, location TEXT NOT NULL,
          PRIMARY KEY(request_pk,document_id,version_id,location));
        CREATE TABLE IF NOT EXISTS training_samples (
          sample_id TEXT PRIMARY KEY, request_pk TEXT NOT NULL UNIQUE,
          tenant_id TEXT NOT NULL, company_id TEXT NOT NULL, subject_id TEXT NOT NULL,
          source_revision TEXT NOT NULL, content TEXT NOT NULL, created_at REAL NOT NULL,
          expires_at REAL NOT NULL, review_state TEXT NOT NULL DEFAULT 'pending',
          reviewed_by TEXT, reviewed_at REAL, review_reason TEXT, corrected_answer TEXT);
        CREATE TABLE IF NOT EXISTS extraction_checkpoints (
          source_id TEXT NOT NULL, source_revision TEXT NOT NULL,
          extraction_version TEXT NOT NULL, run_id TEXT NOT NULL,
          output_path TEXT NOT NULL, output_hash TEXT NOT NULL, completed_at REAL NOT NULL,
          PRIMARY KEY(source_id,source_revision,extraction_version));
        CREATE TABLE IF NOT EXISTS extraction_runs (
          run_id TEXT PRIMARY KEY, created_at REAL NOT NULL, snapshot_at REAL NOT NULL,
          state TEXT NOT NULL, manifest TEXT NOT NULL);
        """)
