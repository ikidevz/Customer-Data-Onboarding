"""Section 9.3.8: gold marts, G-01..G-05 and the scorecard."""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from src import db
from src.quality.checks import CheckResult, expected_vs_received
from src.standard import registry

if TYPE_CHECKING:
    from src.db import Conn
    from src.settings import Settings, Tenant

FAMILIES = ["Completeness", "Structure", "Parsing", "Quality", "Matching", "Reconciliation", "Privacy"]


def build_marts(conn: Conn, s: Settings, t: Tenant) -> dict[str, int]:
    sv, g = s.schema_name("silver", t.code), s.schema_name("gold", t.code)
    tol = s.po_match_tolerance_pct
    for tbl in (
        "dim_date",
        "dim_supplier",
        "dim_item",
        "fct_po_line",
        "fct_invoice",
        "agg_spend_supplier_month",
        "agg_po_invoice_variance",
        "agg_price_variance_item",
        "agg_payment_aging",
    ):
        conn.execute(db.T("TRUNCATE {g}.{tbl}", g=g, tbl=tbl))
    conn.execute(
        db.T(
            """
        INSERT INTO {g}.dim_date
        SELECT to_char(d,'YYYYMMDD')::int, d::date, extract(year from d)::int, extract(quarter from d)::int, extract(month from d)::int,
               trim(to_char(d,'Month')), trim(to_char(d,'Day')), extract(isodow from d) IN (6,7), date_trunc('week', d)::date
        FROM generate_series(
            (SELECT least(min(ordered_on), (SELECT min(invoice_date) FROM {sv}.invoice)) FROM {sv}.purchase_order) - 0,
            (SELECT greatest(max(ordered_on), (SELECT max(invoice_date) FROM {sv}.invoice), (SELECT max(due_date) FROM {sv}.invoice),
                             (SELECT max(paid_on) FROM {sv}.invoice)) FROM {sv}.purchase_order), interval '1 day') d""",
            g=g,
            sv=sv,
        )
    )
    conn.execute(
        db.T(
            "INSERT INTO {g}.dim_supplier SELECT s.supplier_key, s.canonical_name, s.first_seen_on, (SELECT count(*) FROM {sv}.supplier_alias a WHERE a.supplier_key=s.supplier_key) FROM {sv}.supplier s",
            g=g,
            sv=sv,
        )
    )
    conn.execute(
        db.T("INSERT INTO {g}.dim_item SELECT item_key, sku, name, category, canonical_unit FROM {sv}.item", g=g, sv=sv)
    )
    conn.execute(
        db.T(
            """INSERT INTO {g}.fct_po_line
        SELECT l.po_number, l.line_no, p.supplier_key, l.item_key, to_char(p.ordered_on,'YYYYMMDD')::int, l.quantity, l.unit, l.unit_price, l.line_amount, p.status
        FROM {sv}.po_line l JOIN {sv}.purchase_order p USING (po_number)""",
            g=g,
            sv=sv,
        )
    )
    conn.execute(
        db.T(
            """INSERT INTO {g}.fct_invoice
        SELECT i.invoice_number, i.po_number, i.supplier_key, to_char(i.invoice_date,'YYYYMMDD')::int, to_char(i.due_date,'YYYYMMDD')::int,
               i.net_amount, i.tax_amount, i.gross_amount, i.paid_on IS NOT NULL, i.paid_on, (i.paid_on - i.invoice_date),
               i.net_amount - p.total_amount
        FROM {sv}.invoice i LEFT JOIN {sv}.purchase_order p ON p.po_number = i.po_number""",
            g=g,
            sv=sv,
        )
    )
    conn.execute(
        db.T(
            """INSERT INTO {g}.agg_spend_supplier_month
        WITH po AS (SELECT date_trunc('month', p.ordered_on)::date m, p.supplier_key, sum(l.line_amount) amt FROM {sv}.purchase_order p JOIN {sv}.po_line l USING (po_number) GROUP BY 1,2),
             inv AS (SELECT date_trunc('month', invoice_date)::date m, supplier_key, sum(net_amount) amt FROM {sv}.invoice GROUP BY 1,2),
             j AS (SELECT coalesce(po.m, inv.m) m, coalesce(po.supplier_key, inv.supplier_key) supplier_key, coalesce(po.amt,0) po_amount, coalesce(inv.amt,0) inv_amount
                   FROM po FULL OUTER JOIN inv ON po.m=inv.m AND po.supplier_key=inv.supplier_key)
        SELECT m, supplier_key, po_amount, inv_amount, CASE WHEN sum(po_amount) OVER (PARTITION BY m) = 0 THEN 0 ELSE round(po_amount / sum(po_amount) OVER (PARTITION BY m), 4) END FROM j""",
            g=g,
            sv=sv,
        )
    )
    conn.execute(
        db.T(
            """INSERT INTO {g}.agg_po_invoice_variance
        SELECT p.po_number, p.total_amount, coalesce(i.s, 0), coalesce(i.s,0) - p.total_amount,
               CASE WHEN i.s IS NULL OR p.total_amount = 0 THEN NULL ELSE round((i.s - p.total_amount) / p.total_amount * 100, 4) END,
               CASE WHEN i.s IS NULL THEN 'uninvoiced' WHEN abs((i.s - p.total_amount) / nullif(p.total_amount,0) * 100) <= {tol} THEN 'matched'
                    WHEN i.s > p.total_amount THEN 'over' ELSE 'under' END
        FROM {sv}.purchase_order p LEFT JOIN (SELECT po_number, sum(net_amount) s FROM {sv}.invoice WHERE po_number IS NOT NULL GROUP BY 1) i USING (po_number)""",
            g=g,
            tol=tol,
            sv=sv,
        )
    )
    conn.execute(
        db.T(
            """INSERT INTO {g}.agg_price_variance_item
        WITH m AS (SELECT date_trunc('month', p.ordered_on)::date mon, l.item_key, sum(l.quantity*l.unit_price)/nullif(sum(l.quantity),0) avgp
                   FROM {sv}.po_line l JOIN {sv}.purchase_order p USING (po_number) GROUP BY 1,2)
        SELECT m.mon, m.item_key, round(m.avgp, 4),
               med.v, CASE WHEN med.v IS NULL OR med.v = 0 THEN NULL ELSE round((m.avgp - med.v) / med.v * 100, 4) END
        FROM m LEFT JOIN LATERAL (
            SELECT round(percentile_cont(0.5) WITHIN GROUP (ORDER BY l2.unit_price)::numeric, 4) v
            FROM {sv}.po_line l2 JOIN {sv}.purchase_order p2 USING (po_number)
            WHERE l2.item_key = m.item_key AND p2.ordered_on >= (m.mon - interval '3 month') AND p2.ordered_on < m.mon) med ON true""",
            g=g,
            sv=sv,
        )
    )
    conn.execute(
        db.T(
            """INSERT INTO {g}.agg_payment_aging
        WITH asof AS (SELECT greatest((SELECT max(ordered_on) FROM {sv}.purchase_order), (SELECT max(invoice_date) FROM {sv}.invoice), coalesce((SELECT max(paid_on) FROM {sv}.invoice), date '1900-01-01')) d),
             open AS (SELECT i.*, (SELECT d FROM asof) - i.due_date AS days_over, i.gross_amount - coalesce(i.paid_amount,0) AS open_amt FROM {sv}.invoice i
                      WHERE i.gross_amount - coalesce(i.paid_amount,0) > 0),
             b AS (SELECT CASE WHEN days_over IS NULL OR days_over <= 0 THEN 'current' WHEN days_over <= 30 THEN '1-30' WHEN days_over <= 60 THEN '31-60'
                               WHEN days_over <= 90 THEN '61-90' ELSE 'over_90' END bucket, open_amt FROM open)
        SELECT (SELECT d FROM asof), k.bucket, count(b.bucket), coalesce(sum(b.open_amt),0)
        FROM (VALUES ('current'),('1-30'),('31-60'),('61-90'),('over_90')) k(bucket) LEFT JOIN b ON b.bucket = k.bucket GROUP BY k.bucket""",
            g=g,
            sv=sv,
        )
    )
    return {
        tbl: db.scalar(conn, db.T("SELECT count(*) FROM {g}.{tbl}", g=g, tbl=tbl))
        for tbl in (
            "dim_date",
            "dim_supplier",
            "dim_item",
            "fct_po_line",
            "fct_invoice",
            "agg_spend_supplier_month",
            "agg_po_invoice_variance",
            "agg_price_variance_item",
            "agg_payment_aging",
        )
    }


