from fastapi import Depends, Query

from ceca_center.auth import require
from ceca_center.routes.dependencies import context


def register(app, registry):
    render = registry.service("prompts.render")
    registry.provide("education.revision", lambda topic: render(
        "Tạo ba câu hỏi ôn tập về {topic}.", topic=topic
    ))
    question = registry.service("education.revision")

    @app.get("/api/v1/education/revision")
    def revision(workspace_id: str = Query(min_length=1),
                 topic: str = Query(min_length=1, max_length=200), ctx=Depends(context)):
        require(ctx, "service_user", workspace_id)
        return {"question": question(topic)}
