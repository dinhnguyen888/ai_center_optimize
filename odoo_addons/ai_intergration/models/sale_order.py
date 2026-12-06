"""Allowlisted AI Sales tools using normal Odoo ORM authorization.

AI proposes tool arguments; deterministic validation limits changes to sale-order
drafts and specific fields. Draft deletion requires a manager. No tool can confirm
orders, post accounting entries, select arbitrary models or bypass record rules.
"""

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class SaleOrder(models.Model):
    """Implement MCP tools on the existing sale.order model without copying ORM logic."""

    _inherit = "sale.order"

    @api.model
    def _ai_tool(self, tool, arguments, company_id):
        """Read an exact order or create/update a draft in the actor's active company.

        arguments contain only reviewed fields. Returns primitive confirmed record
        metadata. Runs in the delegated user's environment; normal ACL, record rules,
        partner checks and business constraints still apply. No sudo or retry occurs.
        """
        if company_id != self.env.company.id or not self.env.user.has_group(
            "sales_team.group_sale_salesman"
        ):
            raise AccessError(_("Sales access is required."))
        if not isinstance(arguments, dict):
            raise ValidationError(_("Invalid AI tool arguments."))
        if tool in ("odoo_read", "odoo_search"):
            domain = [("company_id", "=", company_id)]
            if tool == "odoo_read":
                if (
                    set(arguments) == {"order_id"}
                    and isinstance(arguments["order_id"], int)
                    and not isinstance(arguments["order_id"], bool)
                    and arguments["order_id"] > 0
                ):
                    domain.append(("id", "=", arguments["order_id"]))
                elif (
                    set(arguments) == {"name"}
                    and isinstance(arguments["name"], str)
                    and 0 < len(arguments["name"]) <= 100
                ):
                    domain.append(("name", "=", arguments["name"]))
                else:
                    raise ValidationError(
                        _("Provide exactly one order ID or exact name.")
                    )
                orders = self.search(domain, limit=1)
                if not orders:
                    raise AccessError(_("The sale order is not accessible."))
                result = self._ai_records(orders, include_lines=True)
                return {"records": result}
            return self._ai_search(arguments, company_id)
        if tool == "odoo_delete_draft":
            if (
                set(arguments) != {"order_id"}
                or type(arguments["order_id"]) is not int
                or arguments["order_id"] <= 0
            ):
                raise ValidationError(_("A positive order ID is required."))
            if not self.env.user.has_group("sales_team.group_sale_manager"):
                raise AccessError(
                    _("Only a Sales manager can delete a draft through AI.")
                )
            order = self.browse(arguments["order_id"]).exists()
            order.check_access("unlink")
            if not order or order.company_id.id != company_id or order.state != "draft":
                raise AccessError(_("Only an accessible draft can be deleted."))
            record = {
                "id": order.id,
                "name": order.name,
                "company_id": company_id,
                "deleted": True,
            }
            order.unlink()
            return {"records": [record], "committed_action": tool}
        if tool not in ("odoo_create_draft", "odoo_update_draft"):
            raise ValidationError(_("Unknown AI tool."))
        if set(arguments) - {
            "order_id",
            "partner_id",
            "client_order_ref",
            "note",
            "lines",
        }:
            raise ValidationError(_("This field cannot be changed by AI."))
        lines = arguments.get("lines", [])
        if (
            not isinstance(lines, list)
            or len(lines) > 20
            or (tool != "odoo_create_draft" and "lines" in arguments)
        ):
            raise ValidationError(_("Only new drafts accept up to 20 initial lines."))
        line_values = [self._ai_line_values(line) for line in lines]
        values = {k: v for k, v in arguments.items() if k not in ("order_id", "lines")}
        for key in ("order_id", "partner_id"):
            if key in arguments and (
                type(arguments[key]) is not int or arguments[key] <= 0
            ):
                raise ValidationError(_("Record IDs must be positive integers."))
        if tool == "odoo_update_draft" and not values:
            raise ValidationError(_("Provide at least one field to update."))
        for name, bound in [("client_order_ref", 200), ("note", 4000)]:
            if name in values and (
                not isinstance(values[name], str) or len(values[name]) > bound
            ):
                raise ValidationError(_("Invalid AI field value."))
        if "partner_id" in values:
            partner = self.env["res.partner"].browse(int(values["partner_id"])).exists()
            partner.check_access("read")
            if not partner or (
                partner.company_id and partner.company_id.id != company_id
            ):
                raise AccessError(_("The partner is not accessible."))
        if tool == "odoo_create_draft":
            if "order_id" in arguments or not values.get("partner_id"):
                raise ValidationError(_("A partner is required for a new draft."))
            order = self.create(
                dict(
                    values,
                    company_id=company_id,
                    state="draft",
                    order_line=[fields.Command.create(line) for line in line_values],
                )
            )
        else:
            order = self.browse(int(arguments.get("order_id", 0))).exists()
            order.check_access("write")
            if not order or order.company_id.id != company_id or order.state != "draft":
                raise AccessError(_("Only an accessible draft can be changed."))
            order.write(values)
        return {
            "records": order.read(
                ["name", "state", "partner_id", "company_id", "client_order_ref"]
            ),
            "committed_action": tool,
        }

    @api.model
    def _ai_records(self, orders, include_lines=False):
        """Return reviewed JSON-safe sale.order fields under the current actor ACL.

        Dates use Odoo's UTC/date string format. Detail reads include at most 100
        visible order lines and expose truncation, never silently inventing totals.
        This serializer grants no extra access and does not mutate records.
        """
        records = orders.read(
            [
                "name",
                "state",
                "partner_id",
                "company_id",
                "user_id",
                "client_order_ref",
                "note",
                "date_order",
                "validity_date",
                "amount_untaxed",
                "amount_tax",
                "amount_total",
                "currency_id",
            ]
        )
        for record, order in zip(records, orders):
            record["date_order"] = (
                fields.Datetime.to_string(record["date_order"])
                if record["date_order"]
                else False
            )
            record["validity_date"] = (
                fields.Date.to_string(record["validity_date"])
                if record["validity_date"]
                else False
            )
            if include_lines:
                lines = order.order_line
                record["order_lines"] = lines[:100].read(
                    [
                        "product_id",
                        "name",
                        "product_uom_qty",
                        "product_uom",
                        "price_unit",
                        "discount",
                        "tax_id",
                        "price_subtotal",
                        "price_total",
                    ]
                )
                record["lines_truncated"] = len(lines) > 100
        return records
