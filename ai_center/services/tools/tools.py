"""One permission-checked tool registry for Qwen, Codex and OCR workflows.

Tools are named deterministic operations, not arbitrary Python or ORM dispatch.
Every call records requested/started/completed spans; model arguments cannot change
actor identity, company, roles, tool definitions or the remaining job deadline.
"""

import time
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ai_center.auth import require
from ai_center.models.schemas import ServiceError

from . import mcp_client, regex_tools


class Search(BaseModel):
    """Bounded evidence search query; no model-selected scope is accepted."""

    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=4000)


class RegexInput(BaseModel):
    """Named local extraction rule and bounded source text."""

    model_config = ConfigDict(extra="forbid")
    rule: str = Field(min_length=1, max_length=80)
    text: str = Field(max_length=16000)


class SaleRead(BaseModel):
    """Select one saved sale.order by its ID or exact name, never a raw domain."""

    model_config = ConfigDict(extra="forbid")
    order_id: int | None = Field(default=None, gt=0, strict=True)
    name: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def one_selector(self):
        """Prevent ambiguous selectors before any remote call."""
        if (self.order_id is None) == (self.name is None):
            raise ValueError("Provide exactly one order_id or name")
        return self


class SaleSearch(BaseModel):
    """Bounded server-defined search filters, preserving Odoo record rules."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=100)
    partner_id: int | None = Field(default=None, gt=0, strict=True)
    state: Literal["draft", "sent", "sale", "cancel"] | None = None
    partner_name: str | None = Field(default=None, min_length=1, max_length=100)
    period: Literal["this_month", "last_month"] | None = None
    date_from: date | None = None
    date_to: date | None = None
    quotation: bool = False
    confirmed_older_than_days: int | None = Field(
        default=None, ge=1, le=365, strict=True
    )
    pending_delivery_or_invoice: bool = False
    limit: int = Field(default=20, ge=1, le=50, strict=True)
    offset: int = Field(default=0, ge=0, le=10000, strict=True)


class SaleDelete(BaseModel):
    """Delete one accessible draft; manager capability and ORM unlink still apply."""

    model_config = ConfigDict(extra="forbid")
    order_id: int = Field(gt=0, strict=True)


class SaleValues(BaseModel):
    """Reviewed draft header fields; model output cannot set company or state."""

    model_config = ConfigDict(extra="forbid")
    partner_id: int | None = Field(default=None, gt=0, strict=True)
    client_order_ref: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=4000)


class SaleCreate(SaleValues):
    """Creation always needs an existing permitted customer."""

    partner_id: int = Field(gt=0, strict=True)
    lines: list["LineValues"] = Field(default_factory=list, max_length=20)


class SaleUpdate(SaleValues):
    """Update one draft and at least one reviewed header field."""

    order_id: int = Field(gt=0, strict=True)

    @model_validator(mode="after")
    def changed_values(self):
        """Reject an empty update before remote execution."""
        if not any(
            getattr(self, key) is not None
            for key in ("partner_id", "client_order_ref", "note")
        ):
            raise ValueError("Provide a field to update")
        return self


class LineValues(BaseModel):
    """A draft line uses Odoo's own price/tax/UoM defaults unless explicitly supplied."""

    model_config = ConfigDict(extra="forbid")
    product_id: int = Field(gt=0, strict=True)
    quantity: float = Field(gt=0, allow_inf_nan=False)
    price_unit: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    discount: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)


SaleCreate.model_rebuild()


class OrderRef(BaseModel):
    """One saved order, optionally filled from the trusted UI order context."""

    model_config = ConfigDict(extra="forbid")
    order_id: int = Field(gt=0, strict=True)


class StockInput(BaseModel):
    """Stock is scoped to one validated warehouse/current company."""

    model_config = ConfigDict(extra="forbid")
    product_id: int = Field(gt=0, strict=True)
    warehouse_id: int | None = Field(default=None, gt=0, strict=True)


class LookupInput(BaseModel):
    """Bounded name/code lookup resolves identifiers without inventing records."""

    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=100)
    limit: int = Field(default=10, ge=1, le=20, strict=True)


class PartnerRef(BaseModel):
    """Read a permitted customer's currently configured pricelist, never credit."""

    model_config = ConfigDict(extra="forbid")
    partner_id: int = Field(gt=0, strict=True)


class PriceHistory(PartnerRef):
    """Confirmed line history retains its original currency, unit and discount."""

    product_id: int = Field(gt=0, strict=True)
    limit: int = Field(default=1, ge=1, le=20, strict=True)


