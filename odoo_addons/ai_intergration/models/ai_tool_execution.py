"""Transactional idempotency evidence for AI-triggered Odoo draft operations.

An action ID identifies a single MCP call. The execution row and business change
commit in the same database transaction, so a successful receipt proves a committed
operation. Transport timeouts must be reconciled instead of replaying a new ID.
"""

from odoo import fields, models


class AIToolExecution(models.Model):
    """Bridge-only execution ledger; ordinary users cannot forge completion rows."""

    _name = "ai.tool.execution"
    _description = "AI tool execution"
    _check_company_auto = True
    _sql_constraints = [
        ("action_unique", "unique(action_id)", "The AI action ID must be unique.")
    ]

    action_id = fields.Char(required=True, readonly=True, index=True)
    user_id = fields.Many2one("res.users", required=True, readonly=True)
    company_id = fields.Many2one(
        "res.company", required=True, readonly=True, index=True
    )
    tool = fields.Char(required=True, readonly=True)
    arguments_hash = fields.Char(required=True, readonly=True)
    result = fields.Text(required=True, readonly=True)
