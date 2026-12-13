# AI Center for Odoo

Role-aware OdooBot assistant with local Qwen, Codex, MCP tools and Markdown RAG.

[Execution entry point](ai_center/services/orchestration/execution.py)

## Project structure

```text
odoo_addons/
  ai_chatbot/           OdooBot integration in Discuss
  ai_intergration/      Actor delegation, Odoo permissions and business tools
ai_center/
  main.py               FastAPI application and worker setup
  settings.py           AI_* configuration
  middleware.py         Authentication and request limits
  models/               Schemas, SQLite queue and migrations
  routes/               Requests, SSE, documents, datasets and health
  services/
    orchestration/      Routing, execution, queue worker and audit
    adapters/           Qwen, Codex, A2A and MCP clients
    tools/              Shared authorization and tool gateway
    rag/                Markdown, embeddings and Qdrant
  prompts/              Shared and agent-specific system prompts
  config/               MCP JSON and service configuration examples
  assets/diagrams/      English SVG diagrams
  systemd/              Service units
finetune/
  train_router.py       CPU classifier training
  qwen/                 Independent Unsloth SFT, Colab notebook and evaluation
  nightly.py            Checkpointed sample extraction
  export.py             Extraction CLI
  nightly-export.sh     Runtime wrapper for scheduled extraction
script/
  install-ai-center.sh  AI dependencies, venv, Ollama, Qdrant and Codex CLI
  install-odoo.sh       Docker, Odoo 18 and addon activation
  deploy.sh             Both installers on one VPS
  lib/                  Shared provisioning
```

## Request routing

| Label | Scope | Agent |
|---|---|---|
| `simple` | Clear CRUD, filtering or RAG | Local Qwen |
| `hard` | CRUD across multiple models; analysis, comparison or evaluation | Single Codex agent |
| `very_hard` | Prediction or analysis requiring task decomposition and synthesis | Codex A2A coordinator and read-only workers |
| `uncertain` | Confidence or margin below threshold | Fixed clarification request; no LLM or MCP call |

TF-IDF + Logistic Regression uses `AI_ROUTER_THRESHOLD` and `AI_ROUTER_MARGIN`.
`very_hard` takes priority when definitions overlap. Provider failures do not
trigger automatic fallback.

Every tool checks actor, company, schema, deadline and call budget. Odoo ACL and
record rules still apply. Audit records decisions, outcomes and linked spans;
training content is collected separately with explicit permission.

Follow-ups use `reply_to` within the same chat, actor, company and order. Defaults:
three clarification rounds and a 24-hour context lifetime.

SSE emits progress, then validated `answer_delta` chunks and the final receipt.
It does not stream live model tokens. Internal A2A JSON-RPC 0.3 supports Agent
Card, `message/send` and `tasks/get`; task state is process-local, with no A2A
streaming or push notifications.

## Architecture diagrams

Read top to bottom.
Previous diagrams remain locally in the ignored
`.docs/archive/2026-12-13/` directory.

### 1. Request intake and classification

![Request intake and classification](ai_center/assets/diagrams/01-request-routing.svg)

### 2. Agent selection and execution

![Agent selection and execution](ai_center/assets/diagrams/02-agent-execution.svg)

### 3. Shared tools and audit

![Shared tools and audit](ai_center/assets/diagrams/03-shared-tools.svg)

### 4. Codex A2A

![Codex A2A](ai_center/assets/diagrams/04-codex-a2a.svg)

### 5. Markdown ingestion and RAG

![Markdown ingestion and RAG](ai_center/assets/diagrams/05-markdown-rag.svg)

## MCP and RAG

Copy the [MCP example](ai_center/config/mcp_servers.example.json) to
`AI_MCP_SERVERS`. Configure the Odoo bridge endpoint, key file and tool allowlist.
Codex uses the fixed `ai_service` MCP stdio server. The Odoo HTTP bridge uses this
repository's JSON-RPC contract, not a generic remote MCP client.

Tools cover sales orders, draft quotation lines, deliveries, stock, invoices,
pricelists and price history. Debt management, order confirmation and accounting
writes are outside the current tool scope.

Upload UTF-8 `.md` files for RAG. Chunking preserves fenced code/XML; each fenced
block is limited to 8 KB. SQLite stores content and grants; Qdrant stores vectors.
Retrieval rechecks permissions after grant revocation. PDF, image and OCR uploads
are unsupported.

## Configuration

Use the [environment example](ai_center/.env.example). Required setup:

1. Client registry and actor delegation keys shared with Odoo.
2. A trained and evaluated `router.json`.
3. A measured `prompt-budget.json` matching the current prompt and Qwen digest.
   Fresh installations use `passed=false`; old 320-byte budgets are invalid for
   the current prompt. Include framing, output and safety reserves.
4. MCP endpoint/key, embedding model and matching Qdrant vector dimensions.
5. Codex CLI login under the service account, `AI_CODEX_ENABLED=true`, model and
   context budget. `AI_CODEX_WORKERS` accepts 1–3 workers; the default is two.

Missing router/budget artifacts cause `/health/ready` to return 503. Keep secrets
outside the repository and use loopback with encrypted private access.

## Installation

Target: Ubuntu 22.04/24.04 x86_64 with systemd. Keep Odoo separate on a 4 GB AI VPS;
combined deployment has not been load-tested for this version.

