from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    complexity: Literal["simple", "complex"] = "simple"
    next_action: Literal["answer", "ask", "tool"]
    tool: str | None = Field(default=None, max_length=80)
    arguments: dict = Field(default_factory=dict)
    answer: str | None = Field(default=None, max_length=16000)

    @model_validator(mode="after")
    def validate_action(self):
        if self.next_action in ("answer", "ask") and not (self.answer or "").strip():
            raise ValueError("answer text required")
        if self.next_action == "tool" and not self.tool:
            raise ValueError("tool required")
        return self
