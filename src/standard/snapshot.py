"""Build a lint Snapshot from the live warehouse."""

from __future__ import annotations

from typing import TYPE_CHECKING

import yaml

from src import db
from src.mapping.models import Mapping
from src.mapping.store import mapping_path
from src.settings import Settings, workspace
from src.standard import registry
from src.standard.privileges import run_privilege_tests
from src.standard.rules import Snapshot

if TYPE_CHECKING:
    from src.db import Conn

SYSTEM = ("pg_", "information_schema", "public")


def build(conn: Conn, s: Settings) -> Snapshot:
    schemas = {
        r["schema_name"]
        for r in db.fetch_all(conn, "SELECT schema_name FROM information_schema.schemata")
        if not r["schema_name"].startswith(SYSTEM)
    }
    tables: dict[str, set[str]] = {}
    for r in db.fetch_all(
        conn, "SELECT table_schema, table_name FROM information_schema.tables WHERE table_type='BASE TABLE'"
    ):
        if r["table_schema"] in schemas:
            tables.setdefault(r["table_schema"], set()).add(r["table_name"])
    views = []
    for r in db.fetch_all(
        conn,
        """
        SELECT v.schemaname AS s, v.viewname AS v, coalesce(array_agg(DISTINCT n2.nspname) FILTER (WHERE n2.nspname IS NOT NULL), '{}') AS reads
        FROM pg_views v JOIN pg_class c ON c.relname=v.viewname JOIN pg_namespace n ON n.oid=c.relnamespace AND n.nspname=v.schemaname
        LEFT JOIN pg_depend d ON d.refobjid=c.oid AND d.deptype='n' LEFT JOIN pg_rewrite rw ON rw.oid=d.objid
        LEFT JOIN pg_depend d2 ON d2.objid=rw.oid AND d2.deptype='n' LEFT JOIN pg_class c2 ON c2.oid=d2.refobjid AND c2.oid<>c.oid
        LEFT JOIN pg_namespace n2 ON n2.oid=c2.relnamespace
        WHERE v.schemaname NOT LIKE 'pg_%%' AND v.schemaname<>'information_schema' GROUP BY 1,2""",
    ):
        views.append((r["s"], r["v"], set(r["reads"])))
    enabled = [t.code for t in s.enabled_tenants()]
    reg = registry.expand(s, registry.load_registry(), enabled)
    lineage = [
        (r["output_table"], list(r["input_tables"] or []))
        for r in db.fetch_all(conn, "SELECT DISTINCT output_table, input_tables FROM platform.lineage")
    ]
    priv_fail: list[str] = []
    for t in enabled:
        _, _, checks = run_privilege_tests(s, t, [o for o in enabled if o != t])
        priv_fail += [f"{t}: {c.name} ({c.detail})" for c in checks if not c.ok]
    grants = db.fetch_all(
        conn,
        "SELECT grantee, table_schema FROM information_schema.role_table_grants WHERE grantee LIKE %s OR grantee=%s GROUP BY 1,2",
        (s.reader_role("%"), s.success_role),
    )
    readers = [
        (g["grantee"], g["table_schema"])
        for g in grants
        if g["grantee"].startswith(s.reader_role("")) and g["table_schema"].startswith(("silver_", "bronze_"))
    ]
    cs_bronze = [
        (g["grantee"], g["table_schema"])
        for g in grants
        if g["grantee"] == s.success_role and g["table_schema"].startswith("bronze_")
    ]
    profile = yaml.safe_load((workspace() / "config" / "masking_profile.yaml").read_text(encoding="utf-8")) or {}
    past, unresolved = {}, []
    for t in enabled:
        b = s.schema_name("bronze", t)
        for tbl in tables.get(b, ()):
            n = db.scalar(
                conn,
                db.T(
                    "SELECT count(*) FROM {b}.{tbl} x JOIN platform.file_manifest m ON m.file_id=x._file_id WHERE m.status='parsed' AND x._ingested_at < (now() at time zone 'utc') - make_interval(days => %s) AND NOT EXISTS (SELECT 1 FROM platform.drift_events d WHERE d.file_id=m.file_id AND d.policy_decision IN ('blocked','needs_approval'))",
                    b=b,
                    tbl=tbl,
                ),
                (s.bronze_retention_days,),
            )
            if n:
                past[f"{b}.{tbl}"] = n
        for r in db.fetch_all(
            conn,
            "SELECT file_name, (now() at time zone 'utc')::date - received_at::date AS age FROM platform.file_manifest WHERE tenant_code=%s AND status='quarantined' AND received_at < (now() at time zone 'utc') - make_interval(days => %s)",
            (t, s.unresolved_alert_days),
        ):
            unresolved.append((f"{t}/{r['file_name']}", r["age"]))
    maps = []
    for t in enabled:
        p = mapping_path(t)
        if p.exists():
            m = Mapping.from_yaml(p)
            maps.append((t, m.version, m.adr))
    return Snapshot(
        s.environment,
        s.database_name,
        schemas,
        tables,
        views,
        reg,
        [t.code for t in s.tenants],
        enabled,
        lineage,
        priv_fail,
        readers,
        cs_bronze,
        set((profile.get("columns") or {}).keys()),
        past,
        unresolved,
        maps,
    )
