"""Public request validation for model inference, OCR and grounded answers.

Inference generates text; OCR extracts printed characters; grounded answers use
retrieved evidence. These kinds never select a Python function or Odoo method.
Client references name owner-scoped receipts, not globally unique foreign keys.


Optical character recognition (OCR) extracts printed text from page images.
"""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ServiceError(Exception):
    """A stable, sanitized HTTP error; messages never contain private upstream text."""

    def __init__(self, status, code):
        """Store a server-owned HTTP status/stable code without retaining raw payloads.

        status/code are selected by deterministic service code, never reflected
        upstream exception strings. Returns no value; the HTTP boundary serializes
        these fields and separately records sanitized audit. No IO/model call occurs.
        """
        self.status, self.code = status, code
        super().__init__(code)


class Invoke(BaseModel):
    """Validated public envelope; callers cannot manufacture ingestion/admin jobs."""

    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(max_length=60)
    kind: Literal["answer", "document_question", "ocr", "operation"]
    company_id: str = Field(min_length=1, max_length=100)
    question: str = Field(default="", max_length=4000)
    sale_order_id: int | None = Field(default=None, gt=0, strict=True)
    upload_id: str | None = None
    language: Literal["auto", "en", "vi"] = "auto"
    postprocess: list[dict] = Field(default_factory=list, max_length=4)
    ocr: bool = False
    operation_id: str | None = None
    values: dict | None = None

    @model_validator(mode="after")
    def validate_kind(self):
        """Require kind-specific input without interpreting natural-language authority.

        Returns this envelope or raises a validation error. No IO, retries or model
        calls occur. Business operation rejection happens at the API boundary.
        """
        reference_time(self.request_id)
        if self.ocr:
            self.kind = "ocr"
        if (
            self.kind in ("answer", "document_question", "operation")
            and not self.question.strip()
        ):
            raise ValueError("question required")
        if self.kind == "ocr" and not self.upload_id:
            raise ValueError("upload_id required")
        if self.postprocess and self.kind != "ocr":
            raise ValueError("postprocess is only supported for OCR")
        if self.kind != "operation" and (
            self.operation_id is not None or self.values is not None
        ):
            raise ValueError("reserved operation fields")
        return self


def reference_time(value):
    """Parse an immutable UTC timestamp_UUID client reference without IO.

    value must contain the required UTC timestamp and valid UUID syntax. Returns
    Unix seconds or raises ValueError. Ownership, freshness and duplicate-payload
    checks are deliberately performed by Store, because identifiers alone never
    establish authorization. No model output can manufacture a trusted context."""
    try:
        timestamp, random_part = value.split("_", 1)
        UUID(random_part)
        return (
            datetime.strptime(timestamp, "%Y%m%dT%H%M%SZ")
            .replace(tzinfo=UTC)
            .timestamp()
        )
    except (ValueError, AttributeError):
        raise ValueError("invalid request reference") from None


class Grant(BaseModel):
    """Explicit content grant, separate from client authentication and admin capability."""

    model_config = ConfigDict(extra="forbid")
    company_id: str = Field(min_length=1, max_length=100)
    role_id: str = Field(min_length=1, max_length=100)


class DocumentIngest(BaseModel):
    """Administrator ingestion input; the public invoke endpoint cannot create this kind."""

    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(max_length=60)
    upload_id: str = Field(min_length=1, max_length=60)
    company_id: str = Field(min_length=1, max_length=100)
    title: str | None = Field(default=None, max_length=200)
    grants: list[Grant] | None = None
    language: Literal["auto", "en", "vi"] = "auto"


class DocumentAccess(BaseModel):
    """Complete explicit replacement grants; an empty list denies all document content."""

    model_config = ConfigDict(extra="forbid")
    grants: list[Grant] = Field(max_length=100)


class Decision(BaseModel):
    """Model decision, validated before audit/dispatch; it never grants authority."""

    model_config = ConfigDict(extra="forbid")
    complexity: Literal["simple", "complex"] = "simple"
    next_action: Literal["answer", "ask", "delegate_to_codex", "tool"]
    tool: str | None = Field(default=None, max_length=80)
    arguments: dict = Field(default_factory=dict)
    answer: str | None = Field(default=None, max_length=16000)

    @model_validator(mode="after")
    def validate_action(self):
        """Reject incomplete action envelopes before any tool can be dispatched."""
        if self.next_action in ("answer", "ask") and not (self.answer or "").strip():
            raise ValueError("answer text required")
        if self.next_action == "tool" and not self.tool:
            raise ValueError("tool required")
        if self.next_action == "delegate_to_codex":
            self.complexity = "complex"
        return self


class SampleReview(BaseModel):
    """Explicit administrator review, separate from model success/schema validity."""

    model_config = ConfigDict(extra="forbid")
    state: Literal["approved", "rejected", "needs_review"]
    reason: str = Field(min_length=1, max_length=1000)
    corrected_answer: str | None = Field(default=None, max_length=16000)
