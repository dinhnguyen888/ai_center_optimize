from ceca_center.addons.ai_base import register_agent

from .agent import Availability, Balance, Inventory, check, lookup
from .models import Stock


def register(app, registry):
    registry.model(Stock)
    registry.ai.add("tool", "inventory.check_availability", Availability, check, role=Inventory.role)
    registry.ai.add("tool", "inventory.get_balance", Balance, lookup, role=Inventory.role)
    registry.ai.prompt(Inventory.prompt, (
        "Call exactly one inventory function. Copy the Vietnamese warehouse name after Kho "
        "without the word Kho. Copy the product code as sku. "
        "If the user requests a quantity, use inventory__check_availability. "
        "Example: Kho Hà Nội còn đủ 25 sản phẩm AB123? "
        'Arguments: {"warehouse":"Hà Nội","sku":"AB123","quantity":25}. '
        "If no quantity is requested, use inventory__get_balance."
    ))
    register_agent(registry, Inventory)
