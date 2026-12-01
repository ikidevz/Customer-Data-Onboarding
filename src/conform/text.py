"""Null tokens, mojibake repair, control characters (rules 1 and 2)."""

from __future__ import annotations

import re

import ftfy

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(value: str | None, null_tokens: list[str]) -> str | None:
    """Trim, apply null tokens, repair mojibake, drop control characters. Hostile strings stay plain text."""
    if value is None:
        return None
    v = value.strip()
    if v in null_tokens:
        return None
    if not v.isascii():
        v = ftfy.fix_encoding(v)  # mojibake only: no other 'fixes' (quotes, ligatures, widths) are wanted
    v = _CTRL.sub("", v)
    return v if v != "" else None
