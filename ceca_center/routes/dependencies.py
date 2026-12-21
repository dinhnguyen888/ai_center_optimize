from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ceca_center.delegation import actor_context

bearer = HTTPBearer(auto_error=False)
credential_dependency = Depends(bearer)


def context(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = credential_dependency,
    x_ai_actor: str | None = Header(default=None),
):
    state = request.app.state
    if state.settings.profile == "generic":
        # The boundary authenticates API keys or opaque browser sessions and
        # verifies CSRF before any endpoint is entered.
        return request.state.context
    ctx = actor_context(
        state.registry.authenticate(request.headers.get("authorization")),
        x_ai_actor,
        state.settings,
    )
    request.state.context = ctx
    return ctx
