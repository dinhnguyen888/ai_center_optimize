from fastapi import Depends
from pydantic import BaseModel, ConfigDict, Field

from ceca_center.routes.dependencies import context

authenticated = Depends(context)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewConversation(Input):
    workspace_id: str = Field(default="default", min_length=1, max_length=100)
