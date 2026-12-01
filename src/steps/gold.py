"""Step 09: rebuild gold from silver, run G-01..G-05 before committing, build the scorecard."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src import db
from src.exceptions import Blocked
from src.quality.checks import persist
from src.quality.gold import build_marts, build_scorecard, run_gold_checks
from src.standard import registry

if TYPE_CHECKING:
    from src.ledger import RunLedger
    from src.settings import Settings, Tenant


def step(s: Settings, t: Tenant, run: RunLedger) -> str:
    batch = f"B{run.run_id or 0}-{t.code}"
    g = s.schema_name("gold", t.code)
    with db.engineer(s) as conn:
        counts = build_marts(conn, s, t)
        rows = build_scorecard(conn, s, t, batch)
        res = run_gold_checks(conn, s, t, rows)
        conn.execute("DELETE FROM platform.dq_results WHERE tenant_code=%s AND layer='gold'", (t.code,))
        persist(conn, run.run_id, t.code, res)
        failed = [r for r in res if r.status == "fail"]
        if failed:
            conn.rollback()
            raise Blocked("; ".join(f"{r.check_id}: {r.note}" for r in failed))
        for tbl in counts:
            run.lineage(f"{g}.{tbl}", [f"{s.schema_name('silver', t.code)}.*"], counts[tbl])
        run.lineage(
            f"{g}.data_quality_scorecard",
            ["platform.dq_results", "platform.file_manifest", "platform.drift_events", "platform.match_decision"],
            len(rows),
        )
        registry.stamp(
            conn, s, [e for e in registry.expand(s, registry.load_registry(), [t.code]) if e.layer == "gold"]
        )
        conn.commit()
    run.counts.update(counts, scorecard_rows=len(rows))
    warns = sum(r.status == "warn" for r in res)
    return f"Gold published: {len(counts) + 1} tables; checks passed" + (f" ({warns} warnings)." if warns else ".")


NAME = "09_publish_gold"
