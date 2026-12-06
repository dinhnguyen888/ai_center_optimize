#!/usr/bin/env bash
# Read root-private settings, then drop privileges before AI extraction and file writes.
set -euo pipefail
umask 077
if [[ "$EUID" -ne 0 ]]; then
  echo 'Run this wrapper as root; extraction itself runs as ai-center.' >&2
  exit 1
fi
set -a
source /etc/ai-center/production.env
set +a
export AI_PREFIX="${AI_PREFIX:-/opt/ai-center}"
exec runuser -u ai-center --preserve-environment -- nice -n 15 "$AI_PREFIX/api-venv/bin/python" "$AI_PREFIX/source/finetune/export.py" "$@"
