"""Demo bot profiles use fake +1-555 numbers. They match like anyone else,
but Kinnect never sends a text to one."""

import re


def is_bot_phone(phone: str | None) -> bool:
    """True for +1-555-... numbers (any formatting). Area code 555 is not assigned
    to real US lines, so this never catches a real texter."""
    digits = re.sub(r"\D", "", phone or "")
    return digits.startswith("1555")


SAMPLE_PREFIX = "web-sample-"


def is_sample_id(phone: str | None) -> bool:
    """True for "Try with a sample profile" runs in the browser demo. They see
    their matches, but nobody else ever sees them: not in match lists, not in
    new-match texts, not in organizer counts."""
    return str(phone or "").startswith(SAMPLE_PREFIX)
