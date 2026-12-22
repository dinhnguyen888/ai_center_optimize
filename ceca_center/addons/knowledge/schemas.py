from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from ceca_center.routes.common import Input, NewConversation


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


class Query(Input):
    question: str = Field(min_length=1, max_length=12000)


class KnowledgeInput(NewConversation):
    title: str = Field(min_length=1, max_length=200)
    markdown: str = Field(min_length=1, max_length=48000)
    source: str = Field(min_length=1, max_length=1000)
    license: str = Field(min_length=1, max_length=200)
    request_id: UUID = Field(default_factory=uuid4)
