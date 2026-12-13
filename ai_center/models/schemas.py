from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ServiceError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


class Invoke(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(max_length=60)
    kind: Literal["answer", "document_question", "operation"]
    company_id: str = Field(min_length=1, max_length=100)
    question: str = Field(default="", max_length=4000)
    sale_order_id: int | None = Field(default=None, gt=0, strict=True)
    language: Literal["auto", "en", "vi"] = "auto"
    reply_to: str | None = Field(default=None, max_length=60)
    operation_id: str | None = None
    values: dict | None = None

    @model_validator(mode="after")
    def validate_kind(self):
        reference_time(self.request_id)
        if self.reply_to:
            reference_time(self.reply_to)
        if (
            self.kind in ("answer", "document_question", "operation")
            and not self.question.strip()
        ):
            raise ValueError("question required")
        if self.kind != "operation" and (
            self.operation_id is not None or self.values is not None
        ):
            raise ValueError("reserved operation fields")
        return self


def reference_time(value):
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
    model_config = ConfigDict(extra="forbid")
    company_id: str = Field(min_length=1, max_length=100)
    role_id: str = Field(min_length=1, max_length=100)


class DocumentIngest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(max_length=60)
    upload_id: str = Field(min_length=1, max_length=60)
    company_id: str = Field(min_length=1, max_length=100)
    title: str | None = Field(default=None, max_length=200)
    grants: list[Grant] | None = None


class DocumentAccess(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grants: list[Grant] = Field(max_length=100)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    complexity: Literal["simple", "complex"] = "simple"
    next_action: Literal["answer", "ask", "delegate_to_codex", "tool"]
    tool: str | None = Field(default=None, max_length=80)
    arguments: dict = Field(default_factory=dict)
    answer: str | None = Field(default=None, max_length=16000)

    @model_validator(mode="after")
    def validate_action(self):
        if self.next_action in ("answer", "ask") and not (self.answer or "").strip():
            raise ValueError("answer text required")
        if self.next_action == "tool" and not self.tool:
            raise ValueError("tool required")
        if self.next_action == "delegate_to_codex":
            self.complexity = "complex"
        return self


class SampleReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["approved", "rejected", "needs_review"]
    reason: str = Field(min_length=1, max_length=1000)
    corrected_answer: str | None = Field(default=None, max_length=16000)
