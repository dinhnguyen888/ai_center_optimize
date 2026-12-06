"""Replace canned replies only inside the current internal user's OdooBot chat.

The bot partner is a display identity; actual AI tool authority always comes from
that human user. Group channels, mentions and portal onboarding retain base logic.
"""

from odoo import models


class MailBot(models.AbstractModel):
    _inherit = "mail.bot"

    def _apply_logic(self, record, values, command=None):
        """Delegate owned direct chat replies to the durable AI outbox hook."""
        if record._name == "discuss.channel" and record.sudo(False)._is_ai_chat():
            return
        return super()._apply_logic(record, values, command=command)