class AddLine(OrderRef, LineValues):
    """Add one line only to an accessible draft order."""


class UpdateLine(OrderRef):
    """Change explicit draft line values without accepting order/company reassignment."""

    line_id: int = Field(gt=0, strict=True)
    quantity: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    price_unit: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    discount: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)

    @model_validator(mode="after")
    def nonempty(self):
        """Reject an empty write before admitting a remote business mutation."""
        if all(
            getattr(self, k) is None for k in ("quantity", "price_unit", "discount")
        ):
            raise ValueError("Provide at least one line field")
        return self


class DeleteLine(OrderRef):
    """Remove one line from the exact draft order only."""

    line_id: int = Field(gt=0, strict=True)


DEFINITIONS = {
    "knowledge_search": (
        Search,
        "service_user",
        "Search permitted internal document evidence",
    ),
    "regex_extract": (
        RegexInput,
        "service_user",
        "Extract text using a reviewed named regular expression",
    ),
    "odoo_read": (
        SaleRead,
        "odoo_read",
        "Read one sale.order by order_id or exact name, including bounded order lines",
    ),
    "odoo_search": (
        SaleSearch,
        "odoo_read",
        "List permitted sale.order records with bounded name/partner/state filters",
    ),
    "odoo_delete_draft": (
        SaleDelete,
        "odoo_delete",
        "Delete one sale.order draft; Sales manager and unlink permission required",
    ),
    "odoo_create_draft": (
        SaleCreate,
        "odoo_write",
        "Create a draft sale order; partner_id required",
    ),
    "odoo_update_draft": (
        SaleUpdate,
        "odoo_write",
        "Update allowlisted draft sale fields; order_id required",
    ),
}

DEFINITIONS.update(
    {
        "odoo_delivery_status": (
            OrderRef,
            "odoo_read",
            "Read order delivery status, transfers and delivered line quantities",
        ),
        "odoo_invoice_status": (
            OrderRef,
            "odoo_read",
            "Read linked invoice payment states and invoice-level settled amounts; not customer debt",
        ),
        "odoo_stock": (
            StockInput,
            "odoo_read",
            "Read product on-hand/free/forecast quantities in one permitted warehouse",
        ),
        "odoo_product_search": (
            LookupInput,
            "odoo_read",
            "Resolve saleable product IDs by name or internal code",
        ),
        "odoo_partner_search": (
            LookupInput,
            "odoo_read",
            "Resolve accessible customer IDs by name",
        ),
        "odoo_pricelist": (
            PartnerRef,
            "odoo_read",
            "Read current customer pricelist and currency in this company",
        ),
        "odoo_price_history": (
            PriceHistory,
            "odoo_read",
            "Read latest confirmed sale prices for one product/customer, with currency and UoM",
        ),
        "odoo_add_order_line": (
            AddLine,
            "odoo_write",
            "Add product and quantity to an accessible draft sale order",
        ),
        "odoo_update_order_line": (
            UpdateLine,
            "odoo_write",
            "Update explicit quantity/price/discount of one accessible draft line",
        ),
        "odoo_delete_order_line": (
            DeleteLine,
            "odoo_write",
            "Remove one accessible draft order line",
        ),
        "odoo_send_quotation": (
            OrderRef,
            "odoo_write",
            "Queue the fixed quotation email to the order customer; does not confirm the sale",
        ),
    }
)


def portable_schema(model):
    """Inline local Pydantic refs before schemas are nested in Ollama's action union.

    JSON pointers otherwise point at a missing root $defs after composition. All
    schemas here are static, nonrecursive application models; no external ref loads.
    """
    schema = model.model_json_schema()
    definitions = schema.get("$defs", {})

    def expand(value):
        if isinstance(value, list):
            return [expand(v) for v in value]
        if not isinstance(value, dict):
            return value
        if "$ref" in value:
            name = value["$ref"].removeprefix("#/$defs/")
            return expand(
                dict(
                    definitions[name], **{k: v for k, v in value.items() if k != "$ref"}
                )
            )
        return {k: expand(v) for k, v in value.items() if k != "$defs"}

    return expand(schema)


def definitions_for_roles(roles):
    """Expose the same role-filtered schemas to serving, training and offline eval."""
    return [
        {
            "name": name,
            "description": description,
            "inputSchema": portable_schema(model),
        }
        for name, (model, role, description) in DEFINITIONS.items()
        if role in roles
    ]


