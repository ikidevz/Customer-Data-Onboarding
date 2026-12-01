"""Optional step 12: publish gold to S3 + the Glue catalog and run a sample Athena query (Floci).

Not part of the core path (04-11). Without AWS (`aws.enabled = false`) the NDJSON files go to data/gold_exports/ instead.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from src import db
from src.aws.gold_export import athena_query, publish

if TYPE_CHECKING:
    from src.ledger import RunLedger
    from src.settings import Settings, Tenant


def step(s: Settings, t: Tenant, run: RunLedger) -> str:
    with db.as_role(
        s, s.reader_role(t.code)
    ) as conn:  # exported through the tenant reader: it can only see its own gold
        counts = publish(conn, s, t)
    run.counts.update(counts)
    total = sum(counts.values())
    if not s.aws.enabled:
        return f"Exported {len(counts)} gold tables ({total:,} rows) to data/gold_exports/gold/{t.code}/."
    note = ""
    try:
        rows = athena_query(
            s,
            t,
            "SELECT match_status, count(*) AS n FROM agg_po_invoice_variance GROUP BY match_status ORDER BY match_status",
        )
        note = f" Athena sample query returned {max(0, len(rows) - 1)} rows."
    except Exception as exc:
        note = f" (Athena sample query skipped: {type(exc).__name__}: {str(exc)[:80]})"
    return f"Exported {len(counts)} gold tables ({total:,} rows) to s3://{s.bucket('gold_exports')}/gold/{t.code}/ and registered them in Glue database {s.glue_database(t.code)}.{note}"


NAME = "12_publish_gold_to_aws"
