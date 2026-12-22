from ceca_center.config import option
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from ceca_center.addons.chat.conversations import Conversations
from ceca_center.addons.chat.graph import ChatGraph
from ceca_center.models.schemas import ServiceError

from .models import Conversation
from .routes import build_router
from .schemas import ChatInput, Generation, Question
from .service import build_chat


def register(app, registry):
    from ceca_center.addons.ai_base import configure_workspace

    settings, _ = registry.service("ai_base.provider")("chat")
    select = configure_workspace(registry, "chat.default", settings, local=True)
    provider_name = option("AI_CHAT_PROVIDER", "chat.default")
    registry.ai.chat_provider = provider_name
    if provider_name != "chat.default" and "provider_" + provider_name not in registry.plan:
        raise ValueError("Enable provider_" + provider_name + " before selecting it for chat")

    def ready():
        if provider_name != "chat.default":
            return registry.health_checks["provider_" + provider_name]()
        if (
            settings.provider_url
            and not settings.provider_model
            and option("CECA_MASTER_KEY_FILE")
        ):
            registry.secrets.cipher()
            return "workspace_credentials"
        if not settings.provider_url or not settings.provider_model:
            raise ServiceError(503, "provider_not_configured")
        return "configured; inference not probed"

    registry.health_checks["provider_check"] = ready
    store = app.state.store
    documents = app.state.documents
    conversations = Conversations(store, documents, app.state.registry, registry)
    app.state.conversations = conversations
    registry.model(Conversation)

    async def generate(env, args):
        if provider_name != "chat.default":
            return await registry.ai.call(env, "provider", provider_name, args.model_dump())
        engine = await run_in_threadpool(select, env)
        return engine.tokens(args.messages)

    registry.ai.add("provider", "chat.default", Generation, generate, role="service_user")
    app.state.chat_graph = ChatGraph(conversations, documents, registry)
    registry.cleanups.append(conversations.cleanup)

    run_chat = build_chat(app, registry, conversations)
    routes = build_router(registry, conversations, provider_name, run_chat)

    async def run_agent(env, args, agent, question):
        ctx = await run_in_threadpool(env.current)
        if not isinstance(question, str) or not 1 <= len(question) <= 12000:
            raise ServiceError(422, "invalid_agent_question")
        body = ChatInput(
            workspace_id=env.workspace,
            question=question,
            rag=agent.rag,
            conversation_id=args.conversation_id,
            request_id=args.request_id or uuid4(),
            stream=False,
        )
        return await run_chat(body, ctx, agent)

    registry.ai.run_chat = run_agent

    async def answer(env, args):
        ctx = await run_in_threadpool(env.current)
        return await run_chat(
            ChatInput(
                workspace_id=env.workspace, question=args.question, rag=args.rag, stream=False
            ),
            ctx,
        )

    registry.ai.add("agent", "chat.answer", Question, answer, role="service_user")
    app.include_router(routes)
