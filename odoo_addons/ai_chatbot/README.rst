Native OdooBot AI chat
=====================

The existing OdooBot direct conversation is used in Discuss and floating chat
windows. The AI application menu is only a shortcut to stock Discuss. Native mail
messages preserve questions and completed bot replies; the small Thread extension
shows ephemeral SSE progress. No custom Composer, cloned Discuss or typewriter is
loaded. The chat accepts text questions only; document Q&A uses the CECA Center's
separate administrator ingestion and RAG endpoints.

The backend keeps a local outbox linked uniquely to the source mail.message.
Dispatch starts after the source message commits; cron reconciles pending work
when no browser remains open. Business tools run as the human actor, never as the
OdooBot display identity. Completed messages use native Odoo chat visibility;
changing active company does not retract an already delivered chat message.
