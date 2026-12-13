AI integration: native OdooBot and Sales MCP
==========================================

Human messages in the internal private OdooBot conversation create a local outbox.
Native mail posting drops sudo before deriving actor/company. After commit, the
browser dispatches and streams the job; a one-minute cron provides reconciliation
without an open browser. Completed replies are escaped native bot messages.

MCP protocol discovery and tool calls are served by the AI service's per-job stdio
server. This addon exposes the private signed HTTP business gateway at
``/ai_intergration/mcp``. Every operation runs as the delegated human using normal
ORM ACLs and record rules. The bot author never grants business authority.

Sales tools:

* ``odoo_read``: exactly ``order_id`` or exact ``name``; reviewed header fields and
  up to 100 readable order lines, with an explicit truncation flag.
* ``odoo_search``: optional name, customer ID and state; limit 1-50, offset 0-10000.
* ``odoo_create_draft``: existing customer ID, optional customer reference/note.
* ``odoo_update_draft``: draft order ID and at least one reviewed header field.
* ``odoo_delete_draft``: Sales manager only, with normal unlink permission.

No generic ORM model/domain/method, confirmation, accounting post or order-line
mutation is exposed. Signed action IDs and the existing execution ledger make
replays idempotent. Delete returns a tombstone. Replays recheck current visibility;
unknown write outcomes require reconciliation rather than a new write ID.

A saved sale.order form ID can be passed by the native floating chat. It is an
untrusted hint until the backend verifies actor read permission and current
company; unsaved values are never copied. Existing native chat messages retain
normal Odoo conversation visibility after delivery. API credentials and HMAC keys
remain in private system parameters, never browser JavaScript.
