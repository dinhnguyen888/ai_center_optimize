from uuid import NAMESPACE_URL, uuid5

from odoo.exceptions import AccessError, UserError
from odoo.tools.mail import html2plaintext

from odoo import _, api, models


class DiscussChannel(models.Model):
    """Extension point for AIbot conversations in Discuss."""

    _inherit = "discuss.channel"

    @api.model
    def get_ai_chat(self):
        """Return the current internal user's canonical conversation with OdooBot."""
        if not self.env.user.has_group("base.group_user"):
            raise AccessError(_("Only internal users can open the AI conversation."))
        bot = self.env.ref("base.partner_root")
        return self.channel_get([bot.id]).id

    def _is_ai_chat(self):
        """Recognize only the current internal user's private two-person bot chat.

        Native mail posting may elevate the environment. Drop that elevation
        before checking membership, identity or deriving signed business roles.
        """
        self.ensure_one()
        channel = self.sudo(False)
        if not channel.env.user.has_group("base.group_user"):
            return False
        return channel.channel_type == "chat" and set(
            channel.channel_member_ids.partner_id.ids
        ) == {
            channel.env.user.partner_id.id,
            channel.env.ref("base.partner_root").id,
        }

    def _message_post_after_hook(self, message, msg_vals):
        """Retain native mail behavior, then enqueue once from the persisted message.

        Only human comments in the owned OdooBot chat enter the local outbox. No
        upstream inference/admission runs in this transaction. Bot replies cannot
        recursively submit jobs, and the native message ID supplies stable dedupe.
        """
        result = super()._message_post_after_hook(message, msg_vals)
        channel = self.sudo(False)
        if (
            channel._is_ai_chat()
            and message.message_type == "comment"
            and message.author_id == channel.env.user.partner_id
        ):
            question = html2plaintext(message.body or "").strip()
            if question or message.attachment_ids:
                attachments = message.attachment_ids.sudo(False)
                if attachments and (
                    len(attachments) != 1
                    or attachments.file_size > 10000000
                    or attachments.mimetype
                    not in ("application/pdf", "image/png", "image/jpeg")
                ):
                    raise UserError(
                        _("Send one PDF, PNG or JPEG document up to 10 MB per message.")
                    )
                stamp = message.create_date.strftime("%Y%m%dT%H%M%SZ")
                identity = uuid5(
                    NAMESPACE_URL, f"{self.env.cr.dbname}:mail.message:{message.id}"
                )
                channel.env["ai.request"]._submit(
                    question or "Extract text from this document.",
                    channel.id,
                    f"{stamp}_{identity}",
                    kind="ocr" if message.attachment_ids else "answer",
                    ocr=bool(message.attachment_ids),
                    source_message=message,
                    sale_order_id=channel.env.context.get("ai_sale_order_id"),
                )
        return result