def build_scorecard(
    conn: Conn, s: Settings, t: Tenant, batch: str
) -> list[tuple[str, str, float, float | None, str, str]]:
    g, sv = s.schema_name("gold", t.code), s.schema_name("silver", t.code)
    rows: list[tuple[str, str, float, float | None, str, str]] = []

    def add(fam: str, metric: str, value: Any, target: float | None, status: str, detail: str) -> None:
        rows.append((fam, metric, float(value), target, status, detail))

    files = db.fetch_all(
        conn,
        "SELECT file_name, status, row_count, parse_stats FROM platform.file_manifest WHERE tenant_code=%s",
        (t.code,),
    )
    exp, rec = expected_vs_received(files, t.cadence)
    quar = sum(f["status"] == "quarantined" for f in files)
    add(
        "Completeness",
        "files_received",
        rec,
        None,
        "ok",
        f"{rec} periods received ({len(files)} files landed, including master data and re-sends)",
    )
    add(
        "Completeness",
        "files_expected",
        exp,
        None,
        "ok" if exp <= rec else "warn",
        f"{max(0, exp - rec)} expected files not received",
    )
    add(
        "Completeness",
        "files_quarantined",
        quar,
        0,
        "ok" if not quar else "warn",
        ", ".join(f["file_name"] for f in files if f["status"] == "quarantined") or "none",
    )
    drift: Counter[tuple[str, str]] = Counter()
    for r in db.fetch_all(
        conn, "SELECT kind, policy_decision FROM platform.drift_events WHERE tenant_code=%s", (t.code,)
    ):
        drift[(r["kind"], r["policy_decision"])] += 1

    def k(*kinds: str) -> int:
        return sum(v for (kk, _), v in drift.items() if kk in kinds)

    add("Structure", "drift_additive", k("additive"), None, "ok", "new columns accepted with a note")
    add(
        "Structure",
        "drift_removed",
        k("removed_optional", "removed_required"),
        None,
        "ok",
        "columns that stopped arriving",
    )
    pend = sum(v for (kk, d), v in drift.items() if d == "needs_approval")
    add(
        "Structure",
        "drift_rename_pending",
        pend,
        0,
        "ok" if not pend else "warn",
        "renamed columns waiting for an approval entry",
    )
    blk = sum(v for (kk, d), v in drift.items() if d == "blocked")
    add("Structure", "drift_blocking", blk, 0, "ok" if not blk else "fail", "breaking changes that stop processing")
    tot_ex = rep_ex = hidden = 0
    for f in files:
        for st in (f["parse_stats"] or {}).get("tables", {}).values():
            tot_ex += st["excluded"].get("total_row", 0)
            rep_ex += st["excluded"].get("repeat_header", 0)
        hidden += len((f["parse_stats"] or {}).get("hidden_sheets", []))
    add("Parsing", "rows_parsed", sum(f["row_count"] or 0 for f in files), None, "ok", "rows read into bronze")
    add("Parsing", "rows_excluded_totals", tot_ex, None, "ok", "subtotal/total rows left out on purpose")
    add("Parsing", "rows_excluded_repeat_headers", rep_ex, None, "ok", "repeated header rows left out on purpose")
    add("Parsing", "hidden_sheets", hidden, None, "ok", "hidden sheets skipped")
    rej = Counter(
        {
            r["reason_code"]: r["n"]
            for r in db.fetch_all(conn, db.T("SELECT reason_code, count(*) n FROM {sv}.reject GROUP BY 1", sv=sv))
        }
    )
    add("Quality", "rows_rejected", sum(rej.values()), 0, "ok" if not rej else "warn", "rows set aside with a reason")
    for code, n in sorted(rej.items()):
        add("Quality", f"rows_rejected:{code}", n, None, "warn", "see silver reject table (engineer only)")
    amb = (
        db.scalar(
            conn,
            "SELECT coalesce(sum(value::numeric),0) FROM platform.run_ledger l, jsonb_each_text(l.counts) WHERE l.script='07_conform_to_silver' AND l.tenant_code=%s AND key LIKE 'ambiguous_dates:%%' AND l.run_id=(SELECT max(run_id) FROM platform.run_ledger WHERE script='07_conform_to_silver' AND tenant_code=%s AND status='succeeded')",
            (t.code, t.code),
        )
        or 0
    )
    add(
        "Quality",
        "ambiguous_dates",
        amb,
        0,
        "ok" if not amb else "warn",
        "dates where day and month could not be told apart (tenant convention applied)",
    )
    lm = db.scalar(
        conn,
        db.T("SELECT count(*) FROM {sv}.po_line WHERE abs(line_amount - round(quantity*unit_price, 2)) > %s", sv=sv),
        (s.tolerance_amount,),
    )
    add(
        "Quality",
        "line_math_mismatches",
        lm,
        0,
        "ok" if not lm else "warn",
        "line amount differs from quantity x price",
    )
    dec = Counter(
        {
            r["decision"]: r["n"]
            for r in db.fetch_all(
                conn,
                "SELECT decision, count(*) n FROM platform.match_decision WHERE tenant_code=%s GROUP BY 1",
                (t.code,),
            )
        }
    )
    add(
        "Matching",
        "suppliers_auto_matched",
        dec["tax_id_match"] + dec["auto_match"] + dec["approved_merge"],
        None,
        "ok",
        "names matched to an existing supplier",
    )
    add(
        "Matching",
        "suppliers_for_review",
        dec["review"],
        0,
        "ok" if not dec["review"] else "warn",
        "names a person should confirm",
    )
    add("Matching", "suppliers_new", dec["new"], None, "ok", "names that created a supplier")
    var = Counter(
        {
            r["match_status"]: r["n"]
            for r in db.fetch_all(
                conn, db.T("SELECT match_status, count(*) n FROM {g}.agg_po_invoice_variance GROUP BY 1", g=g)
            )
        }
    )
    for st in ("matched", "over", "under", "uninvoiced"):
        add(
            "Reconciliation",
            f"pos_{st}",
            var[st],
            None,
            "ok" if st in ("matched", "uninvoiced") or not var[st] else "warn",
            f"purchase orders {st}",
        )
    masked = db.scalar(
        conn,
        db.T(
            "SELECT (SELECT count(requested_by_masked) FROM {sv}.purchase_order) + (SELECT count(notes_masked) FROM {sv}.purchase_order) + (SELECT count(contact_email_hash) FROM {sv}.supplier) + (SELECT count(contact_phone_masked) FROM {sv}.supplier)",
            sv=sv,
        ),
    )
    add("Privacy", "pii_values_masked", masked, None, "ok", "personal values masked before silver")
    find = db.scalar(
        conn,
        "SELECT coalesce(max(observed),0) FROM platform.dq_results WHERE tenant_code=%s AND check_id='S-05'",
        (t.code,),
    )
    add(
        "Privacy",
        "pii_findings_after_masking",
        find,
        0,
        "ok" if not find else "fail",
        "personal values found after masking",
    )
    conn.execute(db.T("TRUNCATE {g}.data_quality_scorecard", g=g))
    db.insert_rows(
        conn,
        g,
        "data_quality_scorecard",
        ["tenant_code", "batch_id", "check_family", "metric", "value", "target", "status", "detail"],
        [[t.code, batch, fam, m, v, tg, st, d] for fam, m, v, tg, st, d in rows],
    )
    return rows


