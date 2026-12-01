"""Shared parse types and naming rules (section 8.0 'Naming')."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from src.exceptions import Quarantine

_C1 = re.compile(r"(.)([A-Z][a-z]+)")
_C2 = re.compile(r"([a-z0-9])([A-Z])")


def snake(name: str) -> str:
    """Lower-case, camelCase split, non-alphanumerics -> '_', repeats collapsed, trimmed."""
    s = _C1.sub(r"\1_\2", str(name))
    s = _C2.sub(r"\1_\2", s)
    s = re.sub(r"[^0-9a-zA-Z]+", "_", s).strip("_").lower()
    return re.sub(r"_+", "_", s)


def dedupe_names(names: list[str]) -> list[str]:
    """Collisions get _2, _3. Empty names become col_<n>."""
    seen: Counter[str] = Counter()
    out: list[str] = []
    for i, n in enumerate(names, 1):
        n = n or f"col_{i}"
        seen[n] += 1
        out.append(n if seen[n] == 1 else f"{n}_{seen[n]}")
    return out


@dataclass
class ParsedRow:
    row_number: int
    values: dict[str, str | None]
    warnings: str | None = None
    payload: dict[str, Any] | None = None


@dataclass
class ParsedTable:
    source: str  # sheet name, 'csv', or document type
    columns: list[str]
    rows: list[ParsedRow] = field(default_factory=list)
    rows_read: int = 0
    excluded: Counter[str] = field(default_factory=Counter)
    warnings: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def rows_parsed(self) -> int:
        return len(self.rows)

    def stats(self) -> dict[str, Any]:
        return {
            "rows_read": self.rows_read,
            "rows_parsed": self.rows_parsed,
            "excluded": dict(self.excluded),
            "warnings": self.warnings[:20],
            **self.meta,
        }


DEFAULT_SKIP = [r"^subtotal", r"^total", r"^grand total"]


__all__ = ["DEFAULT_SKIP", "ParsedRow", "ParsedTable", "Quarantine", "dedupe_names", "snake"]
