"""Section 7.1: render truth into each customer's native export (section 7.5 defects applied via the plan)."""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import TYPE_CHECKING, Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from src.simulation.common import STATUS_SOURCE, period_index, period_start, timeline

if TYPE_CHECKING:
    import random

    import polars as pl
    from openpyxl.worksheet.worksheet import Worksheet

    from src.simulation.defects import DefectPlan

EXCEL_EPOCH = date(1899, 12, 30)
MANILA = timezone(timedelta(hours=8))
COST_CODES = ["03-300", "05-120", "09-910", "22-110", "26-050", "31-230", "32-110", "02-410"]
TRADES = ["Civil", "Structural", "Plumbing", "Electrical", "Finishing", "Mechanical"]
BRANCH_NAMES = ["Makati", "Cebu", "Davao", "Iloilo", "Cagayan de Oro", "Baguio", "Quezon City", "Pasig"]


@dataclass
class RenderedFile:
    name: str
    data: bytes
    period: int
    kind: str  # po | invoice | vendor | workbook | ndjson
    keys: dict[str, list[str]] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)


class Book:
    """Truth indexed for rendering."""

    def __init__(self, truth: dict[str, pl.DataFrame]):
        self.truth = truth
        self.suppliers = {r["supplier_id"]: r for r in truth["supplier"].iter_rows(named=True)}
        self.items = {r["item_id"]: r for r in truth["item"].iter_rows(named=True)}
        self.pos = sorted(truth["purchase_order"].iter_rows(named=True), key=lambda r: r["po_number"])
        self.lines: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in truth["po_line"].sort(["po_number", "line_no"]).iter_rows(named=True):
            self.lines[r["po_number"]].append(r)
        self.invoices = (
            sorted(truth["invoice"].iter_rows(named=True), key=lambda r: r["invoice_number"])
            if truth["invoice"].height
            else []
        )
        self.payments = (
            sorted(truth["payment"].iter_rows(named=True), key=lambda r: r["payment_id"])
            if truth["payment"].height
            else []
        )
        self.po_of = {p["po_number"]: p for p in self.pos}


# ---------------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------------
def _mdy(d: date) -> str:
    return d.strftime("%m/%d/%Y")


