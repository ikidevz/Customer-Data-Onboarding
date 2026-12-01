"""Step 08: run L-01, B-01..B-03, C-01 and S-01..S-06; write platform.dq_results."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src import db
from src.exceptions import Blocked
from src.mapping.store import load_approved
from src.quality.checks import persist, run_ingest_checks, run_silver_checks

if TYPE_CHECKING:
    from src.ledger import RunLedger
    from src.settings import Settings, Tenant


def step(s: Settings, t: Tenant, run: RunLedger) -> str:
    m = load_approved(s, t.code)
    with db.engineer(s) as conn:
        conn.execute("DELETE FROM platform.dq_results WHERE tenant_code=%s AND layer <> 'gold'", (t.code,))
        res = run_ingest_checks(conn, s, t, [e.name for e in m.entities]) + run_silver_checks(conn, s, t)
        persist(conn, run.run_id, t.code, res)
        conn.commit()
    passed = sum(r.status == "pass" for r in res)
    failed = [r for r in res if r.status == "fail"]
    warned = [r for r in res if r.status == "warn"]
    run.counts.update(passed=passed, failed=len(failed), warnings=len(warned))
    if failed:
        raise Blocked("; ".join(f"{r.check_id}: {r.note} (observed {r.observed})" for r in failed))
    detail = f" Warnings: {', '.join(r.check_id for r in warned)}." if warned else ""
    return f"Checks: {passed} passed, 0 failed, {len(warned)} warnings.{detail}"


NAME = "08_run_quality_checks"