class Tools:
    """Use current job authority for each tool, including calls made by MCP children."""

    def __init__(self, documents, ocr, trace, ctx, job, payload, refresh=None):
        """Bind server-owned job/context and dependencies; refresh rechecks revocation.

        No model or side effect starts at construction. Refresh must return the
        same current actor; missing/changed authorization fails before dispatch.
        """
        self.documents, self.ocr, self.trace = documents, ocr, trace
        self.ctx, self.job, self.payload, self.refresh = ctx, job, payload, refresh
        self.settings = documents.store.settings

    def definitions(self):
        """Return JSON Schema descriptions only for currently granted tools."""
        return definitions_for_roles(self.ctx["role_ids"])

    def call(self, name, arguments):
        """Validate and trace one tool call, then return bounded structured content.

        name/arguments come from a model but never supply identity or authority.
        Returns evidence, regex matches or confirmed Odoo tool results. Unknown
        tools/arguments, revoked grants, deadline or IO failures propagate explicitly.
        """
        tag = name if isinstance(name, str) and name in DEFINITIONS else "unknown_tool"
        self.trace.emit("tool.decision.recorded", {"tool": tag, "next_action": "tool"})

        def execute(action_id, arguments=arguments):
            """Execute the validated operation with a server-generated idempotency ID."""
            if self.refresh:
                self.ctx = self.refresh()
            if time.time() >= self.job["deadline_at"]:
                raise ServiceError(504, "deadline_exceeded")
            if name not in DEFINITIONS:
                raise ServiceError(422, "unknown_tool")
            model, role, _ = DEFINITIONS[name]
            require(self.ctx, role, self.payload["company_id"])
            if (
                (
                    name
                    in (
                        "odoo_read",
                        "odoo_update_draft",
                        "odoo_delete_draft",
                        "odoo_delivery_status",
                        "odoo_invoice_status",
                        "odoo_add_order_line",
                        "odoo_update_order_line",
                        "odoo_delete_order_line",
                        "odoo_send_quotation",
                    )
                    and isinstance(arguments, dict)
                    and self.payload.get("sale_order_id")
                )
                and "order_id" not in arguments
                and "name" not in arguments
            ):
                arguments = dict(arguments, order_id=self.payload["sale_order_id"])
            try:
                values = model.model_validate(arguments).model_dump(
                    exclude_none=True, mode="json"
                )
            except (ValidationError, TypeError):
                raise ServiceError(422, "invalid_tool_arguments") from None
            if name in mcp_client.WRITE_TOOLS:
                with self.documents.store.connect() as db:
                    unknown = db.execute(
                        "SELECT 1 FROM trace_events WHERE request_pk=? AND event='action.unknown' LIMIT 1",
                        (self.job["request_pk"],),
                    ).fetchone()
                if unknown:
                    raise ServiceError(409, "write_reconciliation_required")
            seconds = self.job["deadline_at"] - time.time()
            if name == "knowledge_search":
                if self.settings.qdrant_url:
                    from ai_center.services.rag.vector_store import Vectors

                    rows = Vectors(self.documents).search(
                        self.ctx,
                        self.payload["company_id"],
                        values["query"],
                        self.job["deadline_at"],
                    )
                else:
                    rows = self.documents.retrieve(
                        self.ctx, self.payload["company_id"], values["query"]
                    )
                citations = [
                    {
                        "document_id": r["document_id"],
                        "version_id": r["version_id"],
                        "location": r["page_or_section"],
                    }
                    for r in rows
                ]
                self.job.setdefault("source_refs", []).extend(citations)
                with self.documents.store.connect() as db:
                    for citation in citations:
                        db.execute(
                            "INSERT OR IGNORE INTO request_sources VALUES(?,?,?,?)",
                            (
                                self.job["request_pk"],
                                citation["document_id"],
                                citation["version_id"],
                                citation["location"],
                            ),
                        )
                return {
                    "evidence": [
                        {"text": r["text"], "citation": c}
                        for r, c in zip(rows, citations)
                    ]
                }
            if name == "regex_extract":
                return regex_tools.extract(
                    self.settings, values["rule"], values["text"], seconds
                )
            return mcp_client.call(
                self.settings,
                self.ctx,
                self.payload["company_id"],
                name,
                values,
                action_id,
                seconds,
            )

        return self.trace.action(tag, {"tool": tag}, execute)
