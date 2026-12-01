"""Section 9.3.6 rule 3: numbers. Currency markers and separators are removed per tenant; failure -> R003."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_CUR = re.compile(r"(?i)^\s*(?:₱|php|p(?=\s*\d))\s*")
_CUR_END = re.compile(r"(?i)\s*(?:₱|php)\s*$")


class NumberParseError(ValueError):
    pass


def parse_decimal(text: str, decimal_sep: str = ".", thousands_sep: str = ",") -> Decimal:
    s = str(text).replace("\u00a0", " ").strip()
    if not s:
        raise NumberParseError("empty")
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    s = _CUR.sub("", s)
    s = _CUR_END.sub("", s)
    s = s.replace(" ", "")
    if s.startswith("-"):
        neg, s = (not neg), s[1:]
    elif s.startswith("+"):
        s = s[1:]
    if thousands_sep:
        s = s.replace(thousands_sep, "")
    if decimal_sep != ".":
        if "." in s:
            raise NumberParseError(f"unexpected '.' in {text!r}")
        s = s.replace(decimal_sep, ".")
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", s):
        raise NumberParseError(f"not a number: {text!r}")
    try:
        d = Decimal(s)
    except InvalidOperation as exc:
        raise NumberParseError(str(exc)) from exc
    return -d if neg else d
