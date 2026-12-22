from .models import Export
from .routes import build_router


def register(app, registry):
    registry.model(Export)
    app.include_router(build_router(app, registry))
