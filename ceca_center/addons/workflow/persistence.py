"""PostgreSQL operations. The caller owns the transaction and checks permissions."""


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ai_runs (
        id TEXT PRIMARY KEY, tenant TEXT NOT NULL, workspace TEXT NOT NULL,
        owner_id TEXT NOT NULL, credential TEXT NOT NULL, flow TEXT NOT NULL,
        version TEXT NOT NULL, step TEXT NOT NULL, data JSONB NOT NULL,
        state TEXT NOT NULL, attempts INT NOT NULL DEFAULT 0, error TEXT,
        due DOUBLE PRECISION NOT NULL, lease TEXT, transitions INT NOT NULL DEFAULT 0);
        ALTER TABLE ai_runs ADD COLUMN IF NOT EXISTS operation_id TEXT;
        CREATE TABLE IF NOT EXISTS ai_run_keys (
        tenant TEXT, workspace TEXT, owner_id TEXT, request_id TEXT,
        fingerprint TEXT NOT NULL, run_id TEXT NOT NULL,
        PRIMARY KEY(tenant, workspace, owner_id, request_id));
        CREATE INDEX IF NOT EXISTS ai_runs_due ON ai_runs(due)
        WHERE state IN ('queued','running')""")


def reserve_key(db, scope, fingerprint, key):
    return db.execute(
        """INSERT INTO ai_run_keys VALUES (%s,%s,%s,%s,%s,%s)
        ON CONFLICT DO NOTHING""",
        (
            *scope,
            fingerprint,
            key,
        ),
    )


def previous_run(db, scope):
    return db.execute(
        """SELECT fingerprint,run_id FROM ai_run_keys
        WHERE tenant=%s AND workspace=%s AND owner_id=%s AND request_id=%s""",
        scope,
    ).fetchone()


def create_run(db, key, tenant, workspace, subject, credential, name, version, data, now):
    db.execute(
        """INSERT INTO ai_runs
        (id,tenant,workspace,owner_id,credential,flow,version,step,data,state,due)
        VALUES (%s,%s,%s,%s,%s,%s,%s,'start',%s,'queued',%s)""",
        (
            key,
            tenant,
            workspace,
            subject,
            credential,
            name,
            version,
            data,
            now,
        ),
    )


def search(db, tenant, workspace, subject, state, pattern, limit, offset):
    return db.execute(
        """SELECT id,flow,step,state FROM ai_runs
        WHERE tenant=%s AND workspace=%s AND owner_id=%s
        AND (%s='' OR state=%s) AND (flow ILIKE %s OR id ILIKE %s OR step ILIKE %s)
        ORDER BY due DESC,id LIMIT %s OFFSET %s""",
        (
            tenant,
            workspace,
            subject,
            state,
            state,
            pattern,
            pattern,
            pattern,
            limit,
            offset,
        ),
    ).fetchall()


def recent(db, scope, subject):
    return db.execute(
        """SELECT id,flow,step,state,attempts,error,due FROM ai_runs
        WHERE tenant=%s AND workspace=%s AND owner_id=%s ORDER BY due DESC LIMIT 100""",
        (
            *scope,
            subject,
        ),
    ).fetchall()


def lock_run(db, scope, key):
    return db.execute(
        """SELECT * FROM ai_runs WHERE tenant=%s AND workspace=%s
        AND id=%s FOR UPDATE""",
        (
            *scope,
            key,
        ),
    ).fetchone()


def retry(db, now, credential, key):
    db.execute(
        """UPDATE ai_runs SET state='queued',attempts=0,error=NULL,
        due=%s,credential=%s WHERE id=%s""",
        (
            now,
            credential,
            key,
        ),
    )


def decide(db, state, step, now, key):
    db.execute(
        """UPDATE ai_runs SET state=%s,step=%s,due=%s,transitions=transitions+1
        WHERE id=%s""",
        (
            state,
            step,
            now,
            key,
        ),
    )


def expire_dispatch(db, now):
    db.execute(
        """UPDATE ai_runs SET state='uncertain',error='external_timeout',lease=NULL
        WHERE state='dispatching' AND due<=%s""",
        (now,),
    )


def next_run(db, now):
    return db.execute(
        """SELECT * FROM ai_runs WHERE state IN ('queued','running')
        AND due<=%s ORDER BY due,id LIMIT 1 FOR UPDATE SKIP LOCKED""",
        (now,),
    ).fetchone()


def claim(db, lease, until, key):
    db.execute(
        """UPDATE ai_runs SET state='running',attempts=attempts+1,lease=%s,
        due=%s WHERE id=%s""",
        (
            lease,
            until,
            key,
        ),
    )


def complete(db, state, data, step, now, key):
    db.execute(
        """UPDATE ai_runs SET state=%s,data=%s,step=%s,attempts=0,error=NULL,
        lease=NULL,due=%s,transitions=transitions+1 WHERE id=%s""",
        (
            state,
            data,
            step,
            now,
            key,
        ),
    )


def lock_dispatch(db, key, lease):
    return db.execute(
        """SELECT id FROM ai_runs WHERE id=%s AND lease=%s
        AND state='dispatching' FOR UPDATE""",
        (
            key,
            lease,
        ),
    ).fetchone()


def dispatch_error(db, state, error, key, lease):
    db.execute(
        """UPDATE ai_runs SET state=%s,error=%s,
        lease=NULL WHERE id=%s AND lease=%s""",
        (
            state,
            error,
            key,
            lease,
        ),
    )


def lock_claim(db, claim):
    return db.execute("SELECT * FROM ai_runs WHERE id=%s AND lease=%s FOR UPDATE", claim).fetchone()


def set_timeout(db, timeout):
    db.execute("SELECT set_config('statement_timeout', %s, true)", (timeout,))


def dispatch(db, operation, key):
    db.execute(
        """UPDATE ai_runs SET state='dispatching',operation_id=%s
        WHERE id=%s""",
        (
            operation,
            key,
        ),
    )


def advance(db, step, state, data, now, key):
    db.execute(
        """UPDATE ai_runs SET step=%s,state=%s,data=%s,attempts=0,
        transitions=transitions+1,error=NULL,lease=NULL,due=%s WHERE id=%s""",
        (
            step,
            state,
            data,
            now,
            key,
        ),
    )


def fail(db, state, error, due, key):
    db.execute(
        """UPDATE ai_runs SET state=%s,error=%s,lease=NULL,due=%s WHERE id=%s""",
        (
            state,
            error,
            due,
            key,
        ),
    )
