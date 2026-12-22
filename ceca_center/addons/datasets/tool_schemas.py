from pydantic import BaseModel, ConfigDict, Field


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=4000)


class RegexInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule: str = Field(min_length=1, max_length=80)
    text: str = Field(max_length=16000)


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
}
