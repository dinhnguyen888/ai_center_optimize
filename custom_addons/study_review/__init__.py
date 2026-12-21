from pydantic import BaseModel, Field

from ceca_center.addons.workflow import Approval, External, Flow


class Proposal(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    draft: bool = False


def route(env, data):
    return None if data["draft"] else "review"


def publish(env, data):
    data["topic"] = env["study.topic"].create({"title": data["title"]})


def register(app, registry):
    class Question(BaseModel):
        question: str = Field(min_length=1, max_length=12000)

    registry.ai.workflows.add(Flow("study.explain", "1", Question, {
        "start": External("chat.answer", ("question",), "answer"),
    }, timeout=90))
    registry.ai.workflows.add(Flow("study.propose", "1", Proposal, {
        "start": route,
        "review": Approval("publish"),
        "publish": publish,
    }))

