# CECA Center

**[P8 · Chat với tồn kho qua tool chỉ đọc, định tuyến agent và thử model cục bộ](P8.md)**

**[P7.4–P7.6 · Kiểm tra xung đột, backup, rollback và giới hạn provider trên VPS](INSTANCES.md)** · `ceca instance check abc/ceca.conf xyz/ceca.conf`

**[P7 · Tạo repo khách hàng, nạp addon ngoài và kiểm tra tương thích](P7.md)** · `ceca project init abc` · `ceca --version`

**[Bàn giao](HANDOFF.md) · [Cấu hình và kiểm thử SQLAlchemy, Qdrant, RAG](P5.md) · [Chat, quyền và đánh giá RAG với LLM thật](P6.md) · [Mẫu ceca.conf](ceca.conf.example)**

[Vận hành VPS · doctor, backup, restore và deploy](VPS.md) — chạy CLI trên host từ thư mục chứa compose.yaml.

[Điều phối nhiều agent, định tuyến provider, hạn mức và đánh giá hồi quy](AGENT_OPERATIONS.md)

**[Open WebUI cô lập trên Docker](OPEN_WEBUI.md)** là giao diện web ưu tiên tại [127.0.0.1:3100](http://127.0.0.1:3100). Dùng SQLite riêng, chỉ gọi gateway chat của CECA.

**[Bàn giao dự án · Hướng phát triển, tiến độ và việc tiếp theo](HANDOFF.md)**

[Provider, agent, tool và nâng cấp từ ai_center](AI_FRAMEWORK.md)

[CLI, workflow, job và báo cáo chi phí AI](OPERATIONS.md)

[CECA CLI và TUI · menu addon, cấu hình, API key và workflow gọi AI](TERMINAL.md)

[ORM, security và AI capabilities](ORM_SECURITY_AI.md) · [Addon mẫu study](custom_addons/study/__init__.py)

[Quan hệ và recordset](ORM_SECURITY_AI.md#quan-hệ-recordset-và-cache) · [Cấu hình theo addon](ORM_SECURITY_AI.md#cấu-hình-theo-addon) · [Phạm vi chuyển đổi](ORM_SECURITY_AI.md#phạm-vi-đã-chuyển-đổi)

[Phát triển addon, vòng đời và triển khai VPS](ADDONS.md) · [Skill cho AI](.agents/skills/ceca-center-addon/SKILL.md)

Generic startup synchronizes addon versions in PostgreSQL. Back up before upgrading.
Use `python -m ceca_center.modules plan` to inspect environment dependencies and
`python -m ceca_center.modules status` for the last committed database state.
After CLI install or uninstall, PostgreSQL selection takes priority over AI_ADDONS.
See [module CLI and inheritance](ADDONS.md#cli) for switching back.
See [upgrade and rollback](ADDONS.md#vòng-đời) before changing versions.

Reusable FastAPI backend with Google OpenID Connect, server-managed permissions, durable conversations, LangGraph orchestration and permission-aware RAG. The default runtime has no Odoo, Codex CLI, local classifier or Ollama startup dependency.

## Run locally

Python 3.11 or later:

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
# Use an existing dedicated database owned by the application role.
export AI_DATABASE_URL='dbname=ceca_center'
export AI_DATA_DIR=/tmp/ceca-center-dev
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
.venv/bin/python -m ceca_center.clients --registry "$AI_REGISTRY" create \
  --tenant demo --subject operator \
  --roles service_user,document_admin,dataset_admin \
  --companies default --key-file "$AI_DATA_DIR/operator.key"
.venv/bin/uvicorn ceca_center.main:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
```

Use a writable private path outside `/tmp` for persistent deployment. Service credentials live in mode-0600 files; API requests use `Authorization: Bearer <key>`. Open `/docs` using Basic Auth username `admin` and the service key as password. The key must have `dataset_admin`; `/openapi.json` has the same restriction.

`AI_PROVIDER_URL` is an OpenAI-compatible **base URL**, normally ending in `/v1`. Ordinary chat requests SSE. Native tool selection uses a non-streaming request. The server chooses the provider host. Set `AI_PROVIDER_API_KEY` when the provider requires it. Missing provider configuration returns an explicit readiness error.

## Modules

```text
ceca_center/
  main.py                 Default entry point and optional integration selection
  modules.py              Module management CLI
  orm.py                  Public ORM imports
  core/                   FastAPI composition, registry, ORM and lifecycle
  runtime/
    identity.py           Google identities, memberships, opaque sessions, shared limits
    login.py              OIDC login, session, logout and tenant switch
    boundary.py           Authentication, CSRF, real body limits, CORS and host checks
  addons/
    ai_base/              Capability catalog and configured provider
    chat/                 Conversations, durable leases, graph and API
    knowledge/            Document API, Markdown importer, ingestion and RAG
    datasets/             Review API, spreadsheets, decision schemas and release templates
    feedback/             Consent and feedback export
    prompts/              Prompt rendering
  models/                 Shared PostgreSQL queue, migrations and audit outbox
  core/orchestration/     Shared worker, audit and event streams
  core/redaction.py       Sensitive data filtering for feedback and datasets
custom_addons/            Customer features including study_grade inheritance example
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

Copy [ceca.conf.example](ceca.conf.example) to `ceca.conf` only on a new installation. Set `CECA_CONFIG` to select a different file. Google login needs `AI_GOOGLE_CLIENT_ID`, `AI_GOOGLE_CLIENT_SECRET` and a stable random `AI_OAUTH_SESSION_SECRET` of at least 32 characters. Register the exact redirect URI `${AI_PUBLIC_URL}/auth/google/callback` in Google Cloud.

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
python -m ceca_center.runtime.identity --user google:USER_ID --tenant TENANT_ID \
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

LangGraph coordinates one generation through `authorize -> retrieve -> generate -> commit`. Completed turns and leases are durable in PostgreSQL. This version does not resume a half-finished model generation from a LangGraph checkpoint.

### Existing OpenAI-style clients

POST `/api/v1/chat/completions` accepts text `messages` (system/developer/user/assistant), optional `conversation_id` and client `request_id`, `rag`, and `stream`. The final message must be a user message; at most 24 messages and 56 KB of message context are accepted. A supplied model must match the configured model. Client system/developer preferences remain user-supplied text under the server policy.

The same LangGraph, authorization, leases and durable turns handle these calls. SSE emits OpenAI-style `choices[].delta.content` and `[DONE]` only after successful completion. Backend IDs are returned in response headers. Explicit caller history replaces automatic replay into the model context, preventing duplicate internal agent exchanges. Idempotency includes every supplied message.

## RAG and datasets

POST `/api/v1/knowledge` with `workspace_id`, `title`, UTF-8 `markdown`, `source` and `license`. Ingestion is queued; use the returned request reference at `/api/v1/ai/requests/{request_id}` to inspect completion. GET `/api/v1/knowledge` lists active permitted documents. Existing `/api/v1/documents` version/access/withdraw routes remain available; their `company_id` field is a legacy alias for workspace scope.

The default deployment combines Qdrant and PostgreSQL full-text search with reciprocal rank fusion. Set `AI_RETRIEVAL_MODE=lexical` for keyword-only retrieval. Configure `AI_EMBEDDING_PROVIDER_URL`, `AI_EMBEDDING_MODEL` and the matching `AI_EMBEDDING_DIMENSIONS`. See [P5](P5.md) for reindexing and fallback. Set `AI_QDRANT_API_KEY` for a protected Qdrant service. Embeddings come from the configured provider; there are no synthetic embedding fallbacks. Qdrant candidates and lexical results are rechecked against current document grants before use and before streamed deltas. History that cites withdrawn/restricted sources is blocked too. Bytes already delivered to a client cannot be revoked.

Import a local corpus with explicit provenance:

```bash
python -m ceca_center.addons.knowledge.import_knowledge --url http://localhost:8000 \
  --key-file /tmp/ceca-center-dev/operator.key \
  --manifest examples/knowledge/manifest.json --workspace default --wait
```

The bundled corpus is one CC0 smoke-test example, **not** a validated education/exam dataset. A useful eBildung corpus still needs licensed source documents, subject/grade metadata, expert review and held-out evaluation. PDF/DOCX/OCR extraction is not implemented here.

PUT `/api/v1/turns/{turn_id}/feedback` records `rating`, optional `correction` and `consent` (default false). `AI_COLLECT_SAMPLES=true`, `sample_collect`, and per-turn consent are all required for collection. Authorized `/api/v1/feedback/export` emits pending, redacted candidates with a provider-independent schema; corrections are not automatically approved. Revoking consent removes that turn from subsequent exports. Exported copies cannot be recalled.

The Excel review and dataset-release APIs support human review and controlled exports. CECA does not include model training or automatic promotion.

## Deployment and checks

```bash
# First install only. Preserve both env files on subsequent deployments.
umask 077
test -e .env || printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 32)" > .env
test -e ceca.conf || cp ceca.conf.example ceca.conf
# Edit ceca.conf. Grant read access to container UID 10001 and keep secrets private.
docker compose up -d --build
# If using a service key instead of Google, provision one inside the data volume:
docker compose exec api python -m ceca_center.clients \
  --registry /var/lib/ai-center/generic/clients.json create \
  --tenant demo --subject operator --roles service_user,document_admin,dataset_admin \
  --companies default --key-file /var/lib/ai-center/generic/operator.key
```

The container runs as a non-root user, exposes the API on host loopback port 8002, and stores data in a named volume. Terminate HTTPS at a reverse proxy. Configure explicit hosts/origins and trusted proxy addresses; the application does not trust caller-provided forwarding headers. The model provider inside Docker needs a reachable HTTPS endpoint; container loopback is not the host's loopback.

```bash
export AI_TEST_DATABASE_URL='dbname=ceca_center_test'  # dedicated test database with CREATE privilege
python -m unittest discover -s tests -v
python -m compileall -q ceca_center custom_addons
```

The PostgreSQL queue/worker deployment is **single-node, one API worker**. Multiple machines require a different shared database/job infrastructure; Redis/HA and external security/load review are not claimed here. Readiness checks local persistence and provider configuration, not a successful remote inference. Compose declares an internal Qdrant service. Operators supply the embedding and chat endpoints and any Google credentials.

The Markdown importer moved to `python -m ceca_center.addons.knowledge.import_knowledge`. Update scripts that use the former runtime path. See [addon ownership and migration notes](ADDONS.md#phạm-vi-addon).

CECA supports only `AI_PROFILE=generic` (default). Legacy ERP deployments must use a separate database and credentials. Customer-specific capabilities belong in `custom_addons/`.

Architecture reference: [fastapi-ai-starter](https://github.com/NotBeBarnon/fastapi-ai-starter).

Xem [chuẩn thư mục và SQL](ADDONS.md#chuẩn-thư-mục-và-sql) trước khi tạo addon. Chạy `python -m ceca_center.core.architecture` để kiểm tra phụ thuộc và vị trí SQL mà không cần PostgreSQL.

Deployment settings are declared by their owning addons through manifest `settings`
and literal `__settings__.py` files. Existing `Settings(...)`, `dataclasses.replace`
and `AI_*` environment names remain supported. See [configuration and persistence contracts](ADDONS.md#cấu-hình-triển-khai-do-addon-khai-báo--p41).
Knowledge owns upload reservation, request source references and provenance; enqueue
and provenance now commit atomically, using the existing tables. No data copy is required.

For WSL development, keep the Windows `.venv` separate. Create a unique Linux
environment under `/tmp` and use `UV_PROJECT_ENVIRONMENT` plus `uv run --no-project
--python /tmp/<environment>/bin/python ...`. Never run project-mode uv in this checkout
from WSL. Tests require a temporary isolated PostgreSQL database, not the serving database.
