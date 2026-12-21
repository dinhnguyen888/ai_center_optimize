from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from ceca_center.models.schemas import ServiceError
from ceca_center.runtime.identity import COOKIE, digest


class TenantSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = Field(min_length=1, max_length=200)


def router(app):
    routes = APIRouter(tags=["Identity"])
    identity, settings = app.state.registry, app.state.settings
    oauth = None
    if settings.google_client_id:
        from authlib.integrations.starlette_client import OAuth

        oauth = OAuth()
        oauth.register(
            name="google",
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret,
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            client_kwargs={
                "scope": "openid email profile",
                "code_challenge_method": "S256",
            },
        )
    app.state.oauth = oauth

    def cookie(response, token):
        response.set_cookie(
            COOKIE,
            token,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
            path="/",
            max_age=settings.session_seconds,
        )
        return response

    @routes.get("/auth/google/login")
    async def login(request: Request):
        if oauth is None:
            raise ServiceError(503, "google_login_not_configured")
        identity.rate(
            "google:" + (request.client.host if request.client else "unknown"), 10
        )
        request.session.clear()
        return await oauth.google.authorize_redirect(
            request, settings.public_url.rstrip("/") + "/auth/google/callback"
        )

    @routes.get("/auth/google/callback")
    async def callback(request: Request):
        if oauth is None:
            raise ServiceError(503, "google_login_not_configured")
        from authlib.integrations.base_client.errors import OAuthError

        try:
            # Authlib validates one-use state, OIDC nonce, JWKS signature, issuer,
            # audience and expiry. Never use an unverified JWT payload as identity.
            token = await oauth.google.authorize_access_token(request)
            claims = token.get("userinfo")
            if not claims or claims.get("iss") not in {
                "https://accounts.google.com",
                "accounts.google.com",
            }:
                raise ServiceError(403, "invalid_google_identity")
            previous = request.cookies.get(COOKIE)
            session = identity.google_login(claims)
            if previous:
                identity.revoke(digest(previous))
            return cookie(
                JSONResponse(
                    {
                        "authenticated": True,
                        "message": "Đăng nhập thành công. Bạn có thể trở lại ứng dụng.",
                    }
                ),
                session,
            )
        except OAuthError:
            raise ServiceError(400, "google_login_failed") from None
        finally:
            request.session.clear()

    @routes.get("/auth/session")
    def session(request: Request):
        ctx = identity.request_context(request)
        value = {
            "user_id": ctx["subject_id"],
            "tenant_id": ctx["tenant_id"],
            "roles": ctx["role_ids"],
            "workspace_ids": ctx["allowed_company_ids"],
            "expires_at": ctx["credential_expires_at"],
        }
        if ctx["credential_source"] == "google_session":
            with app.state.store.connect() as db:
                value["csrf_token"] = db.execute(
                    "SELECT csrf FROM web_sessions WHERE digest=%s",
                    (ctx["credential_digest"],),
                ).fetchone()[0]
        return JSONResponse(value, headers={"Cache-Control": "no-store"})

    @routes.post("/auth/logout")
    def logout(request: Request):
        ctx = identity.request_context(request)
        if ctx["credential_source"] == "google_session":
            identity.revoke(ctx["credential_digest"])
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(
            COOKIE,
            path="/",
            secure=settings.cookie_secure,
            httponly=True,
            samesite="lax",
        )
        return response

    @routes.get("/auth/tenants")
    def tenants(request: Request):
        ctx = identity.request_context(request)
        if ctx["credential_source"] != "google_session":
            raise ServiceError(403, "browser_session_required")
        with app.state.store.connect() as db:
            return {
                "tenants": [
                    r[0]
                    for r in db.execute(
                        "SELECT tenant_id FROM memberships WHERE user_id=%s AND enabled=1",
                        (ctx["subject_id"],),
                    )
                ]
            }

    @routes.post("/auth/tenant")
    def switch(body: TenantSwitch, request: Request):
        import secrets
        import time

        ctx = identity.request_context(request)
        if ctx["credential_source"] != "google_session":
            raise ServiceError(403, "browser_session_required")
        new = secrets.token_urlsafe(48)
        with app.state.store.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(19761201)")
            if not db.execute(
                "SELECT 1 FROM memberships WHERE user_id=%s AND tenant_id=%s AND enabled=1",
                (ctx["subject_id"], body.tenant_id),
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
                    body.tenant_id,
                    secrets.token_urlsafe(32),
                    time.time() + settings.session_seconds,
                    time.time(),
                ),
            )
        return cookie(JSONResponse({"tenant_id": body.tenant_id}), new)

    return routes
