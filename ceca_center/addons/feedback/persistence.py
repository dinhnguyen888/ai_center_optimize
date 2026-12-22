"""PostgreSQL operations. The caller owns the transaction and checks permissions."""


def successful_conversation(db, turn_id):
    return db.execute(
        "SELECT conversation_id FROM chat_turns WHERE id=%s AND state='succeeded'", (turn_id,)
    ).fetchone()


def upsert_feedback(db, turn_id, rating, correction, consent, created):
    db.execute(
        "INSERT INTO chat_feedback VALUES(%s,%s,%s,%s,0,%s) ON CONFLICT(turn_id) DO UPDATE SET rating=excluded.rating,correction=excluded.correction,consent=excluded.consent,reviewed=0,created=excluded.created",
        (
            turn_id,
            rating,
            correction,
            consent,
            created,
        ),
    )
