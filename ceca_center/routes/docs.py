from fastapi import APIRouter, Depends, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from ceca_center.auth import require

basic = HTTPBasic(auto_error=False)


def build_router(app):
    router = APIRouter(include_in_schema=False)

    def authorize(
        request: Request, credentials: HTTPBasicCredentials | None = Depends(basic)
    ):
        authorization = request.headers.get("authorization")
        if credentials is not None:
            authorization = "Bearer " + credentials.password
        ctx = app.state.registry.authenticate(authorization)
        request.state.context = ctx
        require(ctx, "dataset_admin")
        return ctx

    @router.get("/docs", dependencies=[Depends(authorize)])
    def docs():
        response = get_swagger_ui_html(
            openapi_url="/openapi.json",
            title="CECA Center API",
            swagger_ui_parameters={"persistAuthorization": False},
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @router.get("/openapi.json", dependencies=[Depends(authorize)])
    def schema():
        return JSONResponse(app.openapi(), headers={"Cache-Control": "no-store"})

    return router
