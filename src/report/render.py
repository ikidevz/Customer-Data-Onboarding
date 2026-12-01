from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from src import db
from src.quality.gold import FAMILIES

if TYPE_CHECKING:
    from src.db import Conn
    from src.settings import Settings, Tenant

TEMPLATES = Path(__file__).parent / "templates"


def gather(conn: Conn, s: Settings, t: Tenant) -> dict[str, Any]:
    g = s.schema_name("gold", t.code)
    sc = db.fetch_all(
        conn,
        db.T(
            "SELECT check_family, metric, value, target, status, detail FROM {g}.data_quality_scorecard ORDER BY check_family, metric",
            g=g,
        ),
    )
    by_fam = {f: [r for r in sc if r["check_family"] == f] for f in FAMILIES}
    top = db.fetch_all(
        conn,
        db.T(
            """SELECT d.canonical_name, sum(a.po_amount) AS spend, count(DISTINCT a.month_start_date) AS months
                                 FROM {g}.agg_spend_supplier_month a JOIN {g}.dim_supplier d USING (supplier_key)
                                 GROUP BY 1 ORDER BY spend DESC LIMIT 10""",
            g=g,
        ),
    )
    var = db.fetch_all(
        conn,
        db.T(
            "SELECT match_status, count(*) AS n, coalesce(sum(variance_amount),0) AS amount FROM {g}.agg_po_invoice_variance GROUP BY 1 ORDER BY 1",
            g=g,
        ),
    )
    aging = db.fetch_all(
        conn,
        db.T(
            "SELECT as_of_date, age_bucket, invoice_count, open_amount FROM {g}.agg_payment_aging ORDER BY array_position(ARRAY['current','1-30','31-60','61-90','over_90'], age_bucket)",
            g=g,
        ),
    )
    totals = db.fetch_one(
        conn,
        db.T(
            "SELECT (SELECT count(*) FROM {g}.fct_po_line) AS lines, (SELECT count(DISTINCT po_number) FROM {g}.fct_po_line) AS pos, (SELECT count(*) FROM {g}.fct_invoice) AS invoices",
            g=g,
        ),
    )
    flags = [r for r in sc if r["status"] in ("warn", "fail")]
    return {
        "tenant": t,
        "families": by_fam,
        "top_suppliers": top,
        "variance": var,
        "aging": aging,
        "totals": totals,
        "flags": flags,
        "batch": sc[0]["batch_id"] if sc and "batch_id" in sc[0] else None,
    }


def summary(ctx: dict[str, Any]) -> str:
    fl = ctx["flags"]
    tt = ctx["totals"]
    base = f"We processed {tt['pos']:,} purchase orders ({tt['lines']:,} lines) and {tt['invoices']:,} invoices for {ctx['tenant'].name}."
    if not fl:
        return base + " Every quality check passed."
    return (
        base
        + f" {len(fl)} item{'s' if len(fl) != 1 else ''} need{'' if len(fl) != 1 else 's'} your attention; they are marked below."
    )


def render(conn: Conn, s: Settings, t: Tenant) -> str:
    ctx = gather(conn, s, t)
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html", "j2"]))
    return env.get_template("scorecard.html.j2").render(
        summary=summary(ctx), generated=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"), **ctx
    )
