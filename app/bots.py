"""Demo bot profiles use fake +1-555 numbers. They match like anyone else,
but Kinnect never sends a text to one."""

import re


def is_bot_phone(phone: str | None) -> bool:
    """True for +1-555-... numbers (any formatting). Area code 555 is not assigned
    to real US lines, so this never catches a real texter."""
    digits = re.sub(r"\D", "", phone or "")
    return digits.startswith("1555")
