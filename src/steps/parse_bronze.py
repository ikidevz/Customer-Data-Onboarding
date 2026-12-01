"""Step 05: parse landed files into bronze tables (all text, with lineage). Corrupt files are quarantined; the run continues."""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from src import db
from src.aws import notify
from src.aws.storage import read_uri
from src.exceptions import Blocked
from src.mapping.store import load_approved
from src.parse import parse_for_mapping
from src.parse.bronze import ensure_table, load_table
from src.parse.common import Quarantine
from src.standard import registry

if TYPE_CHECKING:
    from src.ledger import RunLedger
    from src.settings import Settings, Tenant


def step(s: Settings, t: Tenant, run: RunLedger) -> str:
    mapping = load_approved(s, t.code)
    bronze = s.schema_name("bronze", t.code)
    files = rows = 0
    warn_total = 0
    quarantined: list[str] = []
    excl: Counter[str] = Counter()
    with db.engineer(s) as conn:
        conn.execute(db.T("CREATE SCHEMA IF NOT EXISTS {bronze}", bronze=bronze))
        todo = db.fetch_all(
            conn,
            "SELECT file_id, file_name, landing_path FROM platform.file_manifest WHERE tenant_code=%s AND status='landed' ORDER BY file_id",
            (t.code,),
        )
        for f in todo:
            try:
                tables, hidden = parse_for_mapping(read_uri(s, f["landing_path"]), f["file_name"], t, mapping)
            except Quarantine as exc:
                conn.execute(
                    "UPDATE platform.file_manifest SET status='quarantined', quarantine_reason=%s WHERE file_id=%s",
                    (exc.reason, f["file_id"]),
                )
                conn.commit()
                quarantined.append(f"{f['file_name']} ({exc.reason})")
                notify.alert(
                    s, "quarantined_file", t.code, {"file": f["file_name"], "reason": exc.reason, "detail": exc.detail}
                )
                continue
            stats: dict[str, Any] = {"tables": {}, "hidden_sheets": hidden}
            n_rows = 0
            for et in tables:
                ensure_table(
                    conn, bronze, et.bronze_table, et.table.columns, any(r.payload is not None for r in et.table.rows)
                )
                n = load_table(conn, bronze, et.bronze_table, f["file_id"], et.table)
                if n != et.table.rows_read - sum(
                    et.table.excluded.values()
                ):  # gate: rows parsed = rows read - excluded
                    raise Blocked(
                        f"row count mismatch in {f['file_name']}: wrote {n}, expected {et.table.rows_read - sum(et.table.excluded.values())}"
                    )
                st = et.table.stats()
                st.update(entity=et.entity, columns=et.table.columns)
                stats["tables"][et.bronze_table] = st
                n_rows += n
                excl.update(et.table.excluded)
                warn_total += sum(1 for r in et.table.rows if r.warnings and "excel_date_converted" not in r.warnings)
            conn.execute(
                "UPDATE platform.file_manifest SET status='parsed', parsed_at=%s, row_count=%s, parse_stats=%s WHERE file_id=%s",
                (datetime.now(UTC).replace(tzinfo=None), n_rows, json.dumps(stats, default=str), f["file_id"]),
            )
            conn.commit()
            files += 1
            rows += n_rows
        entries = [e for e in registry.expand(s, registry.load_registry(), [t.code]) if e.layer == "bronze"]
        registry.stamp(conn, s, entries)
        conn.commit()
    ex_txt = ", ".join(f"{v:,} {k.replace('_', ' ')}" for k, v in excl.items()) or "0"
    run.counts.update(
        files_parsed=files, rows=rows, excluded=dict(excl), quarantined=len(quarantined), row_warnings=warn_total
    )
    q = f" Quarantined: {', '.join(quarantined)}." if quarantined else ""
    return f"Parsed {files} files: {rows:,} rows, {ex_txt} excluded, {warn_total} row warnings.{q}"


NAME = "05_parse_to_bronze"
