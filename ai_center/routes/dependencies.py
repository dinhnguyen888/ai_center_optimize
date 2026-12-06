"""Per-request identity dependencies; models never supply actor permissions."""

from fastapi import Request, Header
from ai_center.delegation import actor_context


def context(request: Request, authorization: str | None = Header(default=None)):
    """Reload the registered key and signed actor for every HTTP request.

    Credentials are used transiently. The returned context intersects current
    bridge grants with signed Odoo roles; untrusted JSON cannot elevate access.
    """
    state = request.app.state
    ctx = actor_context(
        state.registry.authenticate(authorization),
        request.headers.get("x-ai-actor"),
        state.settings,
    )
    request.state.context = ctx
    return ctx
