#!/usr/bin/env bash
# Deploy both components on one Linux VPS. Each installer holds its own lock.
set -euo pipefail
AIC_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ "${1:-}" == --help ]]; then
  echo 'sudo bash script/deploy.sh: install AI Center, Odoo Docker and connect both services.'
  exit 0
fi
if [[ $# -gt 0 ]]; then echo 'Unknown argument. Use --help.' >&2; exit 2; fi
bash "$AIC_REPO/script/install-ai-center.sh"
bash "$AIC_REPO/script/install-odoo.sh"
curl --fail --silent --show-error --max-time 20 http://127.0.0.1:8000/health/ready
printf '\nDeployment finished. Codex login is a separate account step; see README.md.\n'
