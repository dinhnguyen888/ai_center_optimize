"""Provision the backend bridge in an explicitly managed Odoo database.

This file runs inside `odoo shell`, whose administrator environment is available
as `env`. Elevated access is confined to initial account/configuration setup;
all runtime Sales tools still execute as the signed, ordinary Odoo actor.
"""

import json
import os
import secrets
from pathlib import Path

config = json.loads(Path("/run/ai-center-deployment.json").read_text())
parameters = env["ir.config_parameter"]
for name, value in {
    "url": config["ai_url"],
    "key": config["service_key"],
    "secret": config["delegation_secret"],
    "tenant": "odoo",
    "collect_samples": "false",
}.items():
    parameters.set_param("ai_intergration." + name, value)
if not parameters.get_param("ai_center.managed_bootstrap"):
    env.ref("base.user_admin").write(
        {"login": "admin", "password": config["admin_password"]}
    )
    parameters.set_param("ai_center.managed_bootstrap", "true")
bridge = env.ref("ai_intergration.user_ai_bridge", raise_if_not_found=False)
if not bridge:
    bridge = (
        env["res.users"]
        .with_context(no_reset_password=True)
        .create(
            {
                "name": "AI Service Bridge",
                "login": "ai-center-bridge",
                "password": secrets.token_urlsafe(48),
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            env.ref("ai_intergration.group_ai_bridge").id,
                            env.ref("base.group_user").id,
                        ],
                    )
                ],
            }
        )
    )
    env["ir.model.data"].create(
        {
            "module": "ai_intergration",
            "name": "user_ai_bridge",
            "model": "res.users",
            "res_id": bridge.id,
            "noupdate": True,
        }
    )
key = config.get("odoo_key")
if not key:
    key = (
        env["res.users.apikeys"]
        .with_user(bridge)
        .sudo()
        ._generate("rpc", "AI Center managed bridge", None)
    )
company_ids = bridge.company_ids.ids
# Persist the key before commit so a failed transaction can be retried without logging it.
result = Path("/run/ai-center-bootstrap/result.json")
result.write_text(json.dumps({"odoo_key": key, "company_ids": company_ids}))
result.chmod(0o600)
env.cr.commit()
print("AI bridge configured; no credential values printed.")
