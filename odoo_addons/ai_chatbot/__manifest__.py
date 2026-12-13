{
    "name": "AI Chatbot",
    "version": "18.0.1.3.0",
    "category": "Productivity/Discuss",
    "summary": "Native OdooBot chat with streamed AI replies",
    "author": "DinhERP",
    "license": "LGPL-3",
    "depends": ["ai_intergration"],
    "data": ["views/ai_chatbot_menus.xml"],
    "assets": {
        "web.assets_backend": [
            "ai_chatbot/static/src/ai_stream_service.js",
            "ai_chatbot/static/src/ai_chatbot.js",
            "ai_chatbot/static/src/ai_chatbot.xml",
            "ai_chatbot/static/src/ai_chatbot.scss",
        ]
    },
    "application": True,
    "installable": True,
}