def _dmy(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def _eu(x: float, dec: int = 2) -> str:
    return f"{x:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _ts(d: date, hour: int, rng_: random.Random) -> datetime:
    return datetime.combine(d, time(hour, rng_.randrange(60), rng_.randrange(60)), tzinfo=MANILA)


def _iso_with_offset(dt: datetime, plan: DefectPlan, key: str) -> str:
    """C-D13: 85% +08:00, 10% Z, 5% -05:00. The instant never changes; only its spelling."""
    if not plan.enabled:
        return dt.isoformat()
    x = plan.pick(key, "tz").random()
    plan.tally("C-D13")
    if x < 0.85:
        return dt.isoformat()
    if x < 0.95:
        return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt.astimezone(timezone(timedelta(hours=-5))).isoformat()


def _count_hostile_free(plan: DefectPlan) -> None:  # pragma: no cover - placeholder for symmetry
    return None


# ---------------------------------------------------------------------------------------------------
# T1: BuildRight, monthly Excel workbooks
# ---------------------------------------------------------------------------------------------------
PO_GROUPS = [("Order", 1, 3), ("Supplier", 4, 5), ("Item", 6, 9), ("Amounts", 10, 11)]
PO_COLS = [
    "PO No.",
    "PO Date",
    "Status",
    "Supplier Name",
    "Supplier TIN",
    "Item Code",
    "Description",
    "Qty",
    "Unit",
    "Unit Price (PHP)",
    "Line Amount (PHP)",
    "Cost Code",
    "Trade",
    "Requested By",
    "Notes",
]


def _t1_date(d: date | None, key: str, plan: DefectPlan) -> Any:
    if d is None:
        return None
    if plan.enabled and plan.pick(key, "t1date").random() < 0.70:
        plan.tally("C-D04")
        return (d - EXCEL_EPOCH).days
    return _mdy(d)


def _t1_amount(x: float | None, key: str, plan: DefectPlan) -> Any:
    if x is None:
        return None
    if plan.enabled and plan.pick(key, "t1amt").random() < 0.25:
        plan.tally("C-D07")
        return f"{x:,.2f}"
    return x


def _put(ws: Worksheet, row: int, col: int, value: Any) -> None:
    c = ws.cell(row=row, column=col)
    c.value = value
    if isinstance(value, str) and value.startswith("="):
        c.data_type = "s"  # hostile strings must stay text, never become formulas


def render_xlsx(book: Book, plan: DefectPlan, n_files: int, start: date, seed: int) -> list[RenderedFile]:
    out: list[RenderedFile] = []
    rename_from, approver_from = int(n_files * 0.55), int(n_files * 0.75)
    for i in range(n_files):
        ps = period_start("buildright", i, start)
        name = f"BuildRight_Procurement_{ps:%Y-%m}.xlsx"
        plan.begin_file(name)
        rename = plan.enabled and i >= rename_from
        approver = plan.enabled and i >= approver_from
        cols = list(PO_COLS)
        if rename:
            cols[11] = "Cost Centre"
            cols.pop(12)  # Trade dropped
        if approver:
            cols.append("Approver")
        wb = Workbook()
        ws = wb.active
        assert ws is not None
        ws.title = "PO Register"
        titles = 3 + plan.pick(name, "title").randrange(3) if plan.enabled else 4
        plan.tally("C-D01")
        plan.tally("C-D02")
        plan.tally("C-D03")
        ws["A1"], ws["A2"], ws["A3"] = (
            "BuildRight Construction",
            "Procurement Report - PO Register",
            f"Period: {ps:%B %Y}",
        )
        for r in range(4, titles + 1):
            ws.cell(row=r, column=1, value="Generated by BuildRight ERP")
        g_row, h_row, d_row = titles + 1, titles + 2, titles + 3
        for g, a, b in PO_GROUPS:
            ws.cell(row=g_row, column=a, value=g)
            ws.merge_cells(start_row=g_row, start_column=a, end_row=g_row, end_column=b)
            ws.cell(row=g_row, column=a).alignment = Alignment(horizontal="center")
        for c, h in enumerate(cols, 1):
            ws.cell(row=h_row, column=c, value=h).font = Font(bold=True)
        pos = [p for p in book.pos if period_index("buildright", p["ordered_on"], start) == i]
        by_sup: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for p in pos:
            by_sup[p["supplier_id"]].append(p)
        r, total = d_row, 0.0
        for sid in sorted(by_sup):
            sub, label = 0.0, None
            for p in by_sup[sid]:
                sname = plan.supplier_name(sid, p["po_number"])
                label = label or sname
                note = plan.po_note(p["po_number"], p["notes"], p["requested_by_name"], sid)
                cc = COST_CODES[plan.pick(p["po_number"], "cc").randrange(len(COST_CODES))]
                tr = TRADES[plan.pick(p["po_number"], "tr").randrange(len(TRADES))]
                for ln in book.lines[p["po_number"]]:
                    it = book.items[ln["item_id"]]
                    key = f"{p['po_number']}:{ln['line_no']}"
                    row = [
                        p["po_number"],
                        _t1_date(p["ordered_on"], key, plan),
                        STATUS_SOURCE["buildright"][p["status"]],
                        sname,
                        book.suppliers[sid]["tax_id"],
                        it["sku"],
                        it["name"],
                        ln["quantity"],
                        plan.unit(ln["unit"], key),
                        _t1_amount(ln["unit_price"], key + "u", plan),
                        _t1_amount(ln["line_amount"], key + "a", plan),
                        cc,
                    ]
                    if not rename:
                        row.append(tr)
                    row += [p["requested_by_name"], note]
                    if approver:
                        row.append(book.suppliers[sid]["contact_name"])
                    for c, v in enumerate(row, 1):
                        _put(ws, r, c, v)
                    sub += ln["line_amount"]
                    r += 1
            ws.cell(row=r, column=1, value=f"Subtotal - {label}")
            ws.cell(row=r, column=11, value=round(sub, 2))
            total += sub
            r += 1
        ws.cell(row=r, column=1, value="TOTAL")
        ws.cell(row=r, column=11, value=round(total, 2))

        wi = wb.create_sheet("Invoices")
        for k, t in enumerate(["BuildRight Construction", "Procurement Report - Invoices", f"Period: {ps:%B %Y}"], 1):
            wi.cell(row=k, column=1, value=t)
        for c, h in enumerate(
            [
                "Invoice No.",
                "Invoice Date",
                "PO No.",
                "Supplier Name",
                "Gross Amount",
                "VAT",
                "Net Amount",
                "Due Date",
                "Payment Status",
            ],
            1,
        ):
            wi.cell(row=4, column=c, value=h).font = Font(bold=True)
        invs = [v for v in book.invoices if period_index("buildright", v["invoice_date"], start) == i]
        for rr, v in enumerate(invs, 5):
            key = v["invoice_number"]
            vals = [
                key,
                _t1_date(v["invoice_date"], key, plan),
                v["po_number"],
                plan.supplier_name(v["supplier_id"], key),
                _t1_amount(v["gross_amount"], key + "g", plan),
                _t1_amount(v["tax_amount"], key + "t", plan),
                _t1_amount(v["net_amount"], key + "n", plan),
                _t1_date(v["due_date"], key + "d", plan),
                "Paid" if v["paid_on"] else "Open",
            ]
            for c, x in enumerate(vals, 1):
                _put(wi, rr, c, x)
        wp = wb.create_sheet("Payments")
        for k, t in enumerate(["BuildRight Construction", "Procurement Report - Payments", f"Period: {ps:%B %Y}"], 1):
            wp.cell(row=k, column=1, value=t)
        for c, h in enumerate(["Payment Ref", "Payment Date", "Invoice No.", "Amount Paid", "Method"], 1):
            wp.cell(row=4, column=c, value=h).font = Font(bold=True)
        pays = [v for v in book.payments if period_index("buildright", v["paid_on"], start) == i]
        for rr, v in enumerate(pays, 5):
            key = v["payment_id"]
            for c, x in enumerate(
                [
                    key,
                    _t1_date(v["paid_on"], key, plan),
                    v["invoice_number"],
                    _t1_amount(v["amount"], key, plan),
                    v["method"],
                ],
                1,
            ):
                _put(wp, rr, c, x)
        wl = wb.create_sheet("Lookups")
        for k, cc in enumerate(COST_CODES, 1):
            wl.cell(row=k, column=1, value=cc)
        wl.sheet_state = "hidden"

        if rename:
            plan.log(
                "C-D05",
                name,
                "header",
                "recoverable",
                {"column": "cost_code"},
                "drift:rename_candidate:cost_code->cost_centre",
            )
            plan.log("C-D05", name, "header", "recoverable", {"column": "trade"}, "drift:removed_optional:trade")
        if approver:
            plan.log("C-D05", name, "header", "recoverable", {"column": "approver"}, "drift:additive:approver")
        bio = io.BytesIO()
        wb.save(bio)
        out.append(
            RenderedFile(
                name,
                bio.getvalue(),
                i,
                "workbook",
                {
                    "po_numbers": [p["po_number"] for p in pos],
                    "invoice_numbers": [v["invoice_number"] for v in invs],
                    "payment_ids": [v["payment_id"] for v in pays],
                },
                {"title_rows": titles},
            )
        )
        plan.end_file()
    return out


# ---------------------------------------------------------------------------------------------------
# T2: Fiesta Foods, weekly legacy CSV
# ---------------------------------------------------------------------------------------------------
def _encode_csv(text: str, enc: str) -> bytes:
    if enc == "cp1252":
        return text.encode("cp1252", errors="replace")
    if enc == "utf-8-sig":
        return text.encode("utf-8-sig")
    return text.encode("utf-8")


def _pick_encoding(name: str, plan: DefectPlan) -> str:
    if not plan.enabled:
        return "utf-8"
    x = plan.pick(name, "enc").random()
    plan.tally("C-D06")
    return "cp1252" if x < 0.60 else ("utf-8-sig" if x < 0.90 else "utf-8")


def render_csv(book: Book, plan: DefectPlan, n_files: int, start: date, seed: int) -> list[RenderedFile]:
    out: list[RenderedFile] = []
    t2_rename_from, t2_add_from = max(1, int(n_files * 0.25)), int(n_files * 0.40)
    # C-D08: pick one PO file with date evidence (a day above 12) to be written by the "operator" in MM/DD/YYYY
    cands = [
        i
        for i in range(n_files)
        if any(period_index("fiestafoods", p["ordered_on"], start) == i and p["ordered_on"].day > 12 for p in book.pos)
    ]
    forced = plan.pick("swap", "forced").choice(cands) if (plan.enabled and cands) else -1

    def amount(x: float, key: str, enc: str) -> str:
        s = _eu(x, 2)
        if plan.enabled and plan.pick(key, "cur").random() < 0.20:
            plan.tally("C-D07")
            prefix = "PHP " if enc == "cp1252" else plan.pick(key, "curp").choice(["₱ ", "PHP "])
            return prefix + s
        return s

    def write(rows: list[list[str]], header: list[str]) -> str:
        sio = io.StringIO()
        w = csv.writer(sio, delimiter=";", lineterminator="\r\n")
        w.writerow(header)
        w.writerows(rows)
        return sio.getvalue()

    months_done: set[str] = set()
    for i in range(n_files):
        ps = period_start("fiestafoods", i, start)
        yw = f"{ps.isocalendar()[0]}{ps.isocalendar()[1]:02d}"
        # ---- PO file ----
        name = f"FF_PO_{yw}.csv"
        plan.begin_file(name)
        enc = _pick_encoding(name, plan)
        swap = plan.enabled and (i == forced)
        fmt = _mdy if swap else _dmy
        if swap:
            plan.log(
                "C-D08",
                name,
                "file",
                "recoverable",
                {"convention": "MM/DD/YYYY"},
                "date_convention_swapped; recovered from file evidence",
            )
        header = [
            "PO_NUM",
            "PO_DATE",
            "VENDOR_CD",
            "VENDOR_NM",
            "ITEM_SKU",
            "ITEM_DESC",
            "QTY",
            "UOM",
            "UNIT_COST",
            "LINE_TOTAL",
            "BRANCH",
            "STATUS",
            "BUYER",
        ]
        rename = plan.enabled and i >= t2_rename_from
        add = plan.enabled and i >= t2_add_from
        if rename:
            header[12] = "BUYER_ID"
            header.pop(10)  # BRANCH dropped
        if add:
            header.append("DELIVERY_DT")
        pos = [p for p in book.pos if period_index("fiestafoods", p["ordered_on"], start) == i]
        rows: list[list[str]] = []
        for p in pos:
            sname = plan.supplier_name(p["supplier_id"], p["po_number"])
            branch = BRANCH_NAMES[plan.pick(p["po_number"], "branch").randrange(len(BRANCH_NAMES))]
            for ln in book.lines[p["po_number"]]:
                key = f"{p['po_number']}:{ln['line_no']}"
                it = book.items[ln["item_id"]]
                q = ln["quantity"]
                row = [
                    p["po_number"],
                    fmt(p["ordered_on"]),
                    p["supplier_id"],
                    plan.mojibake(sname, key),
                    it["sku"],
                    plan.null_token(it["name"], key, "desc"),
                    _eu(q, 1) if q != int(q) else str(int(q)),
                    plan.unit(ln["unit"], key),
                    amount(ln["unit_price"], key + "u", enc),
                    amount(ln["line_amount"], key + "a", enc),
                    plan.null_token(branch, key, "branch"),
                    STATUS_SOURCE["fiestafoods"][p["status"]],
                    plan.null_token(p["requested_by_name"], key, "buyer"),
                ]
                if rename:
                    row.pop(10)
                if add:
                    row.append(fmt(p["ordered_on"] + timedelta(days=5)))
                rows.append(row)
        if rename:
            plan.log(
                "C-D05", name, "header", "recoverable", {"column": "buyer"}, "drift:rename_candidate:buyer->buyer_id"
            )
            plan.log("C-D05", name, "header", "recoverable", {"column": "branch"}, "drift:removed_optional:branch")
        if add:
            plan.log("C-D05", name, "header", "recoverable", {"column": "delivery_dt"}, "drift:additive:delivery_dt")
        if rows:
            out.append(
                RenderedFile(
                    name,
                    _encode_csv(write(rows, header), enc),
                    i,
                    "po",
                    {"po_numbers": [p["po_number"] for p in pos]},
                    {"encoding": enc, "swap": swap},
                )
            )
        plan.end_file()

        # ---- invoice file: an invoice appears in the week of its latest event (issue or payment) ----
        name = f"FF_INV_{yw}.csv"
        plan.begin_file(name)
        enc = _pick_encoding(name, plan)
        invs = [
            v
            for v in book.invoices
            if period_index("fiestafoods", max(v["invoice_date"], v["paid_on"] or v["invoice_date"]), start) == i
        ]
        rows = []
        for v in invs:
            key = v["invoice_number"]
            rows.append(
                [
                    key,
                    _dmy(v["invoice_date"]),
                    v["po_number"],
                    plan.mojibake(plan.supplier_name(v["supplier_id"], key), key),
                    amount(v["gross_amount"], key + "g", enc),
                    amount(v["tax_amount"], key + "t", enc),
                    amount(v["net_amount"], key + "n", enc),
                    _dmy(v["due_date"]),
                    _dmy(v["paid_on"]) if v["paid_on"] else "",
                    amount(v["paid_amount"], key + "p", enc) if v["paid_amount"] else "",
                ]
            )
        if rows:
            hdr = ["INV_NUM", "INV_DATE", "PO_NUM", "VENDOR_NM", "GROSS", "TAX", "NET", "DUE_DT", "PAID_DT", "PAID_AMT"]
            pay_ids = [
                p["payment_id"] for p in book.payments if p["invoice_number"] in {v["invoice_number"] for v in invs}
            ]
            out.append(
                RenderedFile(
                    name,
                    _encode_csv(write(rows, hdr), enc),
                    i,
                    "invoice",
                    {"invoice_numbers": [v["invoice_number"] for v in invs], "payment_ids": pay_ids},
                    {"encoding": enc},
                )
            )
        plan.end_file()

        # ---- vendor master, once per calendar month (first week that starts in it) ----
        mkey = f"{ps:%Y%m}"
        if mkey not in months_done:
            months_done.add(mkey)
            name = f"FF_VENDORS_{mkey}.csv"
            plan.begin_file(name)
            enc = _pick_encoding(name, plan)
            rows = []
            for sid, s in sorted(book.suppliers.items()):
                rows.append(
                    [
                        sid,
                        plan.mojibake(plan.supplier_name(sid, f"{sid}:{mkey}"), f"{sid}:{mkey}"),
                        s["tax_id"],
                        s["contact_name"],
                        s["email"],
                        s["phone"],
                    ]
                )
            out.append(
                RenderedFile(
                    name,
                    _encode_csv(write(rows, ["VENDOR_CD", "VENDOR_NM", "TIN", "CONTACT", "EMAIL", "PHONE"]), enc),
                    i,
                    "vendor",
                    {},
                    {"encoding": enc},
                )
            )
            plan.end_file()
    return out


# ---------------------------------------------------------------------------------------------------
# T3: Northfield, daily NDJSON from a SaaS API
# ---------------------------------------------------------------------------------------------------
def render_ndjson(book: Book, plan: DefectPlan, n_files: int, start: date, seed: int) -> list[RenderedFile]:
    out: list[RenderedFile] = []
    requester_from = max(1, round(n_files * 40 / 180))
    pending_dups: dict[int, list[str]] = defaultdict(list)
    for i in range(n_files):
        d = period_start("northfield", i, start)
        name = f"northfield_{d:%Y%m%d}.ndjson"
        plan.begin_file(name)
        renamed = plan.enabled and i >= requester_from
        lines: list[str] = []
        keys: dict[str, list[str]] = {"po_numbers": [], "invoice_numbers": [], "payment_ids": []}

        def emit(
            doc: dict[str, Any], key: str, kind: str, lines: list[str] = lines, i: int = i, name: str = name
        ) -> None:
            text = json.dumps(doc, ensure_ascii=False)
            lines.append(text)
            if plan.enabled and kind != "vendor" and plan.pick(key, "dup").random() < 0.02 and i + 1 < n_files:
                later = min(n_files - 1, i + 1 + plan.pick(key, "dupday").randrange(3))
                pending_dups[later].append(text)
                plan.log(
                    "C-D09", name, key, "removable", {"key": key, "repeated_in_day": later}, "collapsed by business key"
                )

        if i == 0:
            for sid, s in sorted(book.suppliers.items()):
                emit(
                    {
                        "type": "vendor",
                        "id": sid,
                        "name": plan.supplier_name(sid, f"{sid}:v"),
                        "taxId": s["tax_id"],
                        "contact": {"name": s["contact_name"], "email": s["email"], "phone": s["phone"]},
                    },
                    sid,
                    "vendor",
                )
        for p in [p for p in book.pos if period_index("northfield", p["ordered_on"], start) == i]:
            sid = p["supplier_id"]
            r = plan.pick(p["po_number"], "ts")
            items = []
            for ln in book.lines[p["po_number"]]:
                it = book.items[ln["item_id"]]
                items.append(
                    {
                        "sku": it["sku"],
                        "name": it["name"],
                        "quantity": ln["quantity"],
                        "unit": plan.unit(ln["unit"], f"{p['po_number']}:{ln['line_no']}"),
                        "unitPrice": ln["unit_price"],
                    }
                )
            empty = plan.enabled and plan.pick(p["po_number"], "empty").random() < 0.02
            if empty:
                plan.log(
                    "C-D12",
                    name,
                    p["po_number"],
                    "irrecoverable",
                    {"po_numbers": [p["po_number"]], "lines": len(items)},
                    "reject:R001_NULL_REQUIRED",
                )
                items = []
            note = plan.po_note(p["po_number"], p["notes"], p["requested_by_name"], sid)
            doc: dict[str, Any] = {
                "type": "purchaseOrder",
                "poId": p["po_number"],
                "orderedAt": _iso_with_offset(_ts(p["ordered_on"], 8 + r.randrange(10), r), plan, p["po_number"]),
                "vendor": {
                    "id": sid,
                    "name": plan.supplier_name(sid, p["po_number"]),
                    "taxId": book.suppliers[sid]["tax_id"],
                },
                "items": items,
                "status": STATUS_SOURCE["northfield"][p["status"]],
            }
            req = {
                "name": p["requested_by_name"],
                "email": f"{p['requested_by_name'].lower().replace(' ', '.')}@northfield.example.edu",
            }
            doc["requester" if renamed else "requestedBy"] = req
            nr = plan.pick(p["po_number"], "nkey").random() if plan.enabled else 1.0
            if nr < 0.15:
                plan.tally("C-D11")
            elif nr < 0.25:
                plan.tally("C-D11")
                doc["notes"] = None
            else:
                doc["notes"] = note
            if plan.enabled and plan.pick(p["po_number"], "extra").random() < 0.10:
                doc["campus"] = plan.pick(p["po_number"], "campus").choice(["Main", "North", "South"])
                plan.tally("C-D12")
            emit(doc, p["po_number"], "po")
            keys["po_numbers"].append(p["po_number"])
        for v in [
            v
            for v in book.invoices
            if period_index("northfield", max(v["invoice_date"], v["paid_on"] or v["invoice_date"]), start) == i
        ]:
            r = plan.pick(v["invoice_number"], "ts")
            doc = {
                "type": "invoice",
                "invoiceId": v["invoice_number"],
                "poId": v["po_number"],
                "issuedAt": _iso_with_offset(_ts(v["invoice_date"], 9, r), plan, v["invoice_number"] + "i"),
                "dueAt": _iso_with_offset(
                    datetime.combine(v["due_date"], time(0, 0), tzinfo=MANILA), plan, v["invoice_number"] + "d"
                ),
                "vendorId": v["supplier_id"],
                "gross": v["gross_amount"],
                "tax": v["tax_amount"],
                "net": v["net_amount"],
                "paidAt": _iso_with_offset(_ts(v["paid_on"], 12, r), plan, v["invoice_number"] + "p")
                if v["paid_on"]
                else None,
                "paidAmount": v["paid_amount"] if v["paid_on"] else None,
            }
            emit(doc, v["invoice_number"], "invoice")
            keys["invoice_numbers"].append(v["invoice_number"])
            keys["payment_ids"] += [
                p["payment_id"] for p in book.payments if p["invoice_number"] == v["invoice_number"]
            ]
        had_dups = bool(pending_dups.get(i))
        lines += pending_dups.pop(i, [])
        if renamed and keys["po_numbers"]:
            # re-sent older documents keep the old key names, so a day that contains one has BOTH spellings and nothing is missing
            kind = "mixed_header" if had_dups and any('"requestedBy"' in x for x in lines) else "rename_candidate"
            plan.log(
                "C-D05",
                name,
                "header",
                "recoverable",
                {"column": "requested_by"},
                f"drift:{kind}:requested_by_name->requester_name",
            )
        if lines:
            out.append(RenderedFile(name, ("\n".join(lines) + "\n").encode("utf-8"), i, "ndjson", keys, {}))
        plan.end_file()
    return out


def render_all(
    tenant: str, truth: dict[str, pl.DataFrame], plan: DefectPlan, scale: dict[str, int], seed: int
) -> list[RenderedFile]:
    book = Book(truth)
    start, _end, n = timeline(tenant, scale)
    fn = {"buildright": render_xlsx, "fiestafoods": render_csv, "northfield": render_ndjson}[tenant]
    return fn(book, plan, n, start, seed)
