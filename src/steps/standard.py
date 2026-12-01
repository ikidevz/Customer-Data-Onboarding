"""Step 11: the medallion standard as code. Runs rules M1..M10 on the live warehouse, writes the lint report and the data catalog."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from src import db
from src.aws import notify
from src.console import echo
from src.ledger import RunLedger
from src.standard import catalog, snapshot
from src.standard.rules import run_rules

if TYPE_CHECKING:
    from src.settings import Settings


def run(s: Settings) -> int:
    """Lint the live warehouse against the ten rules, write the report and the catalog. Returns 1 on violations."""
    with RunLedger(s, NAME, None) as run:
        with db.engineer(s) as conn:
            sn = snapshot.build(conn, s)
            results = run_rules(sn)
            conn.execute("DELETE FROM platform.standard_lint_results")
            db.insert_rows(
                conn,
                "platform",
                "standard_lint_results",
                ["run_id", "rule_id", "status", "violation_count", "details"],
                [
                    [
                        run.run_id or 0,
                        r.rule_id,
                        "pass" if r.ok else "fail",
                        len(r.violations),
                        json.dumps(r.violations),
                    ]
                    for r in results
                ],
            )
            catalog.write_catalog(conn, s)
            conn.commit()
        bad = [r for r in results if not r.ok]
        n = sum(len(r.violations) for r in results)
        run.counts.update(rules=len(results), violations=n)
        msg = f"{len(results)} rules checked, {n} violations."
        run.message = msg
    echo(f"[{NAME}] {msg}")
    for r in bad:
        echo(f"  {r.rule_id} {r.title}")
        for v in r.violations[:10]:
            echo(f"    - {v}")
        notify.alert(s, "standard_violation", None, {"rule": r.rule_id, "violations": r.violations[:5]})
    return 1 if bad else 0


NAME = "11_check_standard"
