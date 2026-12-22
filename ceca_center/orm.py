"""Public addon API."""
from ceca_center.core.orm import (
    Computed, Domain, Environment, Field, Many2many, Many2one, Model, One2many, Records, Rule,
)

__all__ = ["Computed", "Domain", "Environment", "Field", "Many2many", "Many2one",
           "Model", "One2many", "Records", "Rule"]
