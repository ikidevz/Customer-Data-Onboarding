"""Run ledger and lineage rows. Every script writes one ledger row per tenant at start and end."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

import psycopg

from src import db
from src.exceptions import Blocked

if TYPE_CHECKING:
    from types import TracebackType

    from src.db import Conn
    from src.settings import Settings


class RunLedger:
    def __init__(self, settings: Settings, script: str, tenant: str | None):
        self.s, self.script, self.tenant = settings, script, tenant
        self.run_id: int | None = None
        self.counts: dict[str, Any] = {}
        self.message: str | None = None
        self._t0 = time.time()
        self._conn: Conn | None = None

    def __enter__(self) -> RunLedger:
        try:
            self._conn = db.engineer(self.s, autocommit=True)
            row = db.fetch_one(
                self._conn,
                "INSERT INTO platform.run_ledger (script, tenant_code, started_at, status) "
                "VALUES (%s, %s, now() at time zone 'utc', 'running') RETURNING run_id",
                (self.script, self.tenant),
            )
            self.run_id = row["run_id"] if row else None
        except (psycopg.errors.UndefinedTable, psycopg.errors.InvalidSchemaName, psycopg.errors.InvalidCatalogName):
            self._conn = None  # platform not created yet (script 01 creates it)
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        status = "succeeded"
        message = self.message
        if exc_type is Blocked:
            status, message = "blocked", str(exc)
        elif exc_type is not None:
            status, message = "failed", f"{exc_type.__name__}: {exc}"
        self.counts["seconds"] = round(time.time() - self._t0, 2)
        if self._conn is not None and self.run_id is not None:
            self._conn.execute(
                "UPDATE platform.run_ledger SET finished_at = now() at time zone 'utc', status=%s, counts=%s, message=%s WHERE run_id=%s",
                (status, json.dumps(self.counts, default=str), message, self.run_id),
            )
            self._conn.close()
        if self.s.aws.enabled:
            from src.aws.cwlogs import emit

            emit(self.s, self.tenant, f"{self.script} {status}: {message}")

    def lineage(self, output_table: str, input_tables: list[str], rows_out: int) -> None:
        if self._conn is None or self.run_id is None:
            return
        self._conn.execute(
            "INSERT INTO platform.lineage (run_id, script, tenant_code, output_table, input_tables, rows_out, finished_at) "
            "VALUES (%s,%s,%s,%s,%s,%s, now() at time zone 'utc')",
            (self.run_id, self.script, self.tenant, output_table, json.dumps(input_tables), rows_out),
        )
