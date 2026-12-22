from pydantic import BaseModel, ConfigDict, Field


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
