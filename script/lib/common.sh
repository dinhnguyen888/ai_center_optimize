#!/usr/bin/env bash
# Shared installer checks. Private deployment state is never stored in the checkout.
set -euo pipefail
umask 077
AIC_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ "${1:-}" == --help ]]; then
  echo 'Run as root on Ubuntu 22.04/24.04 x86_64 with systemd. See README.md for configuration.'
  exit 0
fi
if [[ $# -gt 0 ]]; then echo 'Unknown argument. Use --help.' >&2; exit 2; fi
if [[ "$EUID" -ne 0 ]]; then echo 'Run this installer with sudo.' >&2; exit 1; fi
source /etc/os-release
if [[ "$ID" != ubuntu || ! "$VERSION_ID" =~ ^(22\.04|24\.04)$ || "$(uname -m)" != x86_64 ]]; then
  echo 'Supported target: Ubuntu 22.04/24.04 x86_64.' >&2; exit 1
fi
if [[ ! -d /run/systemd/system ]]; then echo 'A running systemd host is required.' >&2; exit 1; fi
if [[ ! -d /etc/ai-center ]]; then install -d -m 0700 /etc/ai-center; fi
exec 9>/etc/ai-center/install.lock
flock -n 9 || { echo 'Another installer is running.' >&2; exit 1; }
python3 "$AIC_REPO/script/lib/provision.py" init

install_docker() {
  if ! docker compose version >/dev/null 2>&1; then
    apt-get update
    apt-get install -y ca-certificates curl
    install -d -m 0755 /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod 0644 /etc/apt/keyrings/docker.asc
    printf 'deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu %s stable\n' "$VERSION_CODENAME" > /etc/apt/sources.list.d/docker.list
    apt-get update
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  fi
  systemctl enable --now docker
}
