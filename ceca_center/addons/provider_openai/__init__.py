from ceca_center.addons.ai_base import register_provider


def register(app, registry):
    register_provider(app, registry, "openai", "https://api.openai.com/v1", token_field="max_completion_tokens")
