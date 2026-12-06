"""Bounded Sales-linked Stock, invoice, pricelist and quotation tools.

MCP proposes operations, while the signed actor's ORM rules authorize every row.
Forecast stock is not immediately free stock; invoice settlement is not proof of
cash collected. This module never exposes customer debt or credit limits.
"""

import math
from datetime import datetime, time, timedelta

import pytz
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

READ_TOOLS = frozenset(
    {
        "odoo_read",
        "odoo_search",
        "odoo_delivery_status",
        "odoo_invoice_status",
        "odoo_stock",
        "odoo_product_search",
        "odoo_partner_search",
        "odoo_pricelist",
        "odoo_price_history",
    }
)
CONTEXT_TOOLS = READ_TOOLS - {"odoo_read", "odoo_search"} | {
    "odoo_add_order_line",
    "odoo_update_order_line",
    "odoo_delete_order_line",
    "odoo_send_quotation",
}


def keys(arguments, allowed, required=()):
    """Reject unknown/missing values at the independently authenticated Odoo boundary."""
    if (
        not isinstance(arguments, dict)
        or set(arguments) - set(allowed)
        or set(required) - set(arguments)
    ):
        raise ValidationError(_("Invalid tool arguments."))


def identifier(value):
    """Reject booleans, strings and nonpositive record IDs before browsing."""
    if type(value) is not int or value <= 0:
        raise ValidationError(_("A positive record ID is required."))
    return value


def number(value, maximum=None, positive=False):
    """Keep NaN/infinity and out-of-range numeric mutations outside the ORM."""
    if (
        type(value) not in (int, float)
        or not math.isfinite(value)
        or value < 0
        or (positive and value == 0)
        or (maximum is not None and value > maximum)
    ):
        raise ValidationError(_("Invalid numeric tool value."))
    return value


