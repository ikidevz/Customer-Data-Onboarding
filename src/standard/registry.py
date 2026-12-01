"""Load config/registry/table_registry.toml, expand its patterns for tenants, stamp it into PostgreSQL."""

from __future__ import annotations

import json
import tomllib
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from psycopg import sql

from src import db
from src.settings import Settings, workspace

if TYPE_CHECKING:
    from pathlib import Path

    from src.db import Conn

REQUIRED_FIELDS = ("layer", "schema", "table", "kind", "owner_role", "steward", "grain", "description", "certification")


@dataclass
class RegEntry:
    layer: str
    schema_name: str
    table_name: str
    kind: str
    owner_role: str | None
    steward: str | None
    grain: str | None
    description: str | None
    contains_pii: bool
    pii_columns: list[str]
    certification: str
    caveats: str
    freshness_sla_hours: int | None
    consumers: list[str]
    retention_days: int | None
    contract_version: int | None
    how_to_use: str
    tenant_code: str
    extra: dict[str, Any] = field(default_factory=dict)

    def as_row(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("pii_columns")
        d.pop("how_to_use")
        d.pop("extra")
        d["consumers"] = json.dumps(self.consumers)
        return d


def load_registry(root: Path | None = None, path: Path | None = None) -> list[dict[str, Any]]:
    p = path or (root or workspace()) / "config" / "registry" / "table_registry.toml"
    with open(p, "rb") as fh:
        tables: list[dict[str, Any]] = tomllib.load(fh).get("table", [])
    return tables


def expand(settings: Settings, patterns: list[dict[str, Any]], tenant_codes: list[str] | None = None) -> list[RegEntry]:
    tenants = tenant_codes if tenant_codes is not None else [t.code for t in settings.enabled_tenants()]
    out: list[RegEntry] = []
    for p in patterns:
        scoped = [t for t in tenants if not p.get("tenants") or t in p["tenants"]]
        targets = ["platform"] if p["layer"] == "platform" else scoped
        for t in targets:
            schema = (
                settings.schema_name("platform") if p["layer"] == "platform" else settings.schema_name(p["layer"], t)
            )
            consumers = [c.replace("tenant_reader_<tenant>", settings.reader_role(t)) for c in p.get("consumers", [])]
            out.append(
                RegEntry(
                    layer=p["layer"],
                    schema_name=schema,
                    table_name=p["table"],
                    kind=p.get("kind", ""),
                    owner_role=p.get("owner_role"),
                    steward=p.get("steward"),
                    grain=p.get("grain"),
                    description=p.get("description"),
                    contains_pii=bool(p.get("contains_pii", False)),
                    pii_columns=list(p.get("pii_columns", [])),
                    certification=p.get("certification", "n/a"),
                    caveats=p.get("caveats", ""),
                    freshness_sla_hours=p.get("freshness_sla_hours"),
                    consumers=consumers,
                    retention_days=p.get("retention_days"),
                    contract_version=p.get("contract_version"),
                    how_to_use=p.get("how_to_use", ""),
                    tenant_code=t,
                )
            )
    return out


def stamp(conn: Conn, settings: Settings, entries: list[RegEntry]) -> int:
    """Upsert platform.table_registry and COMMENT ON every table that already exists."""
    n = 0
    for e in entries:
        row = e.as_row()
        cols = list(row)
        updates = sql.SQL(", ").join(
            sql.SQL("{0}=EXCLUDED.{0}").format(sql.Identifier(c))
            for c in cols
            if c not in ("schema_name", "table_name")
        )
        conn.execute(
            sql.SQL(
                "INSERT INTO platform.table_registry ({cols}) VALUES ({vals}) ON CONFLICT (schema_name, table_name) DO UPDATE SET {updates}"
            ).format(
                cols=sql.SQL(", ").join(sql.Identifier(c) for c in cols),
                vals=sql.SQL(", ").join(sql.Placeholder() for _ in cols),
                updates=updates,
            ),
            [row[c] for c in cols],
        )
        if db.table_exists(conn, e.schema_name, e.table_name):
            comment = f"owner={e.owner_role}; steward={e.steward}; grain={e.grain}; {e.description}; certification={e.certification}"
            conn.execute(
                sql.SQL("COMMENT ON TABLE {} IS {}").format(db.qn(e.schema_name, e.table_name), sql.Literal(comment))
            )
        n += 1
    return n
