from ceca_center.addons.ai_base import register_provider


def register(app, registry):
    register_provider(app, registry, "ollama", "http://127.0.0.1:11434/v1", local=True)
