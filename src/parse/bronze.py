"""Bronze tables: source-aligned text with lineage and no business logic. Created from the approved mapping."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from psycopg import sql

from src import db

if TYPE_CHECKING:
    from src.db import Conn
    from src.parse.common import ParsedTable

LINEAGE = ["_file_id", "_sheet", "_row_number", "_ingested_at", "_parse_warnings"]


def pg_col(name: str) -> str:
    if len(name) <= 60:
        return name
    # a stable suffix: the built-in hash() is salted per process and would rename the column on every run
    return name[:51] + "_" + hashlib.sha1(name.encode(), usedforsecurity=False).hexdigest()[:8]


def ensure_table(conn: Conn, schema: str, table: str, columns: list[str], with_payload: bool) -> list[str]:
    """Create the bronze table if needed and add any columns this file brought (always nullable text). Returns columns added."""
    cols = [pg_col(c) for c in columns]
    if not db.table_exists(conn, schema, table):
        defs: list[sql.Composable] = [sql.SQL("{} text").format(sql.Identifier(c)) for c in cols]
        defs += [
            sql.SQL("_file_id bigint NOT NULL"),
            sql.SQL("_sheet text"),
            sql.SQL("_row_number integer NOT NULL"),
            sql.SQL("_ingested_at timestamp NOT NULL"),
            sql.SQL("_parse_warnings text"),
        ]
        if with_payload:
            defs.append(sql.SQL("_payload jsonb"))
        conn.execute(sql.SQL("CREATE TABLE {} ({})").format(db.qn(schema, table), sql.SQL(", ").join(defs)))
        conn.execute(sql.SQL("CREATE INDEX ON {} (_file_id)").format(db.qn(schema, table)))
        return cols
    have = set(db.columns_of(conn, schema, table))
    added = [c for c in cols if c not in have]
    for c in added:
        conn.execute(sql.SQL("ALTER TABLE {} ADD COLUMN {} text").format(db.qn(schema, table), sql.Identifier(c)))
    if with_payload and "_payload" not in have:
        conn.execute(sql.SQL("ALTER TABLE {} ADD COLUMN _payload jsonb").format(db.qn(schema, table)))
    return added


def _clean(v: str | None) -> str | None:
    return v.replace("\x00", "") if isinstance(v, str) else v


def load_table(conn: Conn, schema: str, table: str, file_id: int, t: ParsedTable) -> int:
    """Idempotent per file: delete this file's rows, insert again."""
    conn.execute(sql.SQL("DELETE FROM {} WHERE _file_id = %s").format(db.qn(schema, table)), (file_id,))
    with_payload = any(r.payload is not None for r in t.rows)
    cols = [pg_col(c) for c in t.columns]
    names = cols + LINEAGE + (["_payload"] if with_payload else [])
    now = datetime.now(UTC).replace(tzinfo=None)
    rows: list[list[Any]] = []
    for r in t.rows:
        warn = r.warnings
        vals = [_clean(r.values.get(c)) for c in t.columns]
        if any(isinstance(v, str) and "\x00" in (r.values.get(c) or "") for v, c in zip(vals, t.columns, strict=False)):
            warn = ",".join(filter(None, [warn, "nul_removed"]))
        row = [*vals, file_id, t.source, r.row_number, now, warn]
        if with_payload:
            row.append(
                json.dumps(r.payload, ensure_ascii=False).replace("\\u0000", "") if r.payload is not None else None
            )
        rows.append(row)
    return db.insert_rows(conn, schema, table, names, rows)
