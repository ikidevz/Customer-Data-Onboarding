"""Step 07: conform bronze to the canonical silver model (full deterministic rebuild per tenant), with PII masked."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src import db
from src.conform.builder import build
from src.exceptions import Blocked
from src.mapping.store import load_approved
from src.settings import Settings, Tenant, load_approvals
from src.standard import registry

if TYPE_CHECKING:
    from src.ledger import RunLedger


def step(s: Settings, t: Tenant, run: RunLedger) -> str:
    mapping = load_approved(s, t.code)
    batch = f"B{run.run_id or 0}-{t.code}"
    with db.engineer(s) as conn:
        pending = db.scalar(
            conn,
            "SELECT count(*) FROM platform.drift_events WHERE tenant_code=%s AND policy_decision IN ('blocked','needs_approval')",
            (t.code,),
        )
        if pending:
            raise Blocked(
                f"{pending} drift events are unresolved: run scripts/06_check_contracts.py and approve them in config/approvals.toml"
            )
        res = build(conn, s, t, mapping, load_approvals(), batch)
        silver = s.schema_name("silver", t.code)
        registry.stamp(
            conn, s, [e for e in registry.expand(s, registry.load_registry(), [t.code]) if e.layer == "silver"]
        )
        sizes = {
            **res,
            "reject": res["rejects"],
            "supplier_alias": res["alias"],
            "uom_map": db.scalar(conn, db.T("SELECT count(*) FROM {silver}.uom_map", silver=silver)),
        }
        for tbl in (
            "purchase_order",
            "po_line",
            "invoice",
            "payment",
            "supplier",
            "supplier_alias",
            "item",
            "uom_map",
            "reject",
        ):
            run.lineage(f"{silver}.{tbl}", [f"{s.schema_name('bronze', t.code)}.*"], sizes[tbl])
        conn.commit()
    run.counts.update(
        {k: v for k, v in res.items() if k not in ("decisions", "stats")},
        **res["stats"],
        **{f"match_{k}": v for k, v in res["decisions"].items()},
    )
    review = res["decisions"].get("review", 0)
    return (
        f"Silver built: {res['purchase_order']:,} POs, {res['po_line']:,} lines, {res['invoice']:,} invoices, {res['payment']:,} payments; "
        f"{res['supplier']} suppliers ({review} pending review); {res['rejects']} rejects."
    )


NAME = "07_conform_to_silver"
