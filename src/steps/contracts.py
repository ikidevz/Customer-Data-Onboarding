"""Step 06: compare each parsed file's header with the approved contract and apply the drift policy."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from psycopg import sql

from src import db
from src.aws import notify
from src.contracts.drift import classify, type_failures
from src.exceptions import Blocked
from src.mapping.models import ContractColumn
from src.mapping.store import load_approved
from src.parse.bronze import pg_col
from src.settings import Settings, Tenant, load_approvals

if TYPE_CHECKING:
    from src.ledger import RunLedger


def step(s: Settings, t: Tenant, run: RunLedger) -> str:
    mapping = load_approved(s, t.code)
    approvals = load_approvals()["drift"]
    bronze = s.schema_name("bronze", t.code)
    counts: Counter[str] = Counter()
    unresolved: list[str] = []
    with db.engineer(s) as conn:
        files = db.fetch_all(
            conn,
            "SELECT file_id, file_name, parse_stats FROM platform.file_manifest WHERE tenant_code=%s AND status='parsed' ORDER BY file_id",
            (t.code,),
        )
        conn.execute("DELETE FROM platform.drift_events WHERE tenant_code=%s", (t.code,))
        for f in files:
            for table, st in (f["parse_stats"] or {}).get("tables", {}).items():
                em = mapping.entity(st["entity"])
                if em is None:
                    continue
                contract = {
                    k: ContractColumn.model_validate(v) if not isinstance(v, ContractColumn) else v
                    for k, v in mapping.contract.get(em.name, {}).items()
                }
                expected = [c.source for c in em.columns]
                typed = {
                    c.source: c.type
                    for c in em.columns
                    if c.type in ("decimal", "date", "timestamp") and c.source in st["columns"]
                }
                failures: dict[str, tuple[int, int]] = {}
                for col, ctype in typed.items():
                    rows = db.fetch_all(
                        conn,
                        sql.SQL("SELECT {} AS v FROM {} WHERE _file_id=%s").format(
                            sql.Identifier(pg_col(col)), db.qn(bronze, table)
                        ),
                        (f["file_id"],),
                    )
                    failures[col] = type_failures([r["v"] for r in rows], ctype, t)
                for ev in classify(t, em.name, contract, expected, st["columns"], approvals, failures):
                    conn.execute(
                        "INSERT INTO platform.drift_events (tenant_code, file_id, entity, kind, column_name, candidate_column, similarity, policy_decision, approved_by, decided_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s, now() at time zone 'utc')",
                        (
                            t.code,
                            f["file_id"],
                            ev.entity,
                            ev.kind,
                            ev.column,
                            ev.candidate,
                            ev.similarity,
                            ev.decision,
                            ev.approved_by,
                        ),
                    )
                    counts[ev.decision] += 1
                    if ev.unresolved:
                        unresolved.append(
                            f"{f['file_name']}: {ev.kind} {ev.column}" + (f" -> {ev.candidate}" if ev.candidate else "")
                        )
        conn.commit()
    run.counts.update(dict(counts))
    if unresolved:
        for u in unresolved[:10]:
            notify.alert(s, "drift_needs_approval", t.code, {"detail": u})
        needs = counts["needs_approval"]
        raise Blocked(
            f"{len(unresolved)} drift events need a decision ({needs} rename candidates need an entry in config/approvals.toml, "
            f"{counts['blocked']} are blocking). First: {unresolved[0]}"
        )
    if not counts:
        return "No drift."
    return f"{sum(counts.values())} drift events: " + ", ".join(f"{v} {k}" for k, v in counts.items()) + "."


NAME = "06_check_contracts"