```bash
sudo bash script/install-ai-center.sh
sudo bash script/install-odoo.sh
```

Use `sudo bash script/deploy.sh` to run both installers. To supply verified
artifacts:

```bash
sudo env AI_ROUTER_ARTIFACT=/path/router.json \
  AI_PROMPT_BUDGET_ARTIFACT=/path/prompt-budget.json \
  bash script/install-ai-center.sh
```

Installers retain external state, back up existing source and require manual
Codex login. Runtime installation alone does not make chat ready. On upgrades,
merge new variables into `/etc/ai-center/production.env`, check MCP settings and
restart the affected services; existing configuration is not overwritten.

## Dataset review API

Open `/docs` for Swagger or `/openapi.json` for the schema. Both require a
`dataset_admin` API key. Browser Basic Auth: username `admin`, password = API key.
In Swagger, select **Authorize** and enter the key under `HTTPBearer`.
Delegated bridge requests also require `x-ai-actor`. Use HTTPS or encrypted
private access. Swagger loads UI assets from a CDN and does not persist Bearer
credentials across reloads.

Enable `AI_COLLECT_SAMPLES=true` and grant `sample_collect` to collect content.
Exports include permitted, unexpired samples and their traces; missing content
is not reconstructed from audit metadata.

| Step | Endpoint / action |
|---|---|
| Export | `GET /api/v1/datasets/export.xlsx` with `company_id`, `purpose=both`, `state=pending`; optional Unix UTC `since`/`until` |
| Review | Edit only `correct_*`, `review_state`, `note`; fill `correct_label` and approve or reject each row |
| Validate | `POST /api/v1/datasets/imports/validate` with the workbook; resolve cell errors and retain `import_id` |
| Commit | `POST /api/v1/datasets/imports/{import_id}/commit`; repeated commits are idempotent |
| Release | `POST /api/v1/datasets/releases` with the body below; create separate router and Qwen releases |
| Inspect | `GET /api/v1/datasets/releases/{release_id}` |
| Download | `GET /api/v1/datasets/releases/{release_id}/artifact.zip` |

```json
{"import_id": "ID-from-validation", "purpose": "router"}
```

Router releases contain `train.csv`, `dev.csv`, `test.csv` and `manifest.json`;
Qwen releases use JSONL with captured tool trajectories. Legacy samples marked
`missing_trajectory` cannot be approved for Qwen tool-calling training.

Conversation groups receive fixed hash-based splits targeting 80% train, 10%
dev and 10% test. Small releases may differ. Keep test data separate; never move
it into training to bypass missing labels. Cross-group duplicate inputs are
blocked. Review and release operations preserve original audit and samples and
do not train or promote models.

Limits: 500 samples, 2,000 review rows and 10,000 events per workbook; 20 active
snapshots/imports per user and 100 releases per tenant. Snapshots and pending
imports expire after 24 hours. Downloads recheck source permissions and expiry;
source expiry/deletion triggers release cleanup. Downloaded files cannot be
revoked by the API.

## Training

### Router: CPU

The local synthetic dataset is stored as CSV under
`finetune/data/router-synthetic-v1/`: `train_dev.csv` for training and grouped
development evaluation, and `test.csv` for held-out intent families. These CSVs
are tracked in Git; the manifest, model artifacts and evaluation outputs stay
local. `seed_templates.csv` stores the source templates separately;
train on the expanded question CSV, not the template file.

CSV input requires `question,difficulty,group`, at least 30 rows and all three
labels in train/dev. Related templates and conversations must share a group.

```bash
python3 -m venv .venv
.venv/bin/pip install -r ai_center/requirements.txt
.venv/bin/python -m finetune.train_router \
  --data /path/router-labeled.csv \
  --output /path/router-v1.json
```

CSV training creates a grouped train/dev split. To preserve a reviewed release's
existing splits:

```bash
.venv/bin/python -m finetune.train_router --release /path/router-release \
  --output /path/router-candidate.json
```

Artifacts start with `production_approved=false`. Evaluate per-label
precision/recall, abstention and latency on held-out real questions before use.
Thirty rows is a validation minimum, not a quality guarantee.

### Qwen tool calling: GPU

Use the separate [Qwen guide](finetune/qwen/README.md),
[Colab notebook](finetune/qwen/colab.ipynb) and GPU requirements.

```bash
python -m finetune.qwen.train --data /path/qwen-release \
  --output /path/qwen-candidate --epochs 1 --max-length 2048 --gguf
```

The Unsloth trainer uses train/dev, validates release checksums and serving
contracts, and leaves test data for base/candidate comparison. Router and Qwen
have separate datasets, trainers and artifacts. No GPU training or automatic
production promotion has been verified for this version.

The local `.github/workflows/qwen-data.yml` performs CPU checks and packaging
only. Hidden directories are currently ignored, so the workflow is not published
by default. Colab/Kaggle GPU automation is not configured. Nightly extraction
produces pending candidates with checkpoints; it does not approve data or train.

## Source checks

```bash
python3 -m compileall -q ai_center finetune script odoo_addons
python -m finetune.train_router --help
python -m finetune.qwen.train --help
```

Test files were removed as requested. These commands check syntax and CLI entry
points; they do not verify live Odoo, providers, GPU execution or VPS deployment.
