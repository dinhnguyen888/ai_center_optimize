{
    "name": "AI Integration",
    "version": "18.0.1.6.0",
    "category": "Productivity/Discuss",
    "summary": "Scaffold for MCP sale order tools and AIbot conversations",
    "author": "DinhERP",
    "license": "LGPL-3",
    "depends": ["mail_bot", "sale_stock"],
    "data": [
        "security/ai_security.xml",
        "security/ir.model.access.csv",
        "data/ai_cron.xml",
    ],
    "installable": True,
    "application": False,
}
