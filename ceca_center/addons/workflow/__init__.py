from .engine import Approval, Engine, External, Flow

__all__ = ["Approval", "Engine", "External", "Flow", "register"]


def register(app, registry):
    registry.ai.workflows = Engine(registry)
    registry.background.append(registry.ai.workflows.tick)
