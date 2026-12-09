"""Pydantic input schemas for permission-checked AI tools."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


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
