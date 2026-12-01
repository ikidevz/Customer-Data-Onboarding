"""Bronze text -> typed canonical records, plus the reject rules (R001..R006). Assembly lives in `builder.py`."""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from src.conform.dates import DateParseError, parse_date, parse_timestamp, slash_evidence
from src.conform.masking import Masker
from src.conform.numbers import NumberParseError, parse_decimal
from src.conform.text import clean_text
from src.conform.units import normalise_unit
from src.mapping import synonyms as syn
from src.parse.bronze import pg_col

if TYPE_CHECKING:
    from src.mapping.models import ColumnMap, EntityMap, Mapping
    from src.settings import Settings, Tenant

R001, R002, R003, R004, R005, R006 = (
    "R001_NULL_REQUIRED",
    "R002_BAD_DATE",
    "R003_BAD_NUMBER",
    "R004_UNKNOWN_CODE",
    "R005_ORPHAN_REFERENCE",
    "R006_DUPLICATE_CONFLICT",
)
Q2, Q3, Q4 = Decimal("0.01"), Decimal("0.001"), Decimal("0.0001")
DATE_TARGETS = {"ordered_on", "invoice_date", "due_date", "paid_on"}
LINEAGE_COLS = ["_batch_id", "_source_file_id", "_source_row_number", "_mapping_version", "_row_hash", "_processed_at"]


def q(d: Decimal | None, places: Decimal) -> Decimal | None:
    return None if d is None else d.quantize(places, rounding=ROUND_HALF_UP)


