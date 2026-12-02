# AI Center Optimize

Lightweight AI platform for Ubuntu Server and limited hardware.

## Goals

- Company policy assistant for Mattermost.
- Permission-aware MCP server for reading / editing Odoo data.
- RAG for internal documents.
- CMS content drafts that require user approval.

## Deployment principles

- Run directly with Python `venv` and `systemd`; Docker is not the default.
- Run the local LLM through an OpenAI-compatible API such as `llama.cpp`.
- Never commit models, secrets, or real data.
- Require approval for every data-writing operation.

## Structure

```text
services/       Python services
scripts/        installation and health-check scripts
systemd/        Ubuntu service examples
docs/           deployment and architecture documentation
```

## Getting started

```bash
cp .env.example .env
bash scripts/install-ubuntu.sh
```

See [docs/deployment-ubuntu.md](docs/deployment-ubuntu.md) for details.
