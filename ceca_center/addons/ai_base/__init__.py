from ceca_center.config import option
from dataclasses import replace
from .capabilities import Catalog
from .provider import Provider
from .metrics import Metrics
from .routing import Router
from .evaluation import Case, Evaluations
from .agents import Agent, AgentInput, register_agent
from .native import ReadAgent
from .tools import Tool, Tools
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from ceca_center.models.schemas import ServiceError


class Generation(BaseModel):
    messages: list[dict[str, str]]


def configure_workspace(registry, name, settings, *, token_field="max_tokens", local=False):
    namespace = "chat" if name == "chat.default" else "provider_" + name
    model_key, secret_key = namespace + ".model", namespace + ".api_key"
    registry.config.declare(model_key, settings.provider_model, role="config_admin",
                            validate=lambda value: len(value) <= 256 and value == value.strip())
    registry.secrets.declare(secret_key)
    registry.ai.provider_models[name] = lambda env: registry.config.get_param(env, model_key)

    def select(env):
        model = registry.ai.provider_models[name](env)
        registry.ai.policy.check(name, url=settings.provider_url, model=model or "")
        if registry.overrides.get("provider") is not None:
            return registry.overrides["provider"]
        key = registry.secrets.resolve(env, secret_key) or settings.provider_api_key
        if not model or not settings.provider_url or not (local or key):
            raise ServiceError(503, "provider_not_configured")
        return Provider(
            replace(settings, provider_model=model, provider_api_key=key),
            token_field=token_field, name=name, policy=registry.ai.policy)
    registry.ai.tool_providers[name] = select
    return select


def register_provider(app, registry, name, url, *, token_field="max_tokens", local=False):
    prefix = "AI_" + name.upper() + "_"
    settings = replace(app.state.settings, provider_url=option(prefix + "URL", url),
                       provider_model=option(prefix + "MODEL", ""),
                       provider_api_key=option(prefix + "API_KEY", ""))
    select = configure_workspace(registry, name, settings, token_field=token_field, local=local)

    def ready():
        if settings.provider_url and option("CECA_MASTER_KEY_FILE") and not settings.provider_api_key:
            registry.secrets.cipher()
            return "workspace_credentials"
        if not (settings.provider_url and settings.provider_model and (local or settings.provider_api_key)):
            raise ServiceError(503, "provider_not_configured")
        return "configured"

    async def generate(env, args):
        engine = await run_in_threadpool(select, env)
        return engine.tokens(args.messages)

    registry.health_checks["provider_" + name] = ready
    registry.ai.add("provider", name, Generation, generate, role="service_user")


def provider_settings(settings, addon):
    prefix = f"AI_{addon.upper()}_PROVIDER_"
    # Never forward documents to a chat provider just because embeddings are enabled.
    fallback = "http://127.0.0.1:11434/v1" if addon == "embedding" else settings.provider_url
    url = option(prefix + "URL", fallback)
    return replace(settings, provider_url=url,
                   provider_model=option(prefix + "MODEL", settings.provider_model),
                   provider_api_key=option(prefix + "API_KEY",
                                              settings.provider_api_key if url == settings.provider_url else ""))


def register(app, registry):
    registry.ai = Catalog()
    registry.ai.policy.validate(registry.plan, app.state.settings)
    registry.ai.agent_prompts = {}
    registry.ai.evaluations = Evaluations(registry)
    registry.ai.router = Router(registry)
    registry.ai.metrics = Metrics(app.state.store)
    registry.ai.tools = Tools(app.state.store)
    registry.cleanups.append(registry.ai.tools.cleanup)

    def configured(addon):
        settings = provider_settings(app.state.settings, addon)
        return settings, registry.overrides.get("provider") or Provider(settings, policy=registry.ai.policy)

    registry.provide("ai_base.provider", configured)
