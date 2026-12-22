"""PostgreSQL operations. The caller owns the transaction and checks permissions."""


def sample(db, sample_id, tenant, now):
    return db.execute(
        "SELECT s.*,r.payload FROM training_samples s JOIN requests r "
        "ON r.request_pk=s.request_pk WHERE s.sample_id=%s AND s.tenant_id=%s "
        "AND s.expires_at>%s AND s.review_state!='rejected'",
        (
            sample_id,
            tenant,
            now,
        ),
    ).fetchone()


def previous_request(db, tenant, subject, request_id):
    return db.execute(
        "SELECT request_pk,payload FROM requests WHERE tenant_id=%s "
        "AND subject_id=%s AND request_id=%s",
        (
            tenant,
            subject,
            request_id,
        ),
    ).fetchone()


def owned(db, identity, tenant, subject, table):
    key = {
        "dataset_exports": "export_id",
        "dataset_imports": "import_id",
        "dataset_releases": "release_id",
    }[table]
    return db.execute(
        f"SELECT * FROM {table} WHERE {key}=%s AND tenant_id=%s AND subject_id=%s",
        (
            identity,
            tenant,
            subject,
        ),
    ).fetchone()


def samples_for_export(db, tenant, company, state, now, since, until, limit):
    return db.execute(
        "SELECT sample_id FROM training_samples WHERE tenant_id=%s AND "
        "company_id=%s "
        "AND review_state=%s AND expires_at>%s AND created_at>=%s AND "
        "created_at<=%s "
        "ORDER BY created_at,sample_id LIMIT %s",
        (
            tenant,
            company,
            state,
            now,
            since,
            until,
            limit,
        ),
    ).fetchall()


def trace(db, request_pk):
    return db.execute(
        "SELECT event_id,timestamp,span_id,parent_span_id,event,metadata "
        "FROM trace_events WHERE request_pk=%s ORDER BY seq LIMIT 201",
        (request_pk,),
    ).fetchall()


def export_count(db, tenant, subject, now):
    return db.execute(
        "SELECT count(*) FROM dataset_exports WHERE tenant_id=%s "
        "AND subject_id=%s AND expires_at>%s",
        (
            tenant,
            subject,
            now,
        ),
    ).fetchone()


def create_export(db, export_id, tenant, subject, created, expires, entries):
    db.execute(
        "INSERT INTO dataset_exports VALUES(%s,%s,%s,%s,%s,%s)",
        (
            export_id,
            tenant,
            subject,
            created,
            expires,
            entries,
        ),
    )


def import_count(db, tenant, subject, now):
    return db.execute(
        "SELECT count(*) FROM dataset_imports WHERE tenant_id=%s "
        "AND subject_id=%s AND expires_at>%s",
        (
            tenant,
            subject,
            now,
        ),
    ).fetchone()


def create_import(
    db, identity, export_id, tenant, subject, created, expires, state, digest, reviewed
):
    db.execute(
        "INSERT INTO dataset_imports VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            identity,
            export_id,
            tenant,
            subject,
            created,
            expires,
            state,
            digest,
            reviewed,
        ),
    )


def commit_import(db, identity):
    db.execute("UPDATE dataset_imports SET state='committed' WHERE import_id=%s", (identity,))


def lock_dataset(db):
    db.execute("SELECT pg_advisory_xact_lock(19761201)")


def release_by_purpose(db, identity, purpose):
    return db.execute(
        "SELECT release_id FROM dataset_releases WHERE import_id=%s AND purpose=%s",
        (
            identity,
            purpose,
        ),
    ).fetchone()


def release_count(db, tenant):
    return db.execute(
        "SELECT count(*) FROM dataset_releases WHERE tenant_id=%s", (tenant,)
    ).fetchone()


def create_release(db, release_id, identity, purpose, tenant, subject, created, content):
    db.execute(
        "INSERT INTO dataset_releases VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (
            release_id,
            identity,
            purpose,
            tenant,
            subject,
            created,
            content,
        ),
    )


def expire_samples(db, now):
    db.execute("DELETE FROM training_samples WHERE expires_at<=%s", (now,))


def expire_exports(db, now):
    db.execute("DELETE FROM dataset_exports WHERE expires_at<=%s", (now,))


def expire_imports(db, now):
    db.execute("DELETE FROM dataset_imports WHERE expires_at<=%s", (now,))


def releases(db):
    return db.execute("SELECT release_id,content FROM dataset_releases").fetchall()


def approved_sample(db, sample_id, now):
    return db.execute(
        "SELECT 1 FROM training_samples WHERE sample_id=%s "
        "AND expires_at>%s "
        "AND review_state!='rejected'",
        (
            sample_id,
            now,
        ),
    ).fetchone()


def delete_release(db, release_id):
    db.execute("DELETE FROM dataset_releases WHERE release_id=%s", (release_id,))
