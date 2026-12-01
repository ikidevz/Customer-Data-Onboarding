"""Silver assembly: turn canonical records into the silver tables for one tenant.

`SilverBuilder.run()` is a *full, deterministic rebuild*: the same bronze rows always give the same silver tables, whatever
order the files arrived in (see docs/adr/0005). Each stage is a small method; `run()` reads as the pipeline:

    select files -> canonicalise -> resolve suppliers -> assemble POs / invoices / payments -> write tables
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from src import db
from src.conform.matching import SupplierResolver
from src.conform.silver import (
    LINEAGE_COLS,
    Q2,
    Q3,
    Q4,
    R001,
    R005,
    R006,
    Canonicalizer,
    Rec,
    dedupe,
    q,
)
from src.conform.units import normalise_unit
from src.parse import period_key

if TYPE_CHECKING:
    from src.db import Conn
    from src.mapping.models import Mapping
    from src.settings import Settings, Tenant

Vals = dict[str, Any]
SILVER_TABLES = (
    "supplier",
    "supplier_alias",
    "item",
    "uom_map",
    "purchase_order",
    "po_line",
    "invoice",
    "payment",
    "reject",
)


@dataclass
class PoBundle:
    """One purchase order as the latest file that carried it described it."""

    head: Vals
    file_id: int
    row: int
    file_idx: int
    lines: list[Vals] = field(default_factory=list)


@dataclass
class PaymentRec:
    vals: Vals
    file_id: int
    row: int
    file_idx: int
    derived: bool
    raw: Vals


class SilverBuilder:
    def __init__(
        self, conn: Conn, s: Settings, t: Tenant, mapping: Mapping, approvals: dict[str, list[Vals]], batch_id: str
    ):
        self.conn, self.s, self.t, self.m, self.batch_id = conn, s, t, mapping, batch_id
        self.approvals = approvals
        self.canon = Canonicalizer(s, t, mapping, approvals)
        self.masker = self.canon.masker
        self.bronze = s.schema_name("bronze", t.code)
        self.silver = s.schema_name("silver", t.code)
        self.files: list[Vals] = []
        self.idx_of: dict[int, int] = {}
        self.recs: dict[str, list[Rec]] = {}
        self.resolver = SupplierResolver(
            s.match_auto_threshold, s.match_review_threshold, s.match_scorer, approvals.get("merge", [])
        )
        self.observations: dict[tuple[str, str | None], Vals] = {}
        self.key_of_code: dict[str, int] = {}
        self.pos: dict[str, PoBundle] = {}
        self.invoices: dict[str, Rec] = {}
        self.payments: dict[str, PaymentRec] = {}
        self.first_seen: dict[int, date] = {}
        self.item_key: dict[str, int] = {}
        self.items: dict[str, Vals] = {}
        self.good_invoices: set[str] = set()
        self.counts: Counter[str] = Counter()

    # ------------------------------------------------------------------------------------------------- orchestration
    def run(self) -> dict[str, Any]:
        self._select_files()
        self._load_records()
        self._resolve_suppliers()
        self._assemble_purchase_orders()
        self._assemble_invoices()
        self._assemble_payments()
        self._clear_tables()
        self._write_items()
        self._write_purchase_orders()
        self._write_invoices()
        self._write_payments()
        self._write_suppliers()
        self._write_reference_and_rejects()
        return self._summary()

    def _lineage(self, file_id: int, row: int, row_hash: str) -> list[Any]:
        return [self.batch_id, file_id, row, self.m.version, row_hash, self.canon.now]

    # ------------------------------------------------------------------------------------------------- 1. files
    def _select_files(self) -> None:
        """Parsed files without unresolved drift, ordered by the period in the name so arrival order cannot matter."""
        self.files = db.fetch_all(
            self.conn,
            "SELECT file_id, file_name FROM platform.file_manifest m WHERE tenant_code=%s AND status='parsed' AND NOT EXISTS "
            "(SELECT 1 FROM platform.drift_events d WHERE d.file_id=m.file_id AND d.policy_decision IN ('blocked','needs_approval'))",
            (self.t.code,),
        )
        self.files.sort(key=lambda f: (period_key(f["file_name"]), f["file_name"]))
        self.idx_of = {f["file_id"]: i for i, f in enumerate(self.files)}
        parsed = db.scalar(
            self.conn,
            "SELECT count(*) FROM platform.file_manifest WHERE tenant_code=%s AND status='parsed'",
            (self.t.code,),
        )
        self.canon.stats["files_excluded_by_drift"] = parsed - len(self.files)

    # ------------------------------------------------------------------------------------------------- 2. records
    def _load_records(self) -> None:
        for em in self.m.entities:
            if not db.table_exists(self.conn, self.bronze, em.bronze_table):
                self.recs[em.name] = []
                continue
            rows = db.fetch_all(
                self.conn,
                db.T(
                    "SELECT * FROM {t} WHERE _file_id = ANY(%s) ORDER BY _file_id, _row_number",
                    t=(self.bronze, em.bronze_table),
                ),
                ([f["file_id"] for f in self.files],),
            )
            by_file: dict[int, list[Vals]] = defaultdict(list)
            for r in rows:
                by_file[r["_file_id"]].append(r)
            out: list[Rec] = []
            for fid in sorted(by_file, key=lambda x: self.idx_of[x]):
                out += self.canon.canon(em, self.idx_of[fid], fid, by_file[fid])
            self.recs[em.name] = out

    # ------------------------------------------------------------------------------------------------- 3. suppliers
    def _party_records(self) -> list[Rec]:
        return self.recs.get("supplier", []) + self.recs.get("purchase_order", []) + self.recs.get("invoice", [])

    def _resolve_suppliers(self) -> None:
        """Tax-anchored names first, then the rest, each in a fixed order, so identities never depend on arrival."""
        tax_by_code: dict[str, str] = {}
        for r in self._party_records():
            code, tax = r.vals.get("supplier_code"), r.vals.get("supplier_tax_id")
            if code and tax:
                tax_by_code.setdefault(code, tax)
        code_names: dict[str, list[str]] = defaultdict(list)
        for r in self._party_records():
            name = r.vals.get("supplier_name")
            if not name:
                continue
            tax = r.vals.get("supplier_tax_id") or tax_by_code.get(r.vals.get("supplier_code") or "")
            obs = self.observations.setdefault((name, self.masker.tax_hash(tax)), {"count": 0, "file_id": r.file_id})
            obs["count"] += 1
            obs["file_id"] = min(obs["file_id"], r.file_id)
            if r.vals.get("supplier_code"):
                code_names[r.vals["supplier_code"]].append(name)
        for (name, tax_hash), obs in sorted(
            self.observations.items(), key=lambda kv: (kv[0][1] is None, kv[0][0].lower(), kv[0][0], kv[0][1] or "")
        ):
            self.resolver.resolve(name, tax_hash, obs["file_id"], obs["count"])
        for code, names in sorted(code_names.items()):
            for n in sorted(names):
                if n in self.resolver.by_alias:
                    self.key_of_code[code] = self.resolver.by_alias[n].supplier_key
                    break

    def _supplier_key(self, vals: Vals) -> int | None:
        name = vals.get("supplier_name")
        if name and name in self.resolver.by_alias:
            return self.resolver.by_alias[name].supplier_key
        return self.key_of_code.get(vals.get("supplier_code") or "")

    # ------------------------------------------------------------------------------------------------- 4. assembly
    def _assemble_purchase_orders(self) -> None:
        em = self.m.entity("purchase_order")
        if em is None:
            return
        nested = bool(em.lines_from_payload)
        by_file: dict[int, list[Rec]] = defaultdict(list)
        for r in self.recs["purchase_order"]:
            by_file[r.file_idx].append(r)
        for fi in sorted(by_file):
            per_po: dict[str, PoBundle] = {}
            for r in by_file[fi]:
                self._add_po_record(per_po, r, fi, nested)
            self.pos.update(per_po)  # a later file replaces the whole PO

    def _add_po_record(self, per_po: dict[str, PoBundle], r: Rec, fi: int, nested: bool) -> None:
        em = self.m.entity("purchase_order")
        assert em is not None
        po = r.vals["po_number"]
        lines = [r.vals] if not nested else self.canon.lines_from_payload(em, r)
        if nested and not lines:
            if not (r.payload or {}).get(em.lines_from_payload or ""):
                self.canon.reject("purchase_order", r.file_id, r.row_number, R001, "PO document has no lines", r.raw)
            return
        cur = per_po.get(po)
        if cur is None:
            cur = per_po[po] = PoBundle(head=r.vals, file_id=r.file_id, row=r.row_number, file_idx=fi)
        else:
            if (cur.head.get("ordered_on"), cur.head.get("status")) != (r.vals.get("ordered_on"), r.vals.get("status")):
                self.canon.reject(
                    "purchase_order", r.file_id, r.row_number, R006, f"{po} repeats with a different header", r.raw
                )
                return
            if nested:
                self.canon.stats["duplicates_collapsed"] += 1
                return
        for ln in lines:
            cur.lines.append({**ln, "_row": r.row_number, "_file_id": r.file_id})

    def _assemble_invoices(self) -> None:
        if self.m.entity("invoice"):
            for r in dedupe(self.canon, self.recs["invoice"], "invoice_number"):
                self.invoices[r.vals["invoice_number"]] = r

    def _assemble_payments(self) -> None:
        if self.m.entity("payment"):
            for r in dedupe(self.canon, self.recs["payment"], "payment_id"):
                self.payments[r.vals["payment_id"]] = PaymentRec(
                    dict(r.vals), r.file_id, r.row_number, r.file_idx, False, r.raw
                )
            return
        for inv_no, r in self.invoices.items():  # no payment file: derive payments from the invoice's paid fields
            if r.vals.get("paid_on") and r.vals.get("paid_amount") is not None:
                pid = f"DER-{inv_no}"
                vals = {
                    "payment_id": pid,
                    "invoice_number": inv_no,
                    "paid_on": r.vals["paid_on"],
                    "paid_amount": r.vals["paid_amount"],
                    "method": None,
                }
                self.payments[pid] = PaymentRec(vals, r.file_id, r.row_number, r.file_idx, True, r.raw)

    # ------------------------------------------------------------------------------------------------- 5. writing
    def _clear_tables(self) -> None:
        for tbl in SILVER_TABLES:
            self.conn.execute(db.T("TRUNCATE {t} RESTART IDENTITY", t=(self.silver, tbl)))

    def _insert(self, table: str, columns: list[str], rows: list[list[Any]]) -> int:
        return db.insert_rows(self.conn, self.silver, table, columns, rows)

    def _write_items(self) -> None:
        for _po, v in sorted(self.pos.items(), key=lambda kv: (kv[1].file_idx, kv[0])):
            for ln in v.lines:
                it = self.items.setdefault(
                    ln["sku"],
                    {
                        "sku": ln["sku"],
                        "name": None,
                        "unit": ln["unit"],
                        "first": v.head["ordered_on"],
                        "file_id": ln["_file_id"],
                        "row": ln["_row"],
                    },
                )
                it["name"] = it["name"] or ln.get("description")
                it["first"] = min(it["first"], v.head["ordered_on"])
        # a stable key derived from the sku: it does not shift when other items appear
        self.item_key = {
            sku: int(hashlib.sha1(f"{self.t.code}|{sku}".encode(), usedforsecurity=False).hexdigest()[:15], 16)
            for sku in self.items
        }
        rows = [
            [
                self.item_key[k],
                k,
                v["name"] or k,
                None,
                v["unit"],
                v["first"],
                *self._lineage(v["file_id"], v["row"], self.canon.row_hash(k, v["name"], v["unit"])),
            ]
            for k, v in sorted(self.items.items())
        ]
        self._insert(
            "item", ["item_key", "sku", "name", "category", "canonical_unit", "first_seen_on", *LINEAGE_COLS], rows
        )

    def _po_lines(self, po: str, v: PoBundle) -> tuple[list[list[Any]], Decimal]:
        rows: list[list[Any]] = []
        total = Decimal(0)
        for n, ln in enumerate(v.lines, 1):
            amount = (
                q(ln["line_amount"], Q2)
                if ln.get("line_amount") is not None
                else q(ln["quantity"] * ln["unit_price"], Q2)
            )
            assert amount is not None
            total += amount
            rows.append(
                [
                    po,
                    n,
                    self.item_key[ln["sku"]],
                    q(ln["quantity"], Q3),
                    ln["unit"],
                    q(ln["unit_price"], Q4),
                    amount,
                    *self._lineage(
                        ln["_file_id"],
                        ln["_row"],
                        self.canon.row_hash(po, n, ln["sku"], ln["quantity"], ln["unit_price"], amount),
                    ),
                ]
            )
        return rows, total

    def _write_purchase_orders(self) -> None:
        po_rows: list[list[Any]] = []
        line_rows: list[list[Any]] = []
        for po, v in sorted(self.pos.items()):
            h = v.head
            sk = self._supplier_key(h)
            if sk is None:
                self.canon.reject(
                    "purchase_order", v.file_id, v.row, R005, "supplier could not be identified", {"po_number": po}
                )
                continue
            self.first_seen[sk] = min(self.first_seen.get(sk, h["ordered_on"]), h["ordered_on"])
            lines, total = self._po_lines(po, v)
            line_rows += lines
            requester = self.masker.fake_name(h.get("requested_by_name") or h.get("requested_by"))
            if requester is None and h.get("requested_by_email"):
                requester = self.masker.email_hash(h["requested_by_email"])
            po_rows.append(
                [
                    po,
                    sk,
                    h["ordered_on"],
                    h["status"],
                    requester,
                    self.masker.redact_text(h.get("notes")),
                    self.t.currency,
                    q(total, Q2),
                    *self._lineage(v.file_id, v.row, self.canon.row_hash(po, sk, h["ordered_on"], h["status"], total)),
                ]
            )
        self.counts["purchase_order"] = self._insert(
            "purchase_order",
            [
                "po_number",
                "supplier_key",
                "ordered_on",
                "status",
                "requested_by_masked",
                "notes_masked",
                "currency",
                "total_amount",
                *LINEAGE_COLS,
            ],
            po_rows,
        )
        self.counts["po_line"] = self._insert(
            "po_line",
            ["po_number", "line_no", "item_key", "quantity", "unit", "unit_price", "line_amount", *LINEAGE_COLS],
            line_rows,
        )

    def _write_invoices(self) -> None:
        pay_by_inv: dict[str, list[PaymentRec]] = defaultdict(list)
        for p in self.payments.values():
            pay_by_inv[p.vals["invoice_number"]].append(p)
        rows: list[list[Any]] = []
        for inv_no, r in sorted(self.invoices.items()):
            v = r.vals
            sk = self._supplier_key(v)
            if sk is None:
                self.canon.reject("invoice", r.file_id, r.row_number, R005, "supplier could not be identified", r.raw)
                continue
            self.first_seen[sk] = min(self.first_seen.get(sk, v["invoice_date"]), v["invoice_date"])
            net, gross = v["net_amount"], v["gross_amount"]
            tax = v["tax_amount"] if v.get("tax_amount") is not None else gross - net
            paid_on, paid_amt = v.get("paid_on"), v.get("paid_amount")
            if paid_on is None and pay_by_inv.get(
                inv_no
            ):  # the invoice carries no paid fields: take them from its payments
                paid_on = max(p.vals["paid_on"] for p in pay_by_inv[inv_no])
                paid_amt = sum((p.vals["paid_amount"] for p in pay_by_inv[inv_no]), Decimal(0))
            rows.append(
                [
                    inv_no,
                    v.get("po_number"),
                    sk,
                    v["invoice_date"],
                    v.get("due_date"),
                    q(net, Q2),
                    q(tax, Q2),
                    q(gross, Q2),
                    paid_on,
                    q(paid_amt, Q2),
                    *self._lineage(
                        r.file_id, r.row_number, self.canon.row_hash(inv_no, sk, v["invoice_date"], net, gross)
                    ),
                ]
            )
            self.good_invoices.add(inv_no)
        self.counts["invoice"] = self._insert(
            "invoice",
            [
                "invoice_number",
                "po_number",
                "supplier_key",
                "invoice_date",
                "due_date",
                "net_amount",
                "tax_amount",
                "gross_amount",
                "paid_on",
                "paid_amount",
                *LINEAGE_COLS,
            ],
            rows,
        )

    def _write_payments(self) -> None:
        """An unknown invoice is *held* while recent files could still bring it, then rejected (R005)."""
        rows: list[list[Any]] = []
        for pid, p in sorted(self.payments.items()):
            v = p.vals
            if v["invoice_number"] not in self.good_invoices:
                held = p.file_idx >= len(self.files) - self.s.grace_runs
                self.canon.reject(
                    "payment",
                    p.file_id,
                    p.row,
                    R005,
                    f"invoice {v['invoice_number']} not found",
                    p.raw,
                    "held" if held else "rejected",
                )
                continue
            rows.append(
                [
                    pid,
                    v["invoice_number"],
                    v["paid_on"],
                    q(v["paid_amount"], Q2),
                    v.get("method"),
                    p.derived,
                    *self._lineage(
                        p.file_id, p.row, self.canon.row_hash(pid, v["invoice_number"], v["paid_on"], v["paid_amount"])
                    ),
                ]
            )
        self.counts["payment"] = self._insert(
            "payment",
            ["payment_id", "invoice_number", "paid_on", "amount", "method", "is_derived", *LINEAGE_COLS],
            rows,
        )

    def _write_suppliers(self) -> None:
        masters: dict[int, Vals] = {}
        for r in self.recs.get("supplier", []):
            sk = self._supplier_key(r.vals)
            if sk:
                masters[sk] = r.vals | {"_file_id": r.file_id, "_row": r.row_number}
        fallback_day = min(self.first_seen.values(), default=date.today())
        m = self.masker
        sup_rows: list[list[Any]] = []
        for sup in self.resolver.suppliers:
            mv = masters.get(sup.key, {})
            sup_rows.append(
                [
                    sup.key,
                    sup.canonical(),
                    sup.tax_hash,
                    m.fake_name(mv.get("contact_name")),
                    m.email_hash(mv.get("contact_email")),
                    m.phone_masked(mv.get("contact_phone")),
                    None,
                    self.first_seen.get(sup.key, fallback_day),
                    *self._lineage(
                        mv.get("_file_id", sup.first_file_id),
                        mv.get("_row", 0),
                        self.canon.row_hash(sup.key, sup.canonical(), sup.tax_hash),
                    ),
                ]
            )
        self.counts["supplier"] = self._insert(
            "supplier",
            [
                "supplier_key",
                "canonical_name",
                "tax_id_hash",
                "contact_name_masked",
                "contact_email_hash",
                "contact_phone_masked",
                "payment_terms_days",
                "first_seen_on",
                *LINEAGE_COLS,
            ],
            sup_rows,
        )
        alias_rows: list[list[Any]] = []
        decision_rows: list[list[Any]] = []
        file_of = {name: obs["file_id"] for (name, _tax), obs in self.observations.items()}
        for alias, d in sorted(self.resolver.by_alias.items()):
            fid = file_of[alias]
            alias_rows.append(
                [
                    alias,
                    d.normalized,
                    d.supplier_key,
                    d.decision,
                    d.score,
                    fid,
                    *self._lineage(fid, 0, self.canon.row_hash(alias, d.supplier_key)),
                ]
            )
            decision_rows.append(
                [
                    self.t.code,
                    alias,
                    d.normalized,
                    d.candidate_key if d.decision == "review" else d.supplier_key,
                    d.score,
                    d.decision,
                    self.s.rule_version,
                    self.canon.now,
                ]
            )
        self.counts["alias"] = self._insert(
            "supplier_alias",
            [
                "alias",
                "normalized_alias",
                "supplier_key",
                "match_decision",
                "score",
                "first_seen_file_id",
                *LINEAGE_COLS,
            ],
            alias_rows,
        )
        self.conn.execute("DELETE FROM platform.match_decision WHERE tenant_code=%s", (self.t.code,))
        db.insert_rows(
            self.conn,
            "platform",
            "match_decision",
            [
                "tenant_code",
                "raw_name",
                "normalized_name",
                "candidate_supplier_key",
                "score",
                "decision",
                "rule_version",
                "decided_at",
            ],
            decision_rows,
        )

    def _write_reference_and_rejects(self) -> None:
        po_em = self.m.entity("purchase_order")
        known = po_em.unit_map if po_em else {}
        units = [[k, v, "mapping", "approved", self.m.approved_by] for k, v in sorted(known.items())]
        units += [
            [normalise_unit(u), "?", "review", "pending", None]
            for u in sorted(self.canon.pending_units)
            if normalise_unit(u) not in known
        ]
        self._insert("uom_map", ["raw_unit", "canonical_unit", "source", "status", "approved_by"], units)
        rejects = [
            [
                r["entity"],
                r["source_file_id"],
                r["source_row_number"],
                r["reason_code"],
                r["reason_detail"],
                json.dumps(r["payload"], default=str),
                r["status"],
            ]
            for r in self.canon.rejects
        ]
        self.counts["rejects"] = self._insert(
            "reject",
            ["entity", "source_file_id", "source_row_number", "reason_code", "reason_detail", "payload", "status"],
            rejects,
        )

    def _summary(self) -> dict[str, Any]:
        return {
            **{k: self.counts[k] for k in ("purchase_order", "po_line", "invoice", "payment", "alias", "rejects")},
            "supplier": len(self.resolver.suppliers),
            "item": len(self.items),
            "decisions": dict(Counter(d.decision for d in self.resolver.by_alias.values())),
            "files": len(self.files),
            "stats": dict(self.canon.stats),
        }


def build(
    conn: Conn, s: Settings, t: Tenant, mapping: Mapping, approvals: dict[str, list[Vals]], batch_id: str
) -> dict[str, Any]:
    """Rebuild one tenant's silver schema. Returns counts for the run ledger."""
    return SilverBuilder(conn, s, t, mapping, approvals, batch_id).run()
