import os
from uuid import uuid4

import psycopg
from psycopg.conninfo import make_conninfo


def isolated_database(test):
    url = os.environ["AI_TEST_DATABASE_URL"]
    schema = "test_" + uuid4().hex
    with psycopg.connect(url) as db:
        db.execute(f"CREATE SCHEMA {schema}")

    def cleanup():
        with psycopg.connect(url) as db:
            db.execute(f"DROP SCHEMA {schema} CASCADE")

    test.addCleanup(cleanup)
    return make_conninfo(url, options=f"-c search_path={schema}")
