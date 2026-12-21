import json
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from ceca_center.delegation import secret, sign
from ceca_center.models.schemas import ServiceError
from ceca_center.services.adapters.mcp_config import mcp_server

WRITE_TOOLS = frozenset(
    {
        "odoo_create_draft",
        "odoo_update_draft",
        "odoo_delete_draft",
        "odoo_add_order_line",
        "odoo_update_order_line",
        "odoo_delete_order_line",
        "odoo_send_quotation",
    }
)


def call(settings, ctx, company, tool, arguments, action_id, seconds):
    if not ctx.get("odoo_uid"):
        raise ServiceError(503, "odoo_not_configured")
    try:
        server = mcp_server(settings, "odoo")
        if tool not in server["tools"]:
            raise ServiceError(403, "mcp_tool_disabled")
        path = Path(server["key_file"])
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise ServiceError(503, "mcp_key_permissions")
        key = path.read_text().strip()
        now = int(time.time())
        envelope = {
            "aud": "odoo-mcp",
            "iat": now,
            "exp": now + 300,
            "uid": ctx["odoo_uid"],
            "company_id": int(company),
            "tenant_id": ctx["tenant_id"],
            "action_id": action_id,
            "tool": tool,
            "arguments": arguments,
        }
        proof = sign(envelope, secret(settings.delegation_secret))
        payload = {
            "jsonrpc": "2.0",
            "id": action_id,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
        request = Request(
            server["url"],
            data=json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + key,
                "X-AI-Action": proof,
            },
        )
        with build_opener(ProxyHandler({})).open(
            request, timeout=max(0.01, min(seconds, 30))
        ) as response:
            raw = response.read(131073)
        if len(raw) > 131072:
            raise ServiceError(503, "odoo_result_limit")
        value = json.loads(raw)
        if value.get("error"):
            raise ServiceError(
                403 if value["error"].get("code") == "forbidden" else 422,
                "odoo_tool_rejected",
            )
        result = value["result"]
        if result.get("isError"):
            raise ServiceError(422, "odoo_tool_rejected")
        return result.get("structuredContent", result)
    except ServiceError:
        raise
    except HTTPError as error:
        if error.code in (400, 401, 403, 404, 409, 413, 422, 429):
            raise ServiceError(error.code, "odoo_tool_rejected") from None
        raise ServiceError(
            503,
            "outcome_unknown" if tool in WRITE_TOOLS else "odoo_unavailable",
        ) from None
    except (OSError, ValueError, TypeError, KeyError):
        raise ServiceError(
            503,
            "outcome_unknown" if tool in WRITE_TOOLS else "odoo_unavailable",
        ) from None
