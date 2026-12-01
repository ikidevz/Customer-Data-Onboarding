"""Step 01: database, roles, schemas, platform + silver + gold tables, grants, privilege tests."""

from __future__ import annotations

from typing import TYPE_CHECKING

from psycopg import sql

from src import db
from src.exceptions import Blocked
from src.runner import run_for_tenants
from src.standard import registry
from src.standard.privileges import PROBE_SCHEMA, run_privilege_tests

if TYPE_CHECKING:
    from src.db import Conn
    from src.ledger import RunLedger
    from src.settings import Settings, Tenant


def _ensure_role(conn: Conn, name: str, password: str | None, login: bool = True) -> None:
    exists = db.scalar(conn, "SELECT 1 FROM pg_roles WHERE rolname=%s", (name,))
    verb = sql.SQL("ALTER ROLE") if exists else sql.SQL("CREATE ROLE")
    tail = sql.SQL("LOGIN PASSWORD {}").format(sql.Literal(password)) if login else sql.SQL("NOLOGIN")
    conn.execute(sql.SQL("{} {} {}").format(verb, sql.Identifier(name), tail))


def setup_platform(s: Settings) -> None:
    # 1. the environment database (one per environment)
    with db.admin(s, dbname="postgres", autocommit=True) as conn:
        if not db.scalar(conn, "SELECT 1 FROM pg_database WHERE datname=%s", (s.database_name,)):
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(s.database_name)))
    # 2. shared roles + platform schema + platform tables
    pw = s.role_password.get_secret_value()
    with db.admin(s, autocommit=True) as conn:
        _ensure_role(conn, s.admin_role, None, login=False)
        _ensure_role(conn, s.engineer_role, pw)
        _ensure_role(conn, s.success_role, pw)
        conn.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        conn.execute(
            sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                sql.Identifier(s.database_name), sql.Identifier(s.engineer_role)
            )
        )
        for schema in (s.schema_name("platform"), PROBE_SCHEMA):
            conn.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION {}").format(
                    sql.Identifier(schema), sql.Identifier(s.engineer_role)
                )
            )
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(s.engineer_role)))
        db.run_sql_file(conn, "platform.sql")
        conn.execute(sql.SQL("CREATE TABLE IF NOT EXISTS {}.probe (x integer)").format(sql.Identifier(PROBE_SCHEMA)))
        conn.execute("RESET ROLE")
        p = sql.Identifier(s.schema_name("platform"))
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(p, sql.Identifier(s.success_role)))
        conn.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(p, sql.Identifier(s.success_role)))
        conn.execute(
            sql.SQL("ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} GRANT SELECT ON TABLES TO {}").format(
                sql.Identifier(s.engineer_role), p, sql.Identifier(s.success_role)
            )
        )


def provision(s: Settings, t: Tenant) -> None:
    eng, cs, rd = s.engineer_role, s.success_role, s.reader_role(t.code)
    bronze, silver, gold = (s.schema_name(x, t.code) for x in ("bronze", "silver", "gold"))
    with db.admin(s, autocommit=True) as conn:
        _ensure_role(conn, rd, s.role_password.get_secret_value())
        for schema in (bronze, silver, gold):
            conn.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION {}").format(
                    sql.Identifier(schema), sql.Identifier(eng)
                )
            )
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(eng)))
        db.run_sql_file(conn, "silver.sql", schema=silver)
        db.run_sql_file(conn, "gold.sql", schema=gold)
        conn.execute(
            "INSERT INTO platform.tenant (tenant_code, tenant_name, environment, status, created_at) "
            "VALUES (%s,%s,%s,'active', now() at time zone 'utc') "
            "ON CONFLICT (tenant_code) DO UPDATE SET tenant_name=EXCLUDED.tenant_name, environment=EXCLUDED.environment, status='active'",
            (t.code, t.name, s.environment),
        )
        conn.execute("RESET ROLE")
        # grants (access model matrix, section 6.2): converge, so revoke first
        for role in (cs, rd):
            for schema in (bronze, silver, gold):
                conn.execute(
                    sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(sql.Identifier(schema), sql.Identifier(role))
                )
                conn.execute(
                    sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(
                        sql.Identifier(schema), sql.Identifier(role)
                    )
                )
        for schema, role in ((silver, cs), (gold, cs), (gold, rd)):
            conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(schema), sql.Identifier(role)))
            conn.execute(
                sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
            conn.execute(
                sql.SQL("ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} GRANT SELECT ON TABLES TO {}").format(
                    sql.Identifier(eng), sql.Identifier(schema), sql.Identifier(role)
                )
            )
        # raw rejects keep the original payload: engineer only
        conn.execute(sql.SQL("REVOKE ALL ON {}.reject FROM {}").format(sql.Identifier(silver), sql.Identifier(cs)))
    with db.engineer(s, autocommit=True) as conn:
        entries = [e for e in registry.expand(s, registry.load_registry(), [t.code]) if e.layer != "platform"]
        entries += [e for e in registry.expand(s, registry.load_registry(), [t.code]) if e.layer == "platform"]
        registry.stamp(conn, s, entries)


def step(s: Settings, t: Tenant, run: RunLedger) -> str:
    others = [o.code for o in s.enabled_tenants() if o.code != t.code]
    passed, total, checks = run_privilege_tests(s, t.code, others)
    run.counts.update(privilege_checks_passed=passed, privilege_checks_total=total)
    if passed != total:
        failed = "; ".join(f"{c.name} -> {c.detail}" for c in checks if not c.ok)
        raise Blocked(f"privilege check failed ({passed} of {total}): {failed}")
    return f"Tenant {t.code} ready; privilege check passed ({passed} of {total})."


def run(settings: Settings) -> int:
    """Create the database, roles and platform schema, provision every enabled tenant, then prove isolation."""
    setup_platform(settings)
    for tenant in settings.enabled_tenants():  # every tenant exists before any isolation test runs
        provision(settings, tenant)
    return run_for_tenants(NAME, step, settings)


NAME = "01_create_tenants"
