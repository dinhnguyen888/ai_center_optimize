"""Signed MCP tools for current-user Sales reads and draft-only writes.

MCP is Model Context Protocol. Bearer authentication identifies an approved bridge;
a short-lived HMAC binds actor, company, arguments and action ID. Actual ORM calls
run as that user, never as an unrestricted service administrator.
"""

import base64
import hashlib
import hmac
import json
import time

from odoo import api, http
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request


class MCPController(http.Controller):
    """Dispatch a fixed tool allowlist and commit its execution receipt atomically."""

    @http.route(
        "/ai_intergration/mcp", type="http", auth="bearer", methods=["POST"], csrf=False
    )
    def mcp(self, **kwargs):
        """Verify bridge, signed action and current actor before any business access.

        Returns JSON-RPC content only after controller success; Odoo commits the
        transaction with the response. Reusing an ID with different arguments is a
        conflict. Permission/validation failures roll back the savepoint and do not
        create a false successful execution row.
        """
        message = request.get_json_data()
        action = None
        try:
            if not request.env.user.has_group("ai_intergration.group_ai_bridge"):
                raise AccessError("forbidden")
            config = request.env["ai.service"]._configuration()
            proof = request.httprequest.headers.get("X-AI-Action", "")
            if len(proof) > 16384:
                raise AccessError("forbidden")
            body, signature = proof.split(".")
            expected = hmac.new(
                config["secret"].encode(), body.encode(), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise AccessError("forbidden")
            action = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            now = time.time()
            if (
                action["aud"] != "odoo-mcp"
                or action["tenant_id"] != config["tenant"]
                or not now - 300 <= action["iat"] <= now + 30
                or not now < action["exp"] <= action["iat"] + 300
            ):
                raise AccessError("forbidden")
            params = message["params"]
            if (
                message.get("method") != "tools/call"
                or message.get("id") != action["action_id"]
                or params["name"] != action["tool"]
                or params.get("arguments", {}) != action["arguments"]
            ):
                raise AccessError("forbidden")
            user = request.env["res.users"].browse(int(action["uid"])).exists()
            company = request.env["res.company"].browse(int(action["company_id"]))
            if (
                not user
                or user.id == 1
                or not user.active
                or not user.has_group("base.group_user")
                or company not in user.company_ids
            ):
                raise AccessError("forbidden")
            env = api.Environment(
                request.env.cr,
                user.id,
                dict(request.env.context, allowed_company_ids=[company.id]),
            )
            if not env.user.has_group("sales_team.group_sale_salesman"):
                raise AccessError("forbidden")
            canonical = json.dumps(
                {
                    "tool": action["tool"],
                    "arguments": action["arguments"],
                    "uid": user.id,
                    "company": company.id,
                },
                sort_keys=True,
            )
            args_hash = hashlib.sha256(canonical.encode()).hexdigest()
            ledger = request.env["ai.tool.execution"]
            with request.env.cr.savepoint():
                # Transaction-scoped advisory locking serializes a replay of the same action.
                request.env.cr.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    (action["action_id"],),
                )
                previous = ledger.search(
                    [("action_id", "=", action["action_id"])], limit=1
                )
                if previous:
                    if previous.arguments_hash != args_hash:
                        raise ValidationError("action_conflict")
                    data = json.loads(previous.result)
                    if env["sale.order"]._ai_is_read_tool(action["tool"]):
                        # Read receipts must revalidate their own product/stock/invoice model ACLs.
                        data = env["sale.order"]._ai_tool(
                            action["tool"], action["arguments"], company.id
                        )
                    elif action["tool"] == "odoo_delete_draft":
                        if not env.user.has_group("sales_team.group_sale_manager"):
                            raise AccessError("forbidden")
                        env["sale.order"].check_access("unlink")
                    else:
                        # A receipt must not disclose orders after record permissions change.
                        ids = [row["id"] for row in data.get("records", [])]
                        orders = env["sale.order"].browse(ids).exists()
                        orders.check_access("read")
                        if len(orders) != len(ids) or any(
                            order.company_id != company for order in orders
                        ):
                            raise AccessError("forbidden")
                        line_ids = [row["id"] for row in data.get("lines", [])]
                        if line_ids:
                            lines = env["sale.order.line"].browse(line_ids).exists()
                            lines.check_access("read")
                            if len(lines) != len(line_ids) or any(
                                line.order_id not in orders for line in lines
                            ):
                                raise AccessError("forbidden")
                            lines.read(
                                [
                                    "product_id",
                                    "product_uom_qty",
                                    "product_uom",
                                    "price_unit",
                                    "discount",
                                ]
                            )
                else:
                    data = env["sale.order"]._ai_tool(
                        action["tool"], action["arguments"], company.id
                    )
                    ledger.create(
                        {
                            "action_id": action["action_id"],
                            "user_id": user.id,
                            "company_id": company.id,
                            "tool": action["tool"],
                            "arguments_hash": args_hash,
                            "result": json.dumps(data),
                        }
                    )
            result = {
                "content": [{"type": "text", "text": json.dumps(data)}],
                "structuredContent": data,
                "isError": False,
            }
            return request.make_json_response(
                {"jsonrpc": "2.0", "id": message.get("id"), "result": result}
            )
        except (
            AccessError,
            UserError,
            ValidationError,
            ValueError,
            KeyError,
            TypeError,
        ):
            return request.make_json_response(
                {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "error": {"code": "forbidden", "message": "Tool rejected"},
                },
                status=403,
            )
