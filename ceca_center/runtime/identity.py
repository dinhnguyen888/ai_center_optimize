"""Opaque server-side sessions and server-managed tenant memberships.

Google identity comes only from Authlib's verified OIDC claims. Email is profile
metadata, never a membership lookup or an account-linking credential.
"""

import argparse
import hashlib
import hmac
import json
import secrets
import time
from uuid import NAMESPACE_URL, uuid5

from ceca_center.auth import Registry
from ceca_center.models.schemas import ServiceError

COOKIE = "ceca_center_session"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Identity:
    def __init__(self, store):
        self.store, self.settings = store, store.settings
        self.keys = Registry(self.settings.registry)
        with store.connect() as db:
            db.execute("""
            CREATE TABLE IF NOT EXISTS web_users (
              id TEXT PRIMARY KEY, google_sub TEXT UNIQUE NOT NULL,
              email TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS memberships (
              user_id TEXT NOT NULL REFERENCES web_users(id), tenant_id TEXT NOT NULL,
              roles TEXT NOT NULL, workspaces TEXT NOT NULL, revision INTEGER NOT NULL,
              enabled INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(user_id,tenant_id));
            CREATE TABLE IF NOT EXISTS web_sessions (
              digest TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES web_users(id),
              tenant_id TEXT NOT NULL, csrf TEXT NOT NULL, expires DOUBLE PRECISION NOT NULL,
              created DOUBLE PRECISION NOT NULL);
            CREATE TABLE IF NOT EXISTS api_windows (
              bucket TEXT PRIMARY KEY, count INTEGER NOT NULL, expires DOUBLE PRECISION NOT NULL);
            """)

    def rows(self):
        return self.keys.rows() if self.settings.registry.exists() else []

    def authenticate(self, authorization):
        if (
            not authorization
            or not authorization.startswith("Bearer ")
            or len(authorization.split()) != 2
        ):
            raise ServiceError(401, "invalid_credentials")
        return self.resolve(digest(authorization[7:]))

    def resolve(self, value):
        with self.store.connect() as db:
            row = db.execute(
                """SELECT s.*,m.roles,m.workspaces,m.revision FROM web_sessions s
                JOIN web_users u ON u.id=s.user_id JOIN memberships m ON m.user_id=s.user_id
                AND m.tenant_id=s.tenant_id WHERE s.digest=%s AND s.expires>%s AND u.enabled=1 AND m.enabled=1""",
                (value, time.time()),
            ).fetchone()
        if row:
            return {
                "tenant_id": row["tenant_id"],
                "subject_id": row["user_id"],
                "role_ids": json.loads(row["roles"]),
                "allowed_company_ids": json.loads(row["workspaces"]),
                "authorization_revision": row["revision"],
                "credential_digest": value,
                "credential_source": "google_session",
                "credential_expires_at": row["expires"],
            }
        if self.settings.registry.exists():
            return self.keys.resolve(value)
        raise ServiceError(401, "invalid_credentials")

    def request_context(self, request):
        authorization = request.headers.get("authorization")
        if authorization:
            return self.authenticate(authorization)
        token = request.cookies.get(COOKIE)
        if not token:
            raise ServiceError(401, "authentication_required")
        ctx = self.resolve(digest(token))
        if ctx["credential_source"] != "google_session":
            raise ServiceError(401, "invalid_credentials")
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if request.headers.get("origin") not in {
                self.settings.public_url.rstrip("/"),
                *filter(None, self.settings.cors_origins.split(",")),
            }:
                raise ServiceError(403, "origin_required")
            with self.store.connect() as db:
                row = db.execute(
                    "SELECT csrf FROM web_sessions WHERE digest=%s",
                    (ctx["credential_digest"],),
                ).fetchone()
            if not row or not hmac.compare_digest(
                request.headers.get("x-csrf-token", ""), row["csrf"]
            ):
                raise ServiceError(403, "csrf_failed")
        return ctx

    def google_login(self, claims):
        sub = claims.get("sub")
        if (
            not isinstance(sub, str)
            or not 1 <= len(sub) <= 255
            or claims.get("email_verified") is not True
            or not isinstance(claims.get("email"), str)
        ):
            raise ServiceError(403, "verified_google_identity_required")
        domains = set(filter(None, self.settings.google_allowed_domains.split(",")))
        if domains and claims.get("hd") not in domains:
            raise ServiceError(403, "google_domain_not_allowed")
        user_id = "google:" + str(
            uuid5(NAMESPACE_URL, "https://accounts.google.com/" + sub)
        )
        tenant = "personal:" + user_id.removeprefix("google:")
        token, csrf, now = (
            secrets.token_urlsafe(48),
            secrets.token_urlsafe(32),
            time.time(),
        )
        with self.store.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(19761201)")
            db.execute(
                "INSERT INTO web_users(id,google_sub,email) VALUES(%s,%s,%s) ON CONFLICT(google_sub) DO UPDATE SET email=excluded.email",
                (user_id, sub, claims["email"]),
            )
            user = db.execute(
                "SELECT enabled FROM web_users WHERE id=%s", (user_id,)
            ).fetchone()
            if not user["enabled"]:
                raise ServiceError(403, "account_disabled")
            # Personal tenancy only. Never join organizations based on an email domain.
            db.execute(
                "INSERT INTO memberships VALUES(%s,%s,%s,%s,1,1) ON CONFLICT DO NOTHING",
                (
                    user_id,
                    tenant,
                    json.dumps(["service_user", "document_admin"]),
                    json.dumps(["default"]),
                ),
            )
            member = db.execute(
                "SELECT enabled FROM memberships WHERE user_id=%s AND tenant_id=%s",
                (user_id, tenant),
            ).fetchone()
            if not member["enabled"]:
                raise ServiceError(403, "membership_disabled")
            db.execute("DELETE FROM web_sessions WHERE expires<=%s", (now,))
            db.execute(
                "INSERT INTO web_sessions VALUES(%s,%s,%s,%s,%s,%s)",
                (
                    digest(token),
                    user_id,
                    tenant,
                    csrf,
                    now + self.settings.session_seconds,
                    now,
                ),
            )
            # Keep a bounded number of active logins per account.
            db.execute(
                "DELETE FROM web_sessions WHERE digest IN (SELECT digest FROM web_sessions WHERE user_id=%s ORDER BY created DESC OFFSET 10)",
                (user_id,),
            )
        return token

    def csrf_token(self, ctx):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT csrf FROM web_sessions WHERE digest=%s",
                (ctx["credential_digest"],),
            ).fetchone()
        if not row:
            raise ServiceError(403, "browser_session_required")
        return row[0]

    def tenants(self, ctx):
        with self.store.connect() as db:
            return [r[0] for r in db.execute(
                "SELECT tenant_id FROM memberships WHERE user_id=%s AND enabled=1",
                (ctx["subject_id"],),
            )]

    def switch_tenant(self, ctx, tenant_id):
        if ctx["credential_source"] != "google_session":
            raise ServiceError(403, "browser_session_required")
        new = secrets.token_urlsafe(48)
        with self.store.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(19761201)")
            if not db.execute(
                "SELECT 1 FROM memberships WHERE user_id=%s AND tenant_id=%s AND enabled=1",
                (ctx["subject_id"], tenant_id),
            ).fetchone():
                raise ServiceError(403, "membership_required")
            db.execute(
                "DELETE FROM web_sessions WHERE digest=%s", (ctx["credential_digest"],)
            )
            db.execute(
                "INSERT INTO web_sessions VALUES(%s,%s,%s,%s,%s,%s)",
                (
                    digest(new),
                    ctx["subject_id"],
                    tenant_id,
                    secrets.token_urlsafe(32),
                    time.time() + self.settings.session_seconds,
                    time.time(),
                ),
            )
        return new

    def revoke(self, value):
        with self.store.connect() as db:
            db.execute("DELETE FROM web_sessions WHERE digest=%s", (value,))

    def rate(self, key, maximum, seconds=60):
        now = time.time()
        bucket = digest(key) + ":" + str(int(now // seconds))
        with self.store.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(19761201)")
            db.execute("DELETE FROM api_windows WHERE expires<=%s", (now,))
            db.execute(
                "INSERT INTO api_windows VALUES(%s,1,%s) ON CONFLICT(bucket) DO UPDATE SET count=api_windows.count+1",
                (bucket, (int(now // seconds) + 1) * seconds),
            )
            count = db.execute(
                "SELECT count FROM api_windows WHERE bucket=%s", (bucket,)
            ).fetchone()[0]
        if count > maximum:
            raise ServiceError(429, "rate_limit")


def main():
    from ceca_center.models.store import Store
    from ceca_center.settings import Settings

    parser = argparse.ArgumentParser(
        description="Change an existing Google membership; never accepts roles from a public API."
    )
    parser.add_argument("--user", required=True)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--roles", required=True)
    parser.add_argument("--workspaces", required=True)
    parser.add_argument("--disable", action="store_true")
    args = parser.parse_args()
    store = Store(Settings.from_env())
    Identity(store)
    roles, spaces = args.roles.split(","), args.workspaces.split(",")
    if any(not value or len(value) > 100 for value in roles + spaces):
        parser.error("Nonempty role/workspace IDs of at most 100 characters required")
    with store.connect() as db:
        if not db.execute(
            "SELECT 1 FROM web_users WHERE id=%s", (args.user,)
        ).fetchone():
            parser.error("Unknown Google user; sign in once first")
        db.execute(
            """INSERT INTO memberships VALUES(%s,%s,%s,%s,1,%s) ON CONFLICT(user_id,tenant_id)
            DO UPDATE SET roles=excluded.roles,workspaces=excluded.workspaces,revision=memberships.revision+1,enabled=excluded.enabled""",
            (
                args.user,
                args.tenant,
                json.dumps(roles),
                json.dumps(spaces),
                int(not args.disable),
            ),
        )
        store.event(
            db,
            {
                "tenant_id": args.tenant,
                "subject_id": args.user,
                "stage": "membership_changed",
            },
            "succeeded",
        )


if __name__ == "__main__":
    main()
