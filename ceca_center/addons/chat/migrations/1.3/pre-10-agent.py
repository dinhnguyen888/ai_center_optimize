def migrate(db, old_version):
    db.execute("ALTER TABLE IF EXISTS conversations ADD COLUMN IF NOT EXISTS agent_name TEXT NOT NULL DEFAULT ''")
