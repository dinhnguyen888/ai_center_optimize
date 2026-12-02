#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

test -x "$PROJECT_DIR/.venv/bin/python" || {
  echo "Missing .venv; run scripts/install-ubuntu.sh first" >&2
  exit 1
}

"$PROJECT_DIR/.venv/bin/python" --version
echo "Project layout: OK"
