"""Application entry point. Generic FastAPI runtime is the default."""

from ai_center.settings import Settings


def create_app(settings=None, *, provider=None):
    settings = settings or Settings.from_env()
    if settings.profile == "odoo":
        from ai_center.integrations.odoo.app import create_app as odoo_app

        return odoo_app(settings)
    from ai_center.runtime.app import create_app as generic_app

    return generic_app(settings, provider=provider)
