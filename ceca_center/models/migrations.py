def migrate(store):
    with store.connect() as db:
        db.execute("""
        CREATE TABLE IF NOT EXISTS trace_events (
          seq BIGSERIAL PRIMARY KEY, event_id TEXT UNIQUE NOT NULL,
          request_pk TEXT NOT NULL REFERENCES requests(request_pk) ON DELETE CASCADE,
          timestamp DOUBLE PRECISION NOT NULL, span_id TEXT NOT NULL, parent_span_id TEXT,
          event TEXT NOT NULL, metadata TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS trace_request ON trace_events(request_pk,seq);
        """)
