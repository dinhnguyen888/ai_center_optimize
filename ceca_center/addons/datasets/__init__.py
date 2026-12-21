from ceca_center.routes import datasets
from ceca_center.services.tools.training_samples import Samples
from .schema import migrate
from ceca_center.core.orm import Field, Model


class Sample(Model):
    _name = "datasets.sample"
    _acl = _workspace_rules = {"dataset_admin": {"read"}}
    _view = """SELECT sample_id AS id,tenant_id,subject_id AS owner_id,
        company_id AS workspace_id,created_at,review_state
        FROM training_samples WHERE expires_at > extract(epoch from statement_timestamp())
        AND review_state <> 'rejected'"""
    created_at = Field(float)
    review_state = Field()


def register(app, registry):
    migrate(app.state.store)
    registry.cleanups.append(Samples(app.state.store).cleanup)
    registry.model(Sample)
    app.include_router(datasets.build_router(app))
    app.state.datasets.registry = registry
    registry.cleanups.append(app.state.datasets.cleanup)
