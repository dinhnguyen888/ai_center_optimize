#!/usr/bin/env bash
# Install an independent managed Odoo 18/PostgreSQL stack; preserve persistent volumes.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
finish_install() {
  AIC_EXIT=$?
  if [[ -e /etc/ai-center/bootstrap/configuration.json ]]; then rm -- /etc/ai-center/bootstrap/configuration.json; fi
  if [[ "$AIC_EXIT" -ne 0 ]]; then
    echo 'Odoo installation incomplete. Inspect logs/backups before restarting; no database rollback was attempted.' >&2
  fi
}
trap finish_install EXIT
install_docker
if [[ -e /opt/odoo-center/.ai-center-managed && -f /opt/odoo-center/compose.yaml ]]; then
  docker compose --project-name ai-center-odoo --project-directory /opt/odoo-center -f /opt/odoo-center/compose.yaml stop odoo
fi
python3 "$AIC_REPO/script/lib/provision.py" odoo
AIC_COMPOSE=(docker compose --project-name ai-center-odoo --project-directory /opt/odoo-center -f /opt/odoo-center/compose.yaml)
"${AIC_COMPOSE[@]}" pull
"${AIC_COMPOSE[@]}" up -d --wait db
"${AIC_COMPOSE[@]}" stop odoo
# The managed marker and database preflight prevent taking over an unrelated database.
AIC_DB="$(python3 "$AIC_REPO/script/lib/provision.py" database)"
AIC_EXISTS="$("${AIC_COMPOSE[@]}" exec -T db psql -U odoo -p 55432 -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$AIC_DB'")"
if [[ "$AIC_EXISTS" == 1 && ! -e /opt/odoo-center/.database-managed ]]; then
  echo 'Refusing an existing database without the managed creation marker.' >&2; exit 1
fi
if [[ "$AIC_EXISTS" != 1 ]]; then
  touch /opt/odoo-center/.database-managed
  AIC_MODULE_ARGS=(-i ai_chatbot)
else
  install -d -m 0700 /opt/odoo-center/backups
  "${AIC_COMPOSE[@]}" exec -T db pg_dump -U odoo -p 55432 -Fc "$AIC_DB" > "/opt/odoo-center/backups/database-$(date -u +%Y%m%dT%H%M%S)-$$.dump"
  AIC_REGISTRY="$("${AIC_COMPOSE[@]}" exec -T db psql -U odoo -p 55432 -d "$AIC_DB" -tAc "SELECT to_regclass('public.ir_module_module')")"
  AIC_INSTALLED=0
  if [[ -n "$AIC_REGISTRY" ]]; then
    AIC_INSTALLED="$("${AIC_COMPOSE[@]}" exec -T db psql -U odoo -p 55432 -d "$AIC_DB" -tAc "SELECT count(*) FROM ir_module_module WHERE name IN ('ai_chatbot','ai_intergration') AND state='installed'")"
  fi
  if [[ "$AIC_INSTALLED" == 2 ]]; then
    AIC_MODULE_ARGS=(-u ai_intergration,ai_chatbot)
  else
    AIC_MODULE_ARGS=(-i ai_chatbot -u ai_intergration,ai_chatbot)
  fi
fi
"${AIC_COMPOSE[@]}" run --rm -T --no-deps odoo odoo -c /etc/odoo/odoo.conf -d "$AIC_DB" "${AIC_MODULE_ARGS[@]}" --without-demo=all --stop-after-init
# Use the image's real OS user so generated avatars never create root-owned filestore files.
AIC_ODOO_UID="$(docker run --rm --entrypoint id odoo:18.0 -u odoo)"
AIC_ODOO_GID="$(docker run --rm --entrypoint id odoo:18.0 -g odoo)"
install -d -m 0700 -o "$AIC_ODOO_UID" -g "$AIC_ODOO_GID" /etc/ai-center/bootstrap
install -m 0600 -o "$AIC_ODOO_UID" -g "$AIC_ODOO_GID" /etc/ai-center/deployment.json /etc/ai-center/bootstrap/configuration.json
"${AIC_COMPOSE[@]}" run --rm -T --no-deps \
  -v /etc/ai-center/bootstrap/configuration.json:/run/ai-center-deployment.json:ro \
  -v /etc/ai-center/bootstrap:/run/ai-center-bootstrap:rw \
  odoo odoo shell -c /etc/odoo/odoo.conf -d "$AIC_DB" --no-http < "$AIC_REPO/script/lib/odoo-bootstrap.py"
python3 "$AIC_REPO/script/lib/provision.py" bridge
"${AIC_COMPOSE[@]}" up -d --wait odoo
echo 'Odoo and both addons are active. Private login settings: /etc/ai-center/deployment.json'
