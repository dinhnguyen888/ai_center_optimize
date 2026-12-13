from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ai_center.delegation import actor_context

bearer = HTTPBearer(auto_error=False)


def context(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    x_ai_actor: str | None = Header(default=None),
):
    state = request.app.state
    ctx = actor_context(
        state.registry.authenticate(request.headers.get("authorization")),
        x_ai_actor,
        state.settings,
    )
    request.state.context = ctx
    return ctx
