"""Step 10: one static HTML scorecard per tenant (data/reports/<tenant>.html, and the reports bucket when AWS is on)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src import db
from src.aws.storage import make_store
from src.report.render import render
from src.settings import Settings, Tenant, workspace

if TYPE_CHECKING:
    from src.ledger import RunLedger


def step(s: Settings, t: Tenant, run: RunLedger) -> str:
    with db.engineer(s) as conn:
        html = render(conn, s, t)
    (workspace() / "data" / "reports").mkdir(parents=True, exist_ok=True)
    path = workspace() / "data" / "reports" / f"{t.code}.html"
    path.write_text(html, encoding="utf-8")
    where = ""
    if s.aws.enabled:
        uri = make_store(s).put("reports", f"{t.code}.html", html.encode("utf-8"), "text/html")
        where = f" and {uri}"
    return f"Report written: data/reports/{t.code}.html{where}"


NAME = "10_write_customer_reports"
