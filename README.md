# AI Center

Reusable FastAPI backend with Google OpenID Connect, server-managed permissions, durable conversations, LangGraph orchestration and permission-aware RAG. The default runtime has no Odoo, Codex CLI, local classifier or Ollama startup dependency.

## Run locally

Python 3.11 or later:

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
export AI_DATA_DIR=/tmp/ai-center-dev
export AI_REGISTRY=$AI_DATA_DIR/clients.json
export AI_PUBLIC_URL=http://localhost:8000
export AI_ALLOWED_HOSTS=localhost,127.0.0.1
export AI_COOKIE_SECURE=false
export AI_MIN_MEMORY_MB=128
export AI_JOB_MEMORY_MB=64
export AI_MIN_DISK_GB=1
export AI_PROVIDER_URL=http://127.0.0.1:8001/v1
export AI_PROVIDER_MODEL=codex
mkdir -p "$AI_DATA_DIR"
.venv/bin/python -m ai_center.clients --registry "$AI_REGISTRY" create \
  --tenant demo --subject operator \
  --roles service_user,document_admin,dataset_admin \
  --companies default --key-file "$AI_DATA_DIR/operator.key"
.venv/bin/uvicorn ai_center.main:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
```

Use a writable private path outside `/tmp` for persistent deployment. Service credentials live in mode-0600 files; API requests use `Authorization: Bearer <key>`. Open `/docs` using Basic Auth username `admin` and the service key as password. The key must have `dataset_admin`; `/openapi.json` has the same restriction.

`AI_PROVIDER_URL` is an OpenAI-compatible **base URL**, normally ending in `/v1`. Generation always requests SSE from the configured model; the client cannot choose the provider host. Set `AI_PROVIDER_API_KEY` when the provider requires it. Missing provider configuration returns an explicit readiness error; it does not produce placeholder answers.

## Modules

```text
ai_center/
  main.py                 Default entry point and optional integration selection
  runtime/
    app.py                FastAPI composition and lifespan
    identity.py           Google identities, memberships, opaque sessions, shared limits
    login.py              OIDC login, session, logout and tenant switch
    boundary.py           Authentication, CSRF, real body limits, CORS and host checks
    provider.py           OpenAI-compatible streaming and embedding adapter
    conversations.py      Owner-scoped turns, retention, idempotency and durable leases
    graph.py              LangGraph authorization, retrieval, generation and commit
    api.py                Conversations, knowledge ingestion and feedback APIs
    import_knowledge.py   Licensed Markdown corpus importer
  models/                 Shared SQLite queue, migrations and audit outbox
  services/rag/           Versioned Markdown, lexical retrieval and optional Qdrant
  integrations/odoo/      Explicit compatibility application; not mounted by default
  services/               Retained dataset review, provider and Odoo tool components
examples/knowledge/       Small explicitly labeled corpus fixture, not a production dataset
tests/                    Isolated authentication, RAG, streaming and provider tests
```

```mermaid
flowchart LR
  Client --> Boundary[Authentication, limits and CSRF]
  Boundary --> Graph[LangGraph]
  Graph --> Grants[Recheck membership and document grants]
  Grants --> Retrieval[Lexical / Qdrant retrieval]
  Retrieval --> Provider[Configured model provider]
  Provider --> Stream[Validated streaming deltas]
  Stream --> Turns[Commit a complete conversation turn]
```

The provider is injected through `create_app(settings, provider=...)`; an adapter implements `tokens(messages)` as an async iterator and, for vector indexing, `embed(texts, seconds)`. Business tools belong in integrations. Retrieved text never grants tool access.

## Authentication and authorization

Copy and edit [runtime.env.example](ai_center/runtime.env.example). Google login needs `AI_GOOGLE_CLIENT_ID`, `AI_GOOGLE_CLIENT_SECRET` and a stable random `AI_OAUTH_SESSION_SECRET` of at least 32 characters. Register the exact redirect URI `${AI_PUBLIC_URL}/auth/google/callback` in Google Cloud.

Authlib handles authorization code + PKCE, one-use state and OIDC nonce/signature/issuer/audience/expiry validation. Google `sub` identifies an account; email is profile metadata. A verified first login creates a private personal tenant with `service_user` and `document_admin`. It never grants dataset administration or joins an organization by matching an email suffix. `AI_GOOGLE_ALLOWED_DOMAINS`, when set, checks Google's verified `hd` claim.

The API uses opaque expiring sessions stored as digests on the server. Browser cookies are HttpOnly, Secure and SameSite=Lax. Read `/auth/session` for identity and a CSRF token; cookie-authenticated writes require `X-CSRF-Token` and an allowed `Origin`. Bearer keys are intended for server integrations. Roles and workspace grants are resolved from the server on each request and again during generation.

| Capability | Required role |
|---|---|
| Chat, own conversations, permitted knowledge | `service_user` + workspace grant |
| Upload, create/version, restrict or withdraw knowledge | `document_admin` + workspace grant |
| Dataset review, feedback export and API documentation | `dataset_admin` + relevant grants |
| Opt in a turn to training collection | `sample_collect`, global collection enabled, and explicit consent |

Operators manage memberships through a trusted shell, not public registration fields:

```bash
python -m ai_center.runtime.identity --user google:USER_ID --tenant TENANT_ID \
  --roles service_user,document_admin --workspaces default