class SaleOrderContext(models.Model):
    """Reuse base business methods and normal actor access; do not confirm transfers."""

    _inherit = "sale.order"

    @api.model
    def _ai_is_read_tool(self, tool):
        """Read replays recheck source-model ACLs instead of assuming all IDs are SOs."""
        return tool in READ_TOOLS

    @api.model
    def _ai_order(self, order_id, write=False):
        """Resolve an existing order only in the delegated actor's active company."""
        order = self.browse(identifier(order_id)).exists()
        order.check_access("write" if write else "read")
        if not order or order.company_id != self.env.company:
            raise AccessError(_("The sale order is not accessible."))
        return order

    @api.model
    def _ai_product(self, product_id):
        """Resolve a saleable product without crossing company or record permissions."""
        product = self.env["product.product"].browse(identifier(product_id)).exists()
        product.check_access("read")
        if (
            not product
            or not product.sale_ok
            or (product.company_id and product.company_id != self.env.company)
        ):
            raise AccessError(_("The product is not accessible for Sales."))
        return product

    @api.model
    def _ai_partner(self, partner_id):
        """Resolve one permitted partner before querying related pricing/history."""
        partner = self.env["res.partner"].browse(identifier(partner_id)).exists()
        partner.check_access("read")
        if not partner or (
            partner.company_id and partner.company_id != self.env.company
        ):
            raise AccessError(_("The customer is not accessible."))
        return partner

    @api.model
    def _ai_line_values(self, values):
        """Use Odoo precompute for product description, taxes, unit and pricelist price."""
        keys(
            values,
            {"product_id", "quantity", "price_unit", "discount"},
            {"product_id", "quantity"},
        )
        product = self._ai_product(values["product_id"])
        result = {
            "product_id": product.id,
            "product_uom_qty": number(values["quantity"], positive=True),
        }
        for name in ("price_unit", "discount"):
            if name in values:
                result[name] = number(values[name], 100 if name == "discount" else None)
        return result

    @api.model
    def _ai_search(self, arguments, company_id):
        """Apply a bounded reviewed domain with dates interpreted in the actor timezone."""
        keys(
            arguments,
            {
                "name",
                "partner_id",
                "partner_name",
                "state",
                "limit",
                "offset",
                "quotation",
                "period",
                "date_from",
                "date_to",
                "confirmed_older_than_days",
                "pending_delivery_or_invoice",
            },
        )
        domain = [("company_id", "=", company_id)]
        limit, offset = arguments.get("limit", 20), arguments.get("offset", 0)
        if (
            type(limit) is not int
            or not 1 <= limit <= 50
            or type(offset) is not int
            or not 0 <= offset <= 10000
        ):
            raise ValidationError(_("Invalid sale order pagination."))
        for name in ("name", "partner_name"):
            if name in arguments:
                value = arguments[name]
                if not isinstance(value, str) or not 1 <= len(value) <= 100:
                    raise ValidationError(_("Invalid name filter."))
                domain.append(
                    (
                        "partner_id.name" if name == "partner_name" else "name",
                        "ilike",
                        value,
                    )
                )
        if "partner_id" in arguments:
            domain.append(("partner_id", "=", identifier(arguments["partner_id"])))
        if "state" in arguments:
            if arguments["state"] not in ("draft", "sent", "sale", "cancel"):
                raise ValidationError(_("Invalid sale order state."))
            domain.append(("state", "=", arguments["state"]))
        for name in ("quotation", "pending_delivery_or_invoice"):
            if name in arguments and type(arguments[name]) is not bool:
                raise ValidationError(_("Invalid filter flag."))
        if arguments.get("quotation"):
            domain.append(("state", "in", ["draft", "sent"]))
        period = arguments.get("period")
        timezone = pytz.timezone(self.env.user.tz or "UTC")
        today = pytz.utc.localize(fields.Datetime.now()).astimezone(timezone).date()
        start = end = None
        if period:
            if (
                period not in ("this_month", "last_month")
                or arguments.get("date_from")
                or arguments.get("date_to")
            ):
                raise ValidationError(
                    _("Choose one valid period or an explicit date range.")
                )
            first = today.replace(day=1)
            after = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
            start, end = (
                (first, after)
                if period == "this_month"
                else ((first - timedelta(days=1)).replace(day=1), first)
            )
        else:
            for name in ("date_from", "date_to"):
                if arguments.get(name):
                    value = arguments[name]
                    if not isinstance(value, str) or len(value) != 10:
                        raise ValidationError(_("Use ISO dates YYYY-MM-DD."))
                    parsed = fields.Date.to_date(value)
                    if name == "date_from":
                        start = parsed
                    else:
                        end = parsed + timedelta(days=1)
        if start and end and start >= end:
            raise ValidationError(_("Invalid date range."))
        for operator, value in [(">=", start), ("<", end)]:
            if value:
                utc = (
                    timezone.localize(datetime.combine(value, time.min))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                )
                domain.append(("date_order", operator, fields.Datetime.to_string(utc)))
        if arguments.get("confirmed_older_than_days") is not None:
            days = arguments["confirmed_older_than_days"]
            if type(days) is not int or not 1 <= days <= 365:
                raise ValidationError(_("Invalid day threshold."))
            domain.extend(
                [
                    ("state", "=", "sale"),
                    (
                        "date_order",
                        "<",
                        fields.Datetime.to_string(
                            fields.Datetime.now() - timedelta(days=days)
                        ),
                    ),
                ]
            )
        if arguments.get("pending_delivery_or_invoice"):
            domain.extend(
                [
                    "|",
                    ("delivery_status", "in", ["pending", "started", "partial"]),
                    ("invoice_status", "!=", "invoiced"),
                ]
            )
        orders = self.search(domain, order="id desc", limit=limit + 1, offset=offset)
        return {
            "records": self._ai_records(orders[:limit]),
            "has_more": len(orders) > limit,
            "offset": offset,
            "date_timezone": timezone.zone,
            "filter_scope": "accessible company orders; pending delivery uses stored delivery_status",
        }

    @api.model
    def _ai_tool(self, tool, arguments, company_id):
        """Dispatch only reviewed linked-record operations under normal ORM security."""
        if tool not in CONTEXT_TOOLS:
            return super()._ai_tool(tool, arguments, company_id)
        if company_id != self.env.company.id or not self.env.user.has_group(
            "sales_team.group_sale_salesman"
        ):
            raise AccessError(_("Sales access is required."))
        if tool in ("odoo_product_search", "odoo_partner_search"):
            keys(arguments, {"query", "limit"}, {"query"})
            query = arguments["query"]
            limit = arguments.get("limit", 10)
            if (
                not isinstance(query, str)
                or not 1 <= len(query) <= 100
                or type(limit) is not int
                or not 1 <= limit <= 20
            ):
                raise ValidationError(_("Invalid lookup query."))
            domain = [("company_id", "in", [False, company_id])]
            if tool == "odoo_product_search":
                records = self.env["product.product"].search(
                    domain
                    + [
                        ("sale_ok", "=", True),
                        "|",
                        ("name", "ilike", query),
                        ("default_code", "ilike", query),
                    ],
                    limit=limit + 1,
                )
                data = records[:limit].read(
                    ["name", "default_code", "uom_id", "company_id"]
                )
            else:
                records = self.env["res.partner"].search(
                    domain + [("name", "ilike", query)], limit=limit + 1
                )
                data = records[:limit].read(["name", "company_id"])
            return {"records": data, "has_more": len(records) > limit}
        if tool == "odoo_pricelist":
            keys(arguments, {"partner_id"}, {"partner_id"})
            partner = self._ai_partner(arguments["partner_id"]).with_company(
                self.env.company
            )
            pricelist = partner.property_product_pricelist
            pricelist.check_access("read")
            if pricelist.company_id and pricelist.company_id != self.env.company:
                raise AccessError(_("The pricelist is not accessible."))
            return {
                "records": pricelist.read(["name", "currency_id", "company_id"]),
                "partner_id": partner.id,
            }
        if tool == "odoo_stock":
            keys(arguments, {"product_id", "warehouse_id"}, {"product_id"})
            product = self._ai_product(arguments["product_id"])
            if arguments.get("warehouse_id"):
                warehouse = (
                    self.env["stock.warehouse"]
                    .browse(identifier(arguments["warehouse_id"]))
                    .exists()
                )
                warehouse.check_access("read")
                if not warehouse or warehouse.company_id != self.env.company:
                    raise AccessError(_("The warehouse is not accessible."))
            else:
                warehouses = self.env["stock.warehouse"].search(
                    [("company_id", "=", company_id)], limit=21
                )
                if len(warehouses) != 1:
                    return {
                        "records": [],
                        "needs_input": "warehouse_id",
                        "warehouses": warehouses[:20].read(["name"]),
                        "has_more": len(warehouses) > 20,
                    }
                warehouse = warehouses
            self.env["stock.quant"].check_access("read")
            product = product.with_context(warehouse_id=warehouse.id)
            moves = self.env["stock.move"].search(
                [
                    ("company_id", "=", company_id),
                    ("product_id", "=", product.id),
                    ("state", "not in", ["draft", "done", "cancel"]),
                    ("picking_type_id.code", "=", "incoming"),
                    ("location_dest_id", "child_of", warehouse.view_location_id.id),
                ],
                order="date,id",
                limit=21,
            )
            incoming = moves[:20].read(
                ["product_uom_qty", "product_uom", "date", "state"]
            )
            for item in incoming:
                item["date"] = (
                    fields.Datetime.to_string(item["date"]) if item["date"] else False
                )
            return {
                "records": product.read(
                    [
                        "name",
                        "default_code",
                        "uom_id",
                        "qty_available",
                        "free_qty",
                        "virtual_available",
                        "incoming_qty",
                        "outgoing_qty",
                    ]
                ),
                "company_id": company_id,
                "warehouse_id": warehouse.id,
                "incoming_moves": incoming,
                "incoming_truncated": len(moves) > 20,
                "forecast_is_not_free_stock": True,
                "incoming_dates_are_planned": True,
            }
        if tool == "odoo_price_history":
            keys(
                arguments,
                {"product_id", "partner_id", "limit"},
                {"product_id", "partner_id"},
            )
            product = self._ai_product(arguments["product_id"])
            partner = self._ai_partner(arguments["partner_id"])
            limit = arguments.get("limit", 1)
            if type(limit) is not int or not 1 <= limit <= 20:
                raise ValidationError(_("Invalid history limit."))
            lines = self.env["sale.order.line"].search(
                [
                    ("company_id", "=", company_id),
                    ("product_id", "=", product.id),
                    ("order_partner_id", "=", partner.id),
                    ("state", "=", "sale"),
                    ("display_type", "=", False),
                ],
                # Many2one ordering follows sale.order._order (date_order desc); do not reverse it.
                order="order_id, id desc",
                limit=limit + 1,
            )
            data = []
            for line in lines[:limit]:
                line.order_id.check_access("read")
                data.append(
                    {
                        "id": line.id,
                        "order_id": line.order_id.id,
                        "order_name": line.order_id.name,
                        "date_order": fields.Datetime.to_string(
                            line.order_id.date_order
                        ),
                        "product_id": product.id,
                        "quantity": line.product_uom_qty,
                        "uom_id": line.product_uom.id,
                        "price_unit": line.price_unit,
                        "discount": line.discount,
                        "net_unit_price": line.price_unit * (1 - line.discount / 100),
                        "currency_id": line.currency_id.id,
                    }
                )
            return {
                "records": data,
                "has_more": len(lines) > limit,
                "scope": "confirmed line history; currency and UoM are not converted",
            }
        keys(
            arguments,
            {"order_id", "line_id", "product_id", "quantity", "price_unit", "discount"},
            {"order_id"},
        )
        read = tool in ("odoo_delivery_status", "odoo_invoice_status")
        if read or tool == "odoo_send_quotation":
            keys(arguments, {"order_id"}, {"order_id"})
        order = self._ai_order(arguments["order_id"], write=not read)
        if tool == "odoo_delivery_status":
            pickings = order.picking_ids
            pickings.check_access("read")
            data = pickings[:50].read(
                ["name", "state", "picking_type_id", "scheduled_date", "date_done"]
            )
            for record in data:
                for name in ("scheduled_date", "date_done"):
                    record[name] = (
                        fields.Datetime.to_string(record[name])
                        if record[name]
                        else False
                    )
            lines = order.order_line.filtered(lambda line: not line.display_type)
            return {
                "records": [
                    {
                        "id": order.id,
                        "name": order.name,
                        "state": order.state,
                        "delivery_status": order.delivery_status,
                    }
                ],
                "pickings": data,
                "pickings_truncated": len(pickings) > 50,
                "lines": lines[:100].read(
                    ["product_id", "product_uom_qty", "product_uom", "qty_delivered"]
                ),
                "lines_truncated": len(lines) > 100,
            }
        if tool == "odoo_invoice_status":
            invoices = order.invoice_ids
            invoices.check_access("read")
            data = invoices[:50].read(
                [
                    "name",
                    "state",
                    "move_type",
                    "payment_state",
                    "amount_total",
                    "amount_residual",
                    "currency_id",
                ]
            )
            for record in data:
                residual = record.pop("amount_residual")
                record["settled_amount"] = (
                    record["amount_total"] - residual
                    if record["state"] == "posted"
                    else None
                )
            return {
                "records": [
                    {
                        "id": order.id,
                        "name": order.name,
                        "invoice_status": order.invoice_status,
                    }
                ],
                "invoices": data,
                "invoices_truncated": len(invoices) > 50,
                "scope": "invoice-level amounts; an invoice may cover multiple orders",
                "settled_amount_is_not_cash_payment": True,
            }
        if tool == "odoo_send_quotation":
            if order.state not in ("draft", "sent"):
                raise ValidationError(_("Only quotations can be emailed."))
            partner = self._ai_partner(order.partner_id.id)
            if not partner.email:
                raise ValidationError(_("The quotation customer has no email address."))
            template = self.env.ref("sale.email_template_edi_sale")
            # Fixed recipient/template; core queues mail atomically with the execution ledger.
            mail_id = template.send_mail(
                order.id,
                force_send=False,
                email_values={
                    "recipient_ids": [(6, 0, [partner.id])],
                    "email_to": False,
                    "email_cc": False,
                },
            )
            if order.state == "draft":
                order.action_quotation_sent()
            return {
                "records": [{"id": order.id, "name": order.name, "state": order.state}],
                "mail_id": mail_id,
                "email_state": "queued",
                "committed_action": tool,
            }
        if order.state != "draft":
            raise AccessError(_("Only draft order lines can be changed."))
        if tool == "odoo_add_order_line":
            keys(
                arguments,
                {"order_id", "product_id", "quantity", "price_unit", "discount"},
                {"order_id", "product_id", "quantity"},
            )
            values = self._ai_line_values(
                {k: v for k, v in arguments.items() if k != "order_id"}
            )
            line = self.env["sale.order.line"].create(dict(values, order_id=order.id))
        else:
            allowed = {"order_id", "line_id"} | (
                {"quantity", "price_unit", "discount"}
                if tool == "odoo_update_order_line"
                else set()
            )
            keys(arguments, allowed, {"order_id", "line_id"})
            line = (
                self.env["sale.order.line"]
                .browse(identifier(arguments["line_id"]))
                .exists()
            )
            line.check_access("write" if tool == "odoo_update_order_line" else "unlink")
            if not line or line.order_id != order:
                raise AccessError(_("The order line is not accessible."))
            if tool == "odoo_delete_order_line":
                line.unlink()
                line = self.env["sale.order.line"]
            else:
                values = {
                    ("product_uom_qty" if k == "quantity" else k): number(
                        v, 100 if k == "discount" else None, positive=k == "quantity"
                    )
                    for k, v in arguments.items()
                    if k not in ("order_id", "line_id")
                }
                if not values:
                    raise ValidationError(_("Provide a line value to update."))
                line.write(values)
        return {
            "records": [{"id": order.id, "name": order.name, "state": order.state}],
            "lines": line.read(
                [
                    "product_id",
                    "product_uom_qty",
                    "product_uom",
                    "price_unit",
                    "discount",
                ]
            ),
            "committed_action": tool,
        }
