"""Owner/company-scoped mapping between AI jobs and Odoo conversations.

AI answers are untrusted plain text. A terminal service receipt is persisted once;
stream deltas are temporary UI state. Request references remain stable across
retries and do not grant permission to another user's conversation.
"""

import hashlib
import json
import logging
import time
from datetime import datetime, timezone
from uuid import UUID

from odoo.exceptions import AccessError, UserError
from odoo.tools.mail import plaintext2html

from odoo import _, api, fields, models

from .ai_service import AIServiceError

_logger = logging.getLogger(__name__)


class AIRequest(models.Model):
    """Store a minimal private job mapping, preserving the existing Discuss chat."""

    _name = "ai.request"
    _description = "AI request"
    _check_company_auto = True
    _sql_constraints = [
        (
            "request_reference_unique",
            "unique(reference)",
            "The AI request reference must be unique.",
        ),
        (
            "source_message_unique",
            "unique(source_message_id)",
            "This message already has an AI request.",
        ),
    ]

    source_message_id = fields.Many2one(
        "mail.message", readonly=True, index=True, ondelete="set null"
    )
    request_payload = fields.Text(readonly=True)

    reference = fields.Char(required=True, readonly=True, index=True)
    user_id = fields.Many2one(
        "res.users",
        required=True,
        default=lambda self: self.env.user,
        readonly=True,
        index=True,
    )
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        readonly=True,
        index=True,
    )
    channel_id = fields.Many2one("discuss.channel", required=True, readonly=True)
    question = fields.Text(required=True, readonly=True)
    payload_hash = fields.Char(required=True, readonly=True)
    state = fields.Char(default="queued", readonly=True)
    answer = fields.Text(readonly=True)
    result = fields.Text(readonly=True)
    message_id = fields.Many2one("mail.message", readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        """Reject direct RPC creation; only the validated private bridge admits jobs."""
        raise AccessError(_("AI requests can only be created by the AI bridge."))

    def write(self, values):
        """Reject RPC edits to server-owned identity, request mapping and answers."""
        raise AccessError(_("AI requests can only be updated from service receipts."))

    @api.model
    def _submit(
        self,
        question,
        channel_id,
        reference,
        kind="answer",
        ocr=False,
        upload_id=None,
        source_message=None,
        sale_order_id=None,
    ):
        """Create an owned mapping and queue one AI job; role/company are server-owned.

        Inputs are bounded plain text and the canonical chat ID. The caller may
        request OCR only with its AI upload reference. No model is called inside
        Odoo and no business write occurs here. Remote errors abort this transaction.
        """
        if not self.env.user.has_group("base.group_user"):
            raise AccessError(_("Only internal users can use AI."))
        if (
            not isinstance(question, str)
            or len(question) > 4000
            or (not question.strip() and not ocr)
        ):
            raise UserError(_("Enter an AI question of at most 4000 characters."))
        canonical = self.env["discuss.channel"].get_ai_chat()
        if canonical != int(channel_id):
            raise AccessError(_("The AI conversation does not belong to this user."))
        try:
            stamp, random = reference.split("_", 1)
            UUID(random)
            created = (
                datetime.strptime(stamp, "%Y%m%dT%H%M%SZ")
                .replace(tzinfo=timezone.utc)
                .timestamp()
            )
        except (ValueError, AttributeError):
            raise UserError(_("Invalid AI request reference.")) from None
        payload = {
            "request_id": reference,
            "kind": kind,
            "company_id": str(self.env.company.id),
            "question": question,
            "ocr": bool(ocr),
        }
        if upload_id:
            payload["upload_id"] = upload_id
        if sale_order_id is not None:
            if type(sale_order_id) is not int or sale_order_id <= 0:
                raise UserError(_("Invalid sale order context."))
            order = self.env["sale.order"].browse(sale_order_id).exists()
            order.check_access("read")
            if not order or order.company_id != self.env.company:
                raise AccessError(_("The sale order context is not accessible."))
            payload["sale_order_id"] = order.id
        fingerprint = hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode()
        ).hexdigest()
        # The browser reference survives Odoo transaction retries and upstream response loss.
        self.env.cr.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (reference,)
        )
        row = self.search([("reference", "=", reference)], limit=1)
        if row:
            if row.payload_hash != fingerprint or row.channel_id.id != canonical:
                raise UserError(
                    _("The AI request reference conflicts with another payload.")
                )
            return {"id": row.id, "request_id": reference, "state": row.state}
        if not -60 <= time.time() - created <= 300:
            raise UserError(_("The AI request reference has expired."))
        receipt = (
            {"state": "pending_dispatch"}
            if source_message
            else self.env["ai.service"]._call("POST", "/api/v1/ai/invoke", payload)
        )
        row = super().create(
            {
                "reference": reference,
                "user_id": self.env.uid,
                "company_id": self.env.company.id,
                "channel_id": canonical,
                "question": question or "[OCR]",
                "payload_hash": fingerprint,
                "state": receipt["state"],
                "source_message_id": source_message.id if source_message else False,
                "request_payload": json.dumps(payload),
            }
        )
        return {"id": row.id, "request_id": reference, "state": row.state}

    def _refresh(self):
        """Fetch the owner's current receipt and persist a plain-text terminal answer.

        ACL/rules and explicit owner checks apply before any upstream request.
        Only completed receipts can finalize. Delayed callbacks cannot write other
        users' jobs; no raw HTML from an AI answer is trusted by the interface.
        """
        self.ensure_one()
        self.check_access("write")
        if self.user_id != self.env.user or self.company_id not in self.env.companies:
            raise AccessError(_("This AI request is not accessible."))
        self.env.cr.execute(
            "SELECT id FROM ai_request WHERE id=%s FOR UPDATE", (self.id,)
        )
        self.invalidate_recordset(["state", "message_id", "result"])
        if self.result:
            return json.loads(self.result)
        try:
            result = (
                self._dispatch()
                if self.state == "pending_dispatch"
                else self.env["ai.service"]._call(
                    "GET", "/api/v1/ai/requests/" + self.reference
                )
            )
        except AIServiceError as error:
            age = (fields.Datetime.now() - self.create_date).total_seconds()
            if error.status not in (400, 401, 403, 404, 409, 413, 422) and age < 900:
                raise
            result = {
                "state": "failed",
                "error": {"code": "ai_unavailable" if age < 900 else "outcome_unknown"},
            }
        except (UserError, AccessError):
            if (fields.Datetime.now() - self.create_date).total_seconds() < 900:
                raise
            result = {"state": "failed", "error": {"code": "outcome_unknown"}}
        values = {"state": result["state"]}
        if result["state"] not in ("pending_dispatch", "queued", "running"):
            answer = (result.get("result") or {}).get("answer") or ""
            values.update(answer=answer, result=json.dumps(result, ensure_ascii=False))
            if self.source_message_id and not self.message_id:
                channel = self.channel_id
                if (
                    not channel._is_ai_chat()
                    or self.source_message_id.author_id != self.env.user.partner_id
                ):
                    raise AccessError(_("The AI conversation is not accessible."))
                body = answer or _(
                    "AI could not complete or verify this request. Check the result before sending a new request."
                )
                message = channel.sudo().message_post(
                    body=plaintext2html(body),
                    author_id=self.env.ref("base.partner_root").id,
                    message_type="comment",
                    subtype_xmlid="mail.mt_comment",
                    silent=True,
                )
                values["message_id"] = message.id
        super().write(values)
        return result

    def _dispatch(self):
        """Admit an owned local outbox after its source message transaction committed.

        The caller holds a row lock and has checked owner/company access. OCR
        upload is committed in a separate phase so admission retries retain the
        same upload ID and payload. All remote calls use the real human actor.
        """
        self.ensure_one()
        payload = json.loads(self.request_payload)
        age = (fields.Datetime.now() - self.create_date).total_seconds()
        if age > 300:
            # Reconcile uncertain admission using its original ID; never repeat a write under a new ID.
            receipt = self.env["ai.service"]._call(
                "GET", "/api/v1/ai/requests/" + self.reference
            )
            super().write({"state": receipt["state"]})
            return receipt
        if payload["kind"] == "ocr" and not payload.get("upload_id"):
            attachments = self.source_message_id.attachment_ids
            if len(attachments) != 1:
                raise AIServiceError(_("Send one OCR document per message."), 422)
            attachment = attachments.sudo(False)
            try:
                attachment.check_access("read")
            except AccessError:
                raise AIServiceError(
                    _("The OCR document is no longer accessible."), 403
                ) from None
            upload = self.env["ai.service"]._upload(
                attachment.name, attachment.raw, attachment.mimetype
            )
            payload["upload_id"] = upload["upload_id"]
            super().write({"request_payload": json.dumps(payload)})
            return {"state": "pending_dispatch"}
        receipt = self.env["ai.service"]._call("POST", "/api/v1/ai/invoke", payload)
        super().write({"state": receipt["state"]})
        return receipt

    @api.model
    def _cron_refresh(self):
        """Finish a bounded outbox batch without requiring an open browser.

        The cron enumerates as its configured administrator, then drops elevation
        and revalidates each active owner's company before dispatch or finalizing.
        One failed job does not roll back other users' results or expose contents.
        """
        rows = self.search(
            [
                ("state", "in", ["pending_dispatch", "queued", "running"]),
                ("source_message_id", "!=", False),
            ],
            order="id",
            limit=30,
        )
        for row in rows:
            if not row.user_id.active or row.company_id not in row.user_id.company_ids:
                # Close only this invalid owner's outbox; do not publish content or call AI.
                super(AIRequest, row).write({"state": "cancelled"})
                continue
            try:
                with self.env.cr.savepoint():
                    row.with_user(row.user_id).sudo(False).with_context(
                        allowed_company_ids=[row.company_id.id]
                    )._refresh()
            except (UserError, AccessError):
                _logger.warning("AI outbox refresh unavailable for job %s", row.id)
