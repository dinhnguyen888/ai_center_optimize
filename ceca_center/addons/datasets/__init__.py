from . import routes
from .models import Sample
from .schema import migrate


def register(app, registry):
    migrate(app.state.store)
    registry.model(Sample)
    app.include_router(routes.build_router(app))
    app.state.datasets.registry = registry
    registry.cleanups.append(app.state.datasets.cleanup)
