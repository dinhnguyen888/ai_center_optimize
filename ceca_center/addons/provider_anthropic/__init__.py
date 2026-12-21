from ceca_center.addons.ai_base import register_provider


def register(app, registry):
    register_provider(app, registry, "anthropic", "https://api.anthropic.com/v1")