@dataclass
class Rec:
    entity: str
    file_idx: int
    file_id: int
    row_number: int
    vals: dict[str, Any]
    payload: dict[str, Any] | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class Canonicalizer:
    def __init__(self, s: Settings, t: Tenant, mapping: Mapping, approvals: dict[str, list[dict[str, Any]]]):
        self.s, self.t, self.m = s, t, mapping
        self.approvals = approvals
        self.masker = Masker(s)
        self.tz = ZoneInfo(t.timezone)
        self.rejects: list[dict[str, Any]] = []
        self.stats: Counter[str] = Counter()
        self.pending_units: set[str] = set()
        self.now = datetime.now(UTC).replace(tzinfo=None)

    # ---- helpers ---------------------------------------------------------------------------------
    def reject(
        self,
        entity: str,
        file_id: int,
        row_number: int,
        code: str,
        detail: str,
        raw: dict[str, Any],
        status: str = "rejected",
    ) -> None:
        self.rejects.append(
            {
                "entity": entity,
                "source_file_id": file_id,
                "source_row_number": row_number,
                "reason_code": code,
                "reason_detail": detail,
                "payload": {k: v for k, v in raw.items() if v is not None and k not in ("_file_id", "_ingested_at")},
                "status": status,
            }
        )
        self.stats[f"reject:{code}"] += 1

    def _alts(self, em: EntityMap) -> dict[str, list[str]]:
        out: dict[str, list[str]] = defaultdict(list)
        for a in self.approvals.get("drift", []):
            if a.get("tenant") == self.t.code and a.get("entity") == em.name and a.get("kind", "rename") == "rename":
                out[a["column"]].append(a["candidate"])
        return out

    def _raw(self, row: dict[str, Any], cm: ColumnMap, alts: dict[str, list[str]]) -> str | None:
        for src in [cm.source, *alts.get(cm.source, [])]:
            v = clean_text(row.get(pg_col(src)), cm.null_tokens or self.t.null_tokens)
            if v is not None:
                return v
        return None

    def _convert(self, cm: ColumnMap, v: str, evidence: dict[str, str | None]) -> Any:
        t = self.t
        if cm.type == "decimal":
            return parse_decimal(v, t.decimal_separator, t.thousands_separator)
        if cm.type == "date":
            r = parse_date(v, convention=t.date_convention, tz=t.timezone, file_evidence=evidence.get(cm.source))
            if r.ambiguous:
                self.stats[f"ambiguous_dates:{cm.target}"] += 1
            return r.value
        if cm.type == "timestamp":
            dt = parse_timestamp(v, t.timezone)
            return dt.astimezone(self.tz).date() if cm.target in DATE_TARGETS else dt
        if cm.type == "integer":
            return int(parse_decimal(v))
        return v

    def _evidence(self, em: EntityMap, rows: list[dict[str, Any]], alts: dict[str, list[str]]) -> dict[str, str | None]:
        ev: dict[str, str | None] = {}
        for cm in em.columns:
            if cm.type == "date":
                cols = [cm.source, *alts.get(cm.source, [])]
                ev[cm.source] = slash_evidence([r.get(pg_col(c)) for r in rows for c in cols])
        return ev

    def canon(self, em: EntityMap, file_idx: int, file_id: int, rows: list[dict[str, Any]]) -> list[Rec]:
        """Typed canonical values for every row of one file. Failing rows go to reject with a reason code."""
        alts = self._alts(em)
        evidence = self._evidence(em, rows, alts)
        required = syn.REQUIRED.get(em.name, set()) | {cm.target for cm in em.columns if cm.required and cm.target}
        if em.name == "purchase_order":
            required |= {"status"}
            if em.lines_from_payload:
                required -= {"sku", "quantity", "unit", "unit_price"}
        status_ci = {k.lower(): v for k, v in em.status_map.items()}
        out: list[Rec] = []
        for r in rows:
            vals: dict[str, Any] = {}
            errs: list[tuple[str, str]] = []
            for cm in em.columns:
                if not cm.target:
                    continue
                raw = self._raw(r, cm, alts)
                if raw is None:
                    vals.setdefault(cm.target, None)
                    continue
                try:
                    v = self._convert(cm, raw, evidence)
                    if cm.target == "unit":
                        canon = em.unit_map.get(normalise_unit(raw))
                        if canon is None:
                            self.pending_units.add(raw)
                            raise KeyError(f"unit {raw!r}")
                        v = canon
                    elif cm.target == "status":
                        canon = status_ci.get(raw.lower()) if em.status_map else raw
                        if canon is None:
                            raise KeyError(f"status {raw!r}")
                        v = canon
                    vals[cm.target] = v if cm.target not in vals or vals[cm.target] is None else vals[cm.target]
                except NumberParseError as exc:
                    (errs if cm.target in required else []).append((R003, f"{cm.target}: {exc}"))
                    vals.setdefault(cm.target, None)
                except DateParseError as exc:
                    (errs if cm.target in required else []).append((R002, f"{cm.target}: {exc}"))
                    vals.setdefault(cm.target, None)
                except KeyError as exc:
                    errs.append((R004, str(exc).strip("\"'")))
                    vals.setdefault(cm.target, None)
            for tgt in sorted(required):
                nested_line_field = em.lines_from_payload and tgt in ("sku", "quantity", "unit", "unit_price")
                if (tgt not in vals or vals[tgt] is None) and not nested_line_field:
                    errs.append((R001, tgt))
            if errs:
                code, _detail = errs[0]
                self.reject(em.name, file_id, r["_row_number"], code, "; ".join(f"{c}:{d}" for c, d in errs), r)
                continue
            out.append(Rec(em.name, file_idx, file_id, r["_row_number"], vals, r.get("_payload"), dict(r.items())))
        return out

    def lines_from_payload(self, em: EntityMap, rec: Rec) -> list[dict[str, Any]]:
        items = (rec.payload or {}).get(em.lines_from_payload or "") or []
        lines = []
        status_units = em.unit_map
        for item in items:
            vals: dict[str, Any] = {}
            try:
                for canon_field, key in em.line_fields.items():
                    raw = clean_text(None if item.get(key) is None else str(item.get(key)), self.t.null_tokens)
                    if raw is None:
                        vals[canon_field] = None
                    elif canon_field in ("quantity", "unit_price", "line_amount"):
                        vals[canon_field] = parse_decimal(raw, ".", "")
                    elif canon_field == "unit":
                        c = status_units.get(normalise_unit(raw))
                        if c is None:
                            self.pending_units.add(raw)
                            raise KeyError(f"unit {raw!r}")
                        vals[canon_field] = c
                    else:
                        vals[canon_field] = raw
                miss = [f for f in ("sku", "quantity", "unit", "unit_price") if vals.get(f) is None]
                if miss:
                    self.reject(em.name, rec.file_id, rec.row_number, R001, f"line missing {miss}", rec.raw)
                    continue
                lines.append(vals)
            except NumberParseError as exc:
                self.reject(em.name, rec.file_id, rec.row_number, R003, f"line: {exc}", rec.raw)
            except KeyError as exc:
                self.reject(em.name, rec.file_id, rec.row_number, R004, str(exc).strip("\"'"), rec.raw)
        return lines

    # ---- row hash ----------------------------------------------------------------------------------------
    @staticmethod
    def row_hash(*vals: Any) -> str:
        return hashlib.md5(
            "|".join("" if v is None else str(v) for v in vals).encode(), usedforsecurity=False
        ).hexdigest()


def dedupe(sil: Canonicalizer, recs: list[Rec], key_field: str) -> list[Rec]:
    """Within one file: identical repeats collapse, conflicting repeats keep the first and reject the rest (R006)."""
    seen: dict[tuple[int, Any], Rec] = {}
    out: list[Rec] = []
    for r in recs:
        k = (r.file_idx, r.vals.get(key_field))
        if k in seen:
            if seen[k].vals != r.vals:
                sil.reject(
                    r.entity, r.file_id, r.row_number, R006, f"{key_field}={k[1]} repeats with different values", r.raw
                )
            else:
                sil.stats["duplicates_collapsed"] += 1
            continue
        seen[k] = r
        out.append(r)
    return out
