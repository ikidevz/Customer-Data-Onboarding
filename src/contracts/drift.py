from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from rapidfuzz import fuzz

from src.conform.dates import DateParseError, parse_date, parse_timestamp, slash_evidence
from src.conform.numbers import NumberParseError, parse_decimal

if TYPE_CHECKING:
    from src.mapping.models import ContractColumn
    from src.settings import Tenant

RENAME_SIMILARITY = 80
TYPE_CHANGE_SHARE = 0.05


@dataclass
class DriftEvent:
    entity: str
    kind: str  # additive | removed_optional | removed_required | rename_candidate | type_change
    column: str
    candidate: str | None = None
    similarity: float | None = None
    decision: str = "accepted"  # accepted | warned | blocked | needs_approval | approved
    approved_by: str | None = None

    @property
    def unresolved(self) -> bool:
        return self.decision in ("blocked", "needs_approval")


def _left_common(col: str, order: list[str], common: set[str]) -> str | None:
    left = None
    for c in order:
        if c == col:
            return left
        if c in common:
            left = c
    return left


def find_rename_candidates(
    expected: list[str], actual: list[str]
) -> tuple[list[tuple[str, str, float]], list[str], list[str]]:
    """Returns (renames [(old, new, similarity)], removed, added). A rename candidate is an extra column with header similarity
    >= 80, or one sitting in the same position (same left neighbour among the shared columns)."""
    common = set(expected) & set(actual)
    missing = [c for c in expected if c not in common]
    extra = [c for c in actual if c not in common]
    renames: list[tuple[str, str, float]] = []
    claimed: set[str] = set()
    for m in missing:
        left_m = _left_common(m, expected, common)
        best: tuple[float, str] | None = None
        for e in extra:
            if e in claimed:
                continue
            sim = fuzz.ratio(m, e)
            positional = _left_common(e, actual, common) == left_m
            if (sim >= RENAME_SIMILARITY or positional) and (best is None or sim > best[0]):
                best = (sim, e)
        if best:
            claimed.add(best[1])
            renames.append((m, best[1], round(best[0], 2)))
    renamed_old = {o for o, _, _ in renames}
    return renames, [m for m in missing if m not in renamed_old], [e for e in extra if e not in claimed]


def approved_rename(
    approvals: list[dict[str, Any]], tenant: str, entity: str, old: str, new: str
) -> dict[str, Any] | None:
    return next(
        (
            a
            for a in approvals
            if a.get("tenant") == tenant
            and a.get("entity") == entity
            and a.get("column") == old
            and a.get("candidate") == new
            and a.get("kind", "rename") == "rename"
        ),
        None,
    )


def type_failures(values: list[str | None], ctype: str, tenant: Tenant) -> tuple[int, int]:
    """(unparseable, total non-null) for one column of one file."""
    vals = [v for v in values if v is not None and v.strip() != "" and v.strip() not in tenant.null_tokens]
    bad = 0
    evidence = slash_evidence(vals) if ctype == "date" else None
    for v in vals:
        try:
            if ctype == "decimal":
                parse_decimal(v, tenant.decimal_separator, tenant.thousands_separator)
            elif ctype == "date":
                parse_date(v, convention=tenant.date_convention, tz=tenant.timezone, file_evidence=evidence)
            elif ctype == "timestamp":
                parse_timestamp(v, tenant.timezone)
        except (NumberParseError, DateParseError):
            bad += 1
    return bad, len(vals)


def classify(
    tenant: Tenant,
    entity: str,
    contract: dict[str, ContractColumn],
    expected_order: list[str],
    header: list[str],
    approvals: list[dict[str, Any]],
    failures: dict[str, tuple[int, int]],
) -> list[DriftEvent]:
    events: list[DriftEvent] = []
    renames, removed, added = find_rename_candidates(expected_order, header)
    for old, new, sim in renames:
        ap = approved_rename(approvals, tenant.code, entity, old, new)
        events.append(
            DriftEvent(
                entity,
                "rename_candidate",
                old,
                new,
                sim,
                "approved" if ap else "needs_approval",
                ap.get("approved_by") if ap else None,
            )
        )
    for col in removed:
        spec = contract.get(col)
        required = spec is not None and not spec.nullable
        events.append(
            DriftEvent(
                entity,
                "removed_required" if required else "removed_optional",
                col,
                decision="blocked" if required else "warned",
            )
        )
    for col in added:
        events.append(DriftEvent(entity, "additive", col, decision="accepted"))
    for col, (bad, total) in failures.items():
        if total and bad / total > TYPE_CHANGE_SHARE:
            events.append(DriftEvent(entity, "type_change", col, decision="blocked"))
    return events
