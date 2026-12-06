"""Private Odoo-to-AI bridge and signed per-user authority.

The service key authenticates this backend, while an HMAC envelope identifies the
current Odoo user/company. Model Context Protocol (MCP) callbacks must verify this
authority again before using ORM; the browser never receives backend credentials.
"""

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import urlsplit

import requests
from odoo.exceptions import AccessError, UserError

from odoo import _, api, models


class AIServiceError(UserError):
    """Carry a safe HTTP category for bounded outbox recovery, without response data."""

    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


class AIService(models.AbstractModel):
    """Keep configured credentials and signing helpers behind private model methods."""

    _name = "ai.service"
    _description = "Private AI service bridge"

    @api.model
    def _configuration(self):
        """Read admin configuration after checking internal-user access.

        Returns private URL/key/secret/tenant to server code only. Narrow sudo reads
        system parameters because normal internal users cannot administer them.
        Missing/unsafe configuration fails; credentials are never returned by routes.
        """
        if not self.env.user.has_group("base.group_user"):
            raise AccessError(_("Only internal users can use AI."))
        parameters_sudo = self.env["ir.config_parameter"].sudo()
        values = {
            name: parameters_sudo.get_param("ai_intergration." + name, "")
            for name in ("url", "key", "secret", "tenant", "collect_samples")
        }
        parsed = urlsplit(values["url"])
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or not values["key"]
            or len(values["secret"]) < 32
            or not values["tenant"]
        ):
            raise UserError(_("AI service configuration is incomplete."))
        return values

    @api.model
    def _sign(self, value, secret):
        """Sign canonical JSON, returning a header-only proof, without recording it."""
        raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        body = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        return (
            body
            + "."
            + hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
        )

    @api.model
    def _actor(self, config):
        """Build short-lived current-user grants; do not accept browser-supplied roles."""
        now = int(time.time())
        roles = ["service_user"]
        if config.get("collect_samples") == "true":
            roles.append("sample_collect")
        if self.env.user.has_group("sales_team.group_sale_salesman"):
            roles += ["odoo_read", "odoo_write"]
        if self.env.user.has_group("sales_team.group_sale_manager"):
            roles.append("odoo_delete")
        proof = {
            "aud": "ai-service",
            "tenant_id": config["tenant"],
            "uid": self.env.uid,
            "company_ids": self.env.companies.ids,
            "role_ids": roles,
            "iat": now,
            "exp": now + 1800,
        }
        return self._sign(proof, config["secret"])

    @api.model
    def _headers(self, config):
        """Return server-only auth headers for the current user and allowed companies."""
        return {
            "Authorization": "Bearer " + config["key"],
            "X-AI-Actor": self._actor(config),
        }

    @api.model
    def _call(self, method, path, payload=None):
        """Call the fixed AI base URL with a bounded timeout, returning JSON.

        path is server-generated, never a model URL. Network failures return a
        translated error without upstream bodies, credentials or private paths.
        """
        config = self._configuration()
        try:
            response = requests.request(
                method,
                config["url"].rstrip("/") + path,
                json=payload,
                headers=self._headers(config),
                timeout=(5, 30),
            )
            response.raise_for_status()
            return response.json()
        except requests.HTTPError as error:
            raise AIServiceError(
                _("The AI service rejected the request."), error.response.status_code
            ) from None
        except (requests.RequestException, ValueError):
            raise AIServiceError(_("The AI service is unavailable.")) from None

    @api.model
    def _upload(self, filename, data, mimetype):
        """Upload one permitted bounded document to the configured AI service only."""
        if len(data) > 10000000:
            raise UserError(_("The OCR document is too large."))
        config = self._configuration()
        try:
            response = requests.post(
                config["url"].rstrip("/") + "/api/v1/uploads",
                headers=self._headers(config),
                data={"company_id": str(self.env.company.id)},
                files={"file": (filename, data, mimetype)},
                timeout=(5, 30),
            )
            response.raise_for_status()
            return response.json()
        except requests.HTTPError as error:
            raise AIServiceError(
                _("The OCR document was rejected."), error.response.status_code
            ) from None
        except (requests.RequestException, ValueError):
            raise AIServiceError(_("The OCR document could not be uploaded.")) from None
