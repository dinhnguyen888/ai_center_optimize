import re

from ceca_center.orm import Field, Model


SKU = r"[A-Z]{1,8}[0-9]{1,12}"


class Stock(Model):
    _name = "inventory_reference.stock"
    _acl = {
        "inventory_reader": {"read"},
        "inventory_manager": {"create", "read", "write", "unlink"},
    }
    _workspace_rules = _acl
    _constraints = {
        "invalid_sku": (("sku",), lambda sku: bool(re.fullmatch(SKU, sku))),
        "invalid_warehouse": (("warehouse",), lambda name: (
            0 < len(name) <= 64 and name == " ".join(name.split())
            and all(word.isalpha() for word in name.split())
        )),
        "invalid_stock": (("on_hand", "reserved"), lambda total, held: 0 <= held <= total),
    }

    sku = Field(required=True)
    warehouse = Field(required=True)
    on_hand = Field(int, required=True)
    reserved = Field(int, required=True)
