def chat(env):
    async def ask(question):
        result = await env.registry.ai.call(env, "agent", "chat.answer", {"question": question})
        return result["answer"]
    return ask


def register_tui(ui):
    ui.menu("chat.ask", "Chat", chat, roles=("service_user",), sequence=10)

