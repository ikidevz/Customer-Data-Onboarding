"""Privilege tests that connect AS each role (oracle test O7 / spike S4). Forbidden reads must fail loudly."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import psycopg
from psycopg import sql

from src import db

if TYPE_CHECKING:
    from src.settings import Settings

PROBE_SCHEMA = "sandbox_probe"


@dataclass
class PrivCheck:
    name: str
    role: str
    query: db.Query
    expect_ok: bool
    ok: bool = False
    detail: str = ""


def _try(settings: Settings, role: str, query: db.Query) -> tuple[bool, str]:
    try:
        with db.as_role(settings, role) as conn:
            row = db.fetch_one(conn, query)
            val = next(iter(row.values())) if row else None
            return True, f"ok ({val})"
    except psycopg.errors.InsufficientPrivilege:
        return False, "permission denied"
    except psycopg.Error as exc:  # e.g. missing table: not a privilege result, surface it
        return False, f"error: {type(exc).__name__}: {str(exc).splitlines()[0]}"


def build_checks(settings: Settings, tenant: str, other_tenants: list[str]) -> list[PrivCheck]:
    eng, cs, rd = settings.engineer_role, settings.success_role, settings.reader_role(tenant)
    g, s, b = (settings.schema_name(x, tenant) for x in ("gold", "silver", "bronze"))
    p = settings.schema_name("platform")

    def usage(schema: str) -> sql.Composed:
        return sql.SQL("SELECT has_schema_privilege({}, 'USAGE') AS v").format(sql.Literal(db.check_ident(schema)))

    c: list[PrivCheck] = [
        PrivCheck("reader reads own gold", rd, db.T("SELECT count(*) FROM {g}.dim_date", g=g), True),
        PrivCheck("reader cannot read own silver", rd, db.T("SELECT count(*) FROM {s}.purchase_order", s=s), False),
        PrivCheck("reader cannot read platform", rd, db.T("SELECT count(*) FROM {p}.tenant", p=p), False),
        PrivCheck(
            "reader cannot read sandbox",
            rd,
            db.T("SELECT count(*) FROM {PROBE_SCHEMA}.probe", PROBE_SCHEMA=PROBE_SCHEMA),
            False,
        ),
        PrivCheck("reader has no bronze usage", rd, usage(b), True),  # expect value False, handled below
        PrivCheck("customer_success reads silver", cs, db.T("SELECT count(*) FROM {s}.purchase_order", s=s), True),
        PrivCheck("customer_success reads gold", cs, db.T("SELECT count(*) FROM {g}.dim_date", g=g), True),
        PrivCheck("customer_success reads platform", cs, db.T("SELECT count(*) FROM {p}.tenant", p=p), True),
        PrivCheck("customer_success cannot read raw rejects", cs, db.T("SELECT count(*) FROM {s}.reject", s=s), False),
        PrivCheck(
            "customer_success cannot read sandbox",
            cs,
            db.T("SELECT count(*) FROM {PROBE_SCHEMA}.probe", PROBE_SCHEMA=PROBE_SCHEMA),
            False,
        ),
        PrivCheck("customer_success has no bronze usage", cs, usage(b), True),
        PrivCheck("engineer reads silver", eng, db.T("SELECT count(*) FROM {s}.purchase_order", s=s), True),
        PrivCheck("engineer reads gold", eng, db.T("SELECT count(*) FROM {g}.dim_date", g=g), True),
        PrivCheck("engineer has bronze usage", eng, usage(b), True),
    ]
    for o in other_tenants:
        other_gold = settings.schema_name("gold", o)
        c.append(
            PrivCheck(
                f"reader cannot read {o} gold", rd, db.T("SELECT count(*) FROM {t}", t=(other_gold, "dim_date")), False
            )
        )
    return c


# checks whose expected *value* is False (schema usage = false means no access)
_EXPECT_FALSE = {"reader has no bronze usage", "customer_success has no bronze usage"}


def run_privilege_tests(settings: Settings, tenant: str, other_tenants: list[str]) -> tuple[int, int, list[PrivCheck]]:
    checks = build_checks(settings, tenant, other_tenants)
    passed = 0
    for ch in checks:
        ok, detail = _try(settings, ch.role, ch.query)
        if ch.name in _EXPECT_FALSE:
            ch.ok = ok and detail == "ok (False)"
        else:
            ch.ok = ok == ch.expect_ok and (ok or detail == "permission denied")
        ch.detail = detail
        passed += ch.ok
    return passed, len(checks), checks
