"""PostgreSQL operations. The caller owns the transaction and checks permissions."""


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS conversations (
        id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,
        workspace TEXT NOT NULL,created DOUBLE PRECISION NOT NULL,expires DOUBLE PRECISION NOT NULL,
        active_run TEXT,lease_until DOUBLE PRECISION,agent_name TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS conversation_owner ON conversations(tenant,owner,created);
        ALTER TABLE conversations ADD COLUMN IF NOT EXISTS agent_name TEXT NOT NULL DEFAULT '';
        CREATE TABLE IF NOT EXISTS chat_turns (
        id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        request_id TEXT NOT NULL,question TEXT NOT NULL,answer TEXT,sources TEXT NOT NULL DEFAULT '[]',
        state TEXT NOT NULL,created DOUBLE PRECISION NOT NULL,error TEXT,rag INTEGER NOT NULL DEFAULT 0,input_messages TEXT NOT NULL DEFAULT '[]',
        UNIQUE(conversation_id,request_id));
        CREATE TABLE IF NOT EXISTS chat_feedback (
        turn_id TEXT PRIMARY KEY REFERENCES chat_turns(id) ON DELETE CASCADE,
        rating INTEGER NOT NULL,correction TEXT NOT NULL,consent INTEGER NOT NULL,
        reviewed INTEGER NOT NULL DEFAULT 0,created DOUBLE PRECISION NOT NULL);""")


def owned_conversation(db, key, tenant, owner, now):
    return db.execute(
        "SELECT * FROM conversations WHERE id=%s AND tenant=%s AND owner=%s AND expires>%s",
        (
            key,
            tenant,
            owner,
            now,
        ),
    ).fetchone()


def successful_turns(db, key):
    return db.execute(
        "SELECT * FROM chat_turns WHERE conversation_id=%s AND state='succeeded' ORDER BY created DESC LIMIT 20",
        (key,),
    )


def agent_for_conversation(db, key):
    return db.execute("SELECT agent_name FROM conversations WHERE id=%s", (key,)).fetchone()


def has_turns(db, key):
    return db.execute(
        "SELECT 1 FROM chat_turns WHERE conversation_id=%s LIMIT 1", (key,)
    ).fetchone()


def set_agent(db, agent, key):
    db.execute(
        "UPDATE conversations SET agent_name=%s WHERE id=%s",
        (
            agent,
            key,
        ),
    )


def turn_by_request(db, key, request_id):
    return db.execute(
        "SELECT * FROM chat_turns WHERE conversation_id=%s AND request_id=%s",
        (
            key,
            request_id,
        ),
    ).fetchone()


def expire_runs(db, now):
    db.execute(
        "UPDATE chat_turns SET state='failed',error='lease_expired' WHERE state='running' AND id IN (SELECT active_run FROM conversations WHERE lease_until<=%s)",
        (now,),
    )


def active_count(db, now):
    return db.execute(
        "SELECT count(*) FROM conversations WHERE active_run IS NOT NULL AND lease_until>%s", (now,)
    ).fetchone()


def take_lease(db, run_id, until, key):
    db.execute(
        "UPDATE conversations SET active_run=%s,lease_until=%s WHERE id=%s",
        (
            run_id,
            until,
            key,
        ),
    )


def create_turn(db, run_id, key, request_id, question, now, rag, messages):
    db.execute(
        "INSERT INTO chat_turns(id,conversation_id,request_id,question,state,created,rag,input_messages) VALUES(%s,%s,%s,%s,'running',%s,%s,%s)",
        (
            run_id,
            key,
            request_id,
            question,
            now,
            rag,
            messages,
        ),
    )


def current_lease(db, key):
    return db.execute(
        "SELECT active_run,lease_until FROM conversations WHERE id=%s", (key,)
    ).fetchone()


def complete_turn(db, answer, sources, turn_id):
    db.execute(
        "UPDATE chat_turns SET answer=%s,sources=%s,state='succeeded' WHERE id=%s",
        (
            answer,
            sources,
            turn_id,
        ),
    )


def fail_turn(db, code, turn_id):
    db.execute(
        "UPDATE chat_turns SET state='failed',error=%s WHERE id=%s AND state='running'",
        (
            code,
            turn_id,
        ),
    )


def release_lease(db, key, turn_id):
    db.execute(
        "UPDATE conversations SET active_run=NULL,lease_until=NULL WHERE id=%s AND active_run=%s",
        (
            key,
            turn_id,
        ),
    )


def delete_expired(db, now):
    db.execute("DELETE FROM conversations WHERE expires<=%s", (now,))


def conversation_count(db, tenant, owner, now):
    return db.execute(
        "SELECT count(*) FROM conversations WHERE tenant=%s AND owner=%s AND expires>%s",
        (
            tenant,
            owner,
            now,
        ),
    ).fetchone()


def lock_chat(db):
    db.execute("SELECT pg_advisory_xact_lock(19761201)")


def lock_owned_conversation(db, key, tenant, workspace, owner):
    return db.execute(
        """SELECT active_run,lease_until FROM conversations
        WHERE id=%s AND tenant=%s AND workspace=%s AND owner=%s FOR UPDATE""",
        (
            key,
            tenant,
            workspace,
            owner,
        ),
    ).fetchone()