def run_gold_checks(conn: Conn, s: Settings, t: Tenant, rows: list[tuple[Any, ...]]) -> list[CheckResult]:
    sv, g = s.schema_name("silver", t.code), s.schema_name("gold", t.code)
    tol = Decimal(str(s.tolerance_amount))
    out: list[CheckResult] = []
    a = db.scalar(conn, db.T("SELECT coalesce(sum(line_amount),0) FROM {g}.fct_po_line", g=g))
    b = db.scalar(conn, db.T("SELECT coalesce(sum(line_amount),0) FROM {sv}.po_line", sv=sv))
    out.append(
        CheckResult.make(
            "G-01", "gold", "fct_po_line", "blocking", float(abs(a - b)), float(tol), f"gold {a} vs silver {b}"
        )
    )
    a = db.scalar(conn, db.T("SELECT coalesce(sum(net_amount),0) FROM {g}.fct_invoice", g=g))
    b = db.scalar(conn, db.T("SELECT coalesce(sum(net_amount),0) FROM {sv}.invoice", sv=sv))
    out.append(
        CheckResult.make(
            "G-02", "gold", "fct_invoice", "blocking", float(abs(a - b)), float(tol), f"gold {a} vs silver {b}"
        )
    )
    n = db.scalar(
        conn,
        db.T("SELECT count(*) FROM {g}.agg_po_invoice_variance WHERE variance_pct < -100 OR variance_pct > 1000", g=g),
    )
    out.append(
        CheckResult.make("G-03", "gold", "agg_po_invoice_variance", "warning", n, 0, "variance_pct outside -100..+1000")
    )
    fams = {r[0] for r in rows}
    out.append(
        CheckResult.make(
            "G-04",
            "gold",
            "data_quality_scorecard",
            "blocking",
            len(set(FAMILIES) - fams),
            0,
            f"families present: {len(fams)} of {len(FAMILIES)}",
        )
    )
    bad = []
    for e in (x for x in registry.expand(s, registry.load_registry(), [t.code]) if x.layer == "gold"):
        ok = (
            e.certification == "certified"
            and e.grain
            and e.owner_role
            and e.steward
            and e.description
            and not e.contains_pii
            and e.consumers
            and e.how_to_use
            and e.freshness_sla_hours
            and not e.caveats
        )
        if not ok:
            bad.append(e.table_name)
    out.append(CheckResult.make("G-05", "gold", "*", "blocking", len(bad), 0, f"incomplete certification: {bad}"))
    return out
