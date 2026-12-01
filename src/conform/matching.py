"""Section 9.3.7: supplier identity. Tax-ID hash first, then normalised name, then fuzzy name, with reviewed merges honoured."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz, process

_LEGAL = re.compile(r"\b(inc|incorporated|corp|corporation|co|company|ltd|llc)\b\.?", re.I)


def normalize_name(name: str) -> str:
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower().replace("&", " and ")
    s = _LEGAL.sub(" ", s)
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", s).split())


@dataclass
class Supplier:
    key: int
    normalized: str
    members: dict[str, int] = field(default_factory=dict)  # raw name -> occurrences
    tax_hash: str | None = None
    first_file_id: int = 0

    def canonical(self) -> str:
        """Most frequent raw name; ties go to the shorter, then alphabetical (so the result never depends on arrival order)."""
        return sorted(self.members, key=lambda n: (-self.members[n], len(n), n))[0]


@dataclass
class Decision:
    raw_name: str
    normalized: str
    supplier_key: int
    decision: str  # tax_id_match | auto_match | review | new | approved_merge
    score: float | None
    candidate_key: int | None = None


class SupplierResolver:
    def __init__(
        self, auto: float, review: float, scorer: str = "token_sort_ratio", merges: list[dict[str, Any]] | None = None
    ):
        self.auto, self.review = auto, review
        self.scorer = getattr(fuzz, scorer)
        self.suppliers: list[Supplier] = []
        self.by_tax: dict[str, Supplier] = {}
        self.by_norm: dict[str, Supplier] = {}
        self.by_alias: dict[str, Decision] = {}
        self.merges = {m["alias"]: m["supplier_canonical"] for m in (merges or [])}

    def _new(self, norm: str, tax: str | None, file_id: int) -> Supplier:
        s = Supplier(key=len(self.suppliers) + 1, normalized=norm, tax_hash=tax, first_file_id=file_id)
        self.suppliers.append(s)
        self.by_norm.setdefault(norm, s)
        if tax:
            self.by_tax[tax] = s
        return s

    def resolve(self, raw_name: str, tax_hash: str | None, file_id: int, count: int = 1) -> Decision:
        norm = normalize_name(raw_name)
        if raw_name in self.by_alias:
            d = self.by_alias[raw_name]
            self.suppliers[d.supplier_key - 1].members[raw_name] = (
                self.suppliers[d.supplier_key - 1].members.get(raw_name, 0) + count
            )
            return d
        sup: Supplier | None = None
        decision, score, cand = "new", None, None
        if tax_hash and tax_hash in self.by_tax:
            sup, decision, score = self.by_tax[tax_hash], "tax_id_match", 100.0
        elif norm in self.by_norm:
            sup, decision, score = self.by_norm[norm], "auto_match", 100.0
        elif raw_name in self.merges:
            target = normalize_name(self.merges[raw_name])
            sup = self.by_norm.get(target)
            if sup:
                decision, score = "approved_merge", None
        if sup is None and self.by_norm:
            best = process.extractOne(norm, list(self.by_norm), scorer=self.scorer)
            if best:
                cand_sup, sc = self.by_norm[best[0]], float(best[1])
                score = round(sc, 2)
                if sc >= self.auto:
                    sup, decision = cand_sup, "auto_match"
                elif sc >= self.review:
                    decision, cand = "review", cand_sup.key
        if sup is None:
            sup = self._new(norm, tax_hash, file_id)
        elif tax_hash and not sup.tax_hash:
            sup.tax_hash = tax_hash
            self.by_tax.setdefault(tax_hash, sup)
        sup.members[raw_name] = sup.members.get(raw_name, 0) + count
        d = Decision(raw_name, norm, sup.key, decision, score, cand)
        self.by_alias[raw_name] = d
        return d
