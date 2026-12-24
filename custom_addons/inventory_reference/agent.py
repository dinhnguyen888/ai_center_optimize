import re
import unicodedata

from pydantic import BaseModel, Field

from ceca_center.addons.ai_base import ReadAgent
from ceca_center.models.schemas import ServiceError
from .models import SKU, Stock


class Balance(BaseModel):
    """Get stock balance when no requested quantity is given."""

    warehouse: str = Field(min_length=1, max_length=64, description="Warehouse name without Kho")
    sku: str = Field(pattern=f"^{SKU}$", description="Product code")


class Availability(Balance):
    """Check if available stock covers a specific requested quantity."""

    quantity: int = Field(ge=1, le=1000000000)


def lookup(env, args):
    rows = env[Stock._name].search({"sku": args.sku, "warehouse": args.warehouse}, limit=2)
    if not rows:
        raise ServiceError(404, "stock_unknown")
    if len(rows) != 1:
        raise ServiceError(409, "stock_ambiguous")
    row = rows[0]
    return dict(row, available=row["on_hand"] - row["reserved"])


def check(env, args):
    row = lookup(env, args)
    return dict(row, quantity=args.quantity, missing=max(0, args.quantity - row["available"]))


def fold(text):
    text = unicodedata.normalize("NFD", text.casefold().replace("đ", "d"))
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


class Inventory(ReadAgent):
    _name = "inventory.assistant"
    role = "inventory_reader"
    prompt = "inventory.instructions"
    tools = ("inventory.check_availability", "inventory.get_balance")

    def matches(self, question):
        text = fold(question)
        return bool(re.search(r"\bton kho\b", text) or (
            re.search(r"\bkho\b", text) and re.search(rf"\b{SKU}\b", text, re.I)
        ))

    def validate_call(self, question, tool, args):
        text = fold(question)
        codes = re.findall(rf"\b{SKU}\b", text.upper())
        quantities = re.findall(r"(?<!\w)[+-]?[0-9]+\b", text)
        warehouse = re.escape(fold(args.warehouse))
        boundary = rf"(?=$|[?.!,]| (?:con|co|du|hien|ton|cho|la|de|{args.sku.lower()})\b)"
        if (codes != [args.sku] or not warehouse or args.warehouse not in question
                or len(re.findall(r"\bkho\b", text)) != 1
                or not re.search(rf"\bkho {warehouse}{boundary}", text)
                or quantities != ([str(args.quantity)] if isinstance(args, Availability) else [])):
            raise ServiceError(422, "inventory_question_unclear")

    def render(self, tool, result):
        text = (f"Kho {result['warehouse']} · {result['sku']} có {result['on_hand']} sản phẩm, "
                f"đã giữ {result['reserved']}, khả dụng {result['available']}.")
        if "missing" in result:
            detail = f"thiếu {result['missing']}" if result["missing"] else "đủ hàng"
            text += f" Cần {result['quantity']} sản phẩm, {detail}."
        return text