```

Membership changes take effect for existing sessions. `/auth/tenants` lists existing memberships; POST `/auth/tenant` switches only to an existing authorized membership and rotates the session. The generic runtime rejects legacy actor-delegation headers.

Google browser login is a backend capability. Word requires its own Office dialog/token handoff for Google because cross-site iframe cookies may be blocked. The eBildung integration currently uses caller-scoped access keys with the compatibility adapter below.

## Chat and streaming

POST `/api/v1/conversations` with `{"workspace_id":"default"}`. Then POST `/api/v1/chat`:

```json
{
  "conversation_id": "UUID-returned-by-the-conversation-endpoint",
  "request_id": "a-client-generated-UUID",
  "workspace_id": "default",
  "question": "Summarize the publishing checklist",
  "document_context": "Optional document text supplied by the client",
  "rag": true,
  "stream": true
}
```

SSE events are `sources`, `delta`, `completed` and `failed`, with heartbeats while waiting. `delta.text` comes from the live provider stream. A truncated upstream stream or disconnect does not commit a partial assistant answer. A database lease prevents overlapping writes to one conversation and bounds simultaneous generations across API processes sharing the database.

Use a known conversation ID and client request ID for retries. A completed identical request replays its stored answer; changed input under the same ID returns 409. Failed requests need a new request ID. `stream=false` waits for the same graph and returns a JSON answer. GET/DELETE `/api/v1/conversations/{id}` are tenant- and owner-scoped. Default retention is 30 days; conversation history is not a model-training corpus.

LangGraph coordinates one generation through `authorize -> retrieve -> generate -> commit`. Completed turns and leases are durable in SQLite. This version does not resume a half-finished model generation from a LangGraph checkpoint.

### Existing OpenAI-style clients

POST `/api/v1/chat/completions` accepts text `messages` (system/developer/user/assistant), optional `conversation_id` and client `request_id`, `rag`, and `stream`. The final message must be a user message; at most 24 messages and 56 KB of message context are accepted. A supplied model must match the configured model. Client system/developer preferences remain user-supplied text under the server policy.

The same LangGraph, authorization, leases and durable turns handle these calls. SSE emits OpenAI-style `choices[].delta.content` and `[DONE]` only after successful completion. Backend IDs are returned in response headers. Explicit caller history replaces automatic replay into the model context, preventing duplicate internal agent exchanges. Idempotency includes every supplied message.

## RAG and datasets

POST `/api/v1/knowledge` with `workspace_id`, `title`, UTF-8 `markdown`, `source` and `license`. Ingestion is queued; use the returned request reference at `/api/v1/ai/requests/{request_id}` to inspect completion. GET `/api/v1/knowledge` lists active permitted documents. Existing `/api/v1/documents` version/access/withdraw routes remain available; their `company_id` field is a legacy alias for workspace scope.

The default RAG path uses durable SQLite FTS5 with permission filters. Set **both** `AI_QDRANT_URL` and `AI_EMBEDDING_MODEL` for hybrid retrieval, and configure matching `AI_EMBEDDING_DIMENSIONS`. Set `AI_QDRANT_API_KEY` for a protected Qdrant service. Embeddings come from the configured provider; there are no synthetic embedding fallbacks. Qdrant candidates and lexical results are rechecked against current document grants before use and before streamed deltas. History that cites withdrawn/restricted sources is blocked too. Bytes already delivered to a client cannot be revoked.

Import a local corpus with explicit provenance:

```bash
python -m ai_center.runtime.import_knowledge --url http://localhost:8000 \
  --key-file /tmp/ai-center-dev/operator.key \
  --manifest examples/knowledge/manifest.json --workspace default --wait
```

The bundled corpus is one CC0 smoke-test example, **not** a validated education/exam dataset. A useful eBildung corpus still needs licensed source documents, subject/grade metadata, expert review and held-out evaluation. PDF/DOCX/OCR extraction is not implemented here.

PUT `/api/v1/turns/{turn_id}/feedback` records `rating`, optional `correction` and `consent` (default false). `AI_COLLECT_SAMPLES=true`, `sample_collect`, and per-turn consent are all required for collection. Authorized `/api/v1/feedback/export` emits pending, redacted candidates with a provider-independent schema; corrections are not automatically approved. Revoking consent removes that turn from subsequent exports. Exported copies cannot be recalled.

The existing Excel review/versioned router/Qwen dataset-release APIs remain as specialized facilities, documented in [ODOO.md](ODOO.md). No route automatically trains or promotes a model.

## Deployment and checks

```bash
cp ai_center/runtime.env.example runtime.env
# Edit runtime.env; keep it private and outside version control.
docker compose up -d --build
# If using a service key instead of Google, provision one inside the data volume:
docker compose exec api python -m ai_center.clients \
  --registry /var/lib/ai-center/generic/clients.json create \
  --tenant demo --subject operator --roles service_user,document_admin,dataset_admin \
  --companies default --key-file /var/lib/ai-center/generic/operator.key
```

The container runs as a non-root user, exposes the API on host loopback port 8002, and stores data in a named volume. Terminate HTTPS at a reverse proxy. Configure explicit hosts/origins and trusted proxy addresses; the application does not trust caller-provided forwarding headers. The model provider inside Docker needs a reachable HTTPS endpoint; container loopback is not the host's loopback.

```bash
python -m unittest discover -s tests -v
python -m compileall -q ai_center finetune script odoo_addons
```

The SQLite queue/worker deployment is **single-node, one API worker**. Multiple machines require a different shared database/job infrastructure; PostgreSQL/Redis/HA and external security/load review are not claimed here. Readiness checks local persistence and provider configuration, not a successful remote inference. Google credentials and a live model/Qdrant are operator-supplied services.

Odoo remains an opt-in compatibility deployment: install `ai_center/requirements-odoo.txt` and explicitly set `AI_PROFILE=odoo`. Existing production env files need that variable before upgrading. Legacy installers configure Odoo; they are not the generic install path.

Source evaluation and remaining work: [SOURCE_REVIEW.md](SOURCE_REVIEW.md). Architecture reference: [fastapi-ai-starter](https://github.com/NotBeBarnon/fastapi-ai-starter).
