#!/usr/bin/env bash
# Install CPU AI/OCR runtimes in isolated venvs and provision their private services.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
python3 "$AIC_REPO/script/lib/provision.py" prefix
apt-get update
apt-get install -y ca-certificates curl zstd libgl1 libglib2.0-0 libgomp1 cron
if ! id ai-center >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /var/lib/ai-center --shell /usr/sbin/nologin ai-center
fi
install -d -m 0755 /opt/ai-center/tools /opt/ai-center/models
install -d -m 0700 -o ai-center -g ai-center /var/lib/ai-center/production /var/lib/ai-center/.cache /var/lib/ai-center/.paddlex /var/lib/ai-center/qdrant
if [[ ! -x /opt/ai-center/tools/uv ]]; then
  curl -fsSL https://astral.sh/uv/install.sh -o /opt/ai-center/tools/install-uv.sh
  UV_INSTALL_DIR=/opt/ai-center/tools UV_NO_MODIFY_PATH=1 sh /opt/ai-center/tools/install-uv.sh
fi
AIC_UV=/opt/ai-center/tools/uv
export UV_PYTHON_INSTALL_DIR=/opt/ai-center/python
"$AIC_UV" python install --no-bin 3.11.18
AIC_PYTHON="$("$AIC_UV" python find --managed-python 3.11.18)"
for AIC_RUNTIME in api ocr; do
  if [[ ! -x "/opt/ai-center/$AIC_RUNTIME-venv/bin/python" ]]; then
    "$AIC_UV" venv --python "$AIC_PYTHON" "/opt/ai-center/$AIC_RUNTIME-venv"
  fi
done
systemctl stop ai-center-base@production.service 2>/dev/null || true
AIC_STAGING="$(mktemp -d /opt/ai-center/source.XXXXXX)"
trap 'if [[ -n "${AIC_STAGING:-}" && -d "$AIC_STAGING" ]]; then rmdir "$AIC_STAGING" 2>/dev/null || true; fi' EXIT
tar --exclude=__pycache__ --exclude='*.pyc' --exclude=docs --exclude=tests --exclude='.env' \
  --exclude=ai_center/data --exclude=finetune/data --exclude='*/weights' --exclude='*/checkpoints' \
  --exclude='*/cronjob' --exclude='*.jsonl' --exclude='*.key' --exclude='*.sqlite3*' \
  --exclude='*.gguf' --exclude='*.safetensors' \
  -C "$AIC_REPO" -cf - ai_center finetune script odoo_addons | tar -C "$AIC_STAGING" -xf -
if [[ -d /opt/ai-center/source ]]; then
  install -d -m 0700 /var/lib/ai-center/deployment-backups
  mv /opt/ai-center/source "/var/lib/ai-center/deployment-backups/source-$(date -u +%Y%m%dT%H%M%S)-$$"
fi
mv "$AIC_STAGING" /opt/ai-center/source
AIC_STAGING=''
chmod -R a+rX /opt/ai-center/source /opt/ai-center/python
"$AIC_UV" pip install --python /opt/ai-center/api-venv/bin/python --link-mode copy \
  -r /opt/ai-center/source/ai_center/requirements.txt -c /opt/ai-center/source/ai_center/requirements-ocr.lock
"$AIC_UV" pip install --python /opt/ai-center/ocr-venv/bin/python --link-mode copy \
  -r /opt/ai-center/source/ai_center/requirements-ocr.txt -c /opt/ai-center/source/ai_center/requirements-ocr.lock
if ! command -v ollama >/dev/null 2>&1; then
  curl -fsSL https://ollama.com/install.sh -o /opt/ai-center/tools/install-ollama.sh
  sh /opt/ai-center/tools/install-ollama.sh
fi
install -d -m 0755 /etc/systemd/system/ollama.service.d
cat > /etc/systemd/system/ollama.service.d/90-ai-center-limits.conf <<'CONF'
[Service]
Environment=OLLAMA_HOST=127.0.0.1:11434
Environment=OLLAMA_NUM_PARALLEL=1
Environment=OLLAMA_MAX_LOADED_MODELS=1
MemoryAccounting=true
MemoryHigh=1200M
MemoryMax=1400M
MemorySwapMax=0
CONF
systemctl daemon-reload
systemctl enable ollama
systemctl restart ollama
for AIC_ATTEMPT in {1..30}; do
  if curl --fail --silent --max-time 2 http://127.0.0.1:11434/api/version >/dev/null; then break; fi
  sleep 1
done
ollama pull qwen2.5:0.5b-instruct
ollama pull embeddinggemma:300m-qat-q4_0
/opt/ai-center/api-venv/bin/python "$AIC_REPO/script/lib/provision.py" assets
install -d -m 0755 /opt/ai-center/codex/bin /opt/ai-center/qdrant
curl -fL --retry 2 https://github.com/openai/codex/releases/download/rust-v0.144.1/codex-x86_64-unknown-linux-musl.tar.gz -o /opt/ai-center/tools/codex.tar.gz
tar -xzf /opt/ai-center/tools/codex.tar.gz -C /opt/ai-center/codex/bin
install -m 0755 /opt/ai-center/codex/bin/codex-x86_64-unknown-linux-musl /opt/ai-center/codex/bin/codex
curl -fL --retry 2 https://github.com/qdrant/qdrant/releases/download/v1.20.3/qdrant-x86_64-unknown-linux-gnu.tar.gz -o /opt/ai-center/tools/qdrant.tar.gz
tar -xzf /opt/ai-center/tools/qdrant.tar.gz -C /opt/ai-center/qdrant
/opt/ai-center/api-venv/bin/python "$AIC_REPO/script/lib/provision.py" runtime
chmod -R a+rX /opt/ai-center/api-venv /opt/ai-center/ocr-venv /opt/ai-center/models
systemd-analyze verify /etc/systemd/system/ai-center-base@.service /etc/systemd/system/ai-center-qdrant.service
systemctl daemon-reload
systemctl enable --now ai-center-qdrant.service cron
systemctl enable ai-center-base@production.service
systemctl restart ai-center-base@production.service
for AIC_ATTEMPT in {1..30}; do
  if curl --fail --silent --max-time 5 http://127.0.0.1:8000/health/ready; then
    printf '\nAI Center installed. Codex account login remains an explicit operator step.\n'
    exit 0
  fi
  sleep 1
done
echo 'Readiness failed. Inspect: journalctl -u ai-center-base@production.service' >&2
exit 1
