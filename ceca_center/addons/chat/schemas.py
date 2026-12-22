import json
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from ceca_center.routes.common import Input, NewConversation


class ClientMessage(Input):
    role: Literal["system", "developer", "user", "assistant"]
    content: str = Field(max_length=60000)


class CompatibleInput(NewConversation):
    messages: list[ClientMessage] = Field(min_length=1, max_length=24)
    model: str | None = None
    stream: bool = True
    conversation_id: UUID | None = None
    request_id: UUID = Field(default_factory=uuid4)
    rag: bool = False

    @model_validator(mode="after")
    def bounds(self):
        if self.messages[-1].role != "user" or not self.messages[-1].content.strip():
            raise ValueError("A final user message is required")
        if (
            len(json.dumps([m.model_dump() for m in self.messages], ensure_ascii=False).encode())
            > 56000
        ):
            raise ValueError("Message context exceeds 56 KB")
        return self


class ChatInput(NewConversation):
    request_id: UUID = Field(default_factory=uuid4)
    conversation_id: UUID | None = None
    question: str = Field(min_length=1, max_length=12000)
    document_context: str = Field(default="", max_length=16000)
    rag: bool = False
    stream: bool = True
    messages: list[ClientMessage] = Field(default_factory=list, max_length=24)


class Generation(Input):
    messages: list[dict[str, str]]


class Question(Input):
    question: str = Field(min_length=1, max_length=12000)
    rag: bool = False
