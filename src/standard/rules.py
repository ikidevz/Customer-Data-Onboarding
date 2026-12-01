"""The ten lint rules (video chapter: ten mistakes). Pure functions over a Snapshot so negative fixtures can seed violations."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.standard.registry import RegEntry


@dataclass
class Snapshot:
    environment: str
    database: str
    schemas: set[str]
    tables: dict[str, set[str]]  # schema -> table names (views excluded)
    views: list[tuple[str, str, set[str]]]  # (schema, view, schemas of the relations it reads)
    registry: list[RegEntry]  # expanded for the enabled tenants
    all_tenants: list[str]
    enabled: list[str]
    lineage: list[tuple[str, list[str]]]  # (output table, input tables)
    privilege_failures: list[str]
    reader_roles_with_silver_or_bronze: list[tuple[str, str]]  # (role, schema)
    cs_roles_with_bronze: list[tuple[str, str]]
    masking_keys: set[str]
    bronze_rows_past_retention: dict[str, int]  # bronze table -> conformed rows older than the window
    unresolved_files: list[tuple[str, int]]  # (file, age in days) quarantined/blocked past the alert window
    mappings: list[tuple[str, int, str | None]] = field(default_factory=list)  # (tenant, version, adr)
    naming: dict[str, str] = field(default_factory=dict)
    table_pattern_keys: set[tuple[str, str]] = field(default_factory=set)


@dataclass
class RuleResult:
    rule_id: str
    title: str
    violations: list[str]

    @property
    def ok(self) -> bool:
        return not self.violations


def _bronze_ok(schema: str, tenants: list[str]) -> bool:
    return schema.startswith("bronze_") and schema[len("bronze_") :] in tenants


def m1(sn: Snapshot) -> RuleResult:
    v = [
        f"bronze {e.schema_name}.{e.table_name} has no retention_days"
        for e in sn.registry
        if e.layer == "bronze" and not e.retention_days
    ]
    v += [
        f"conformed bronze rows kept past retention in {t}: {n}" for t, n in sn.bronze_rows_past_retention.items() if n
    ]
    v += [f"file {f} unresolved for {age} days" for f, age in sn.unresolved_files]
    return RuleResult("M1", "Bronze is not permanent unresolved storage", v)


def m2(sn: Snapshot) -> RuleResult:
    return RuleResult(
        "M2",
        "Bronze is organised by source system",
        [
            f"bronze schema {s} has no source tenant"
            for s in sorted(sn.schemas)
            if s.startswith("bronze") and not _bronze_ok(s, sn.all_tenants)
        ],
    )


def m3(sn: Snapshot) -> RuleResult:
    v = []
    for layer in ("silver", "gold"):
        for s in sn.schemas:
            if s.startswith(layer + "_"):
                for tbl in sn.tables.get(s, ()):
                    if tbl.endswith("_raw") or any(t in tbl for t in sn.all_tenants):
                        v.append(f"{s}.{tbl} is named after a source or customer")
    v += [
        f"gold table {out} reads bronze ({next(i for i in ins if i.startswith('bronze'))})"
        for out, ins in sn.lineage
        if out.startswith("gold_") and any(i.startswith("bronze") for i in ins)
    ]
    return RuleResult("M3", "No source-system thinking in silver and gold", v)


def m4(sn: Snapshot) -> RuleResult:
    v = []
    for s in sn.schemas:
        if s.startswith("silver_"):
            v += [
                f"{s}.{t} looks like a mart, not a silver entity"
                for t in sn.tables.get(s, ())
                if re.match(r"(agg|fct|dim)_", t)
            ]
    v += [
        f"{e.schema_name}.{e.table_name} has silver kind {e.kind!r}"
        for e in sn.registry
        if e.layer == "silver" and e.kind not in ("entity", "history", "reference", "reject")
    ]
    return RuleResult("M4", "Silver is not a dumping ground for transformations", v)


def m5(sn: Snapshot) -> RuleResult:
    v = []
    for e in sn.registry:
        if e.layer == "gold":
            if e.certification != "certified":
                v.append(f"{e.schema_name}.{e.table_name} is {e.certification!r}, not certified")
            elif not (
                e.grain
                and e.owner_role
                and e.steward
                and e.description
                and not e.contains_pii
                and e.consumers
                and e.how_to_use
                and e.freshness_sla_hours
                and not e.caveats
            ):
                v.append(f"{e.schema_name}.{e.table_name} fails the certification checklist (6.5)")
    return RuleResult("M5", "Every gold table is certified", v)


def m6(sn: Snapshot) -> RuleResult:
    v = list(sn.privilege_failures)
    v += [f"{r} has access to {s}" for r, s in sn.reader_roles_with_silver_or_bronze]
    v += [f"customer success has bronze access ({s})" for _, s in sn.cs_roles_with_bronze]
    return RuleResult("M6", "Real privileges protect the raw layers", v)


def m7(sn: Snapshot) -> RuleResult:
    ok = re.compile(r"^(bronze|silver|gold)_([a-z0-9]+)$")
    v = []
    for s in sorted(sn.schemas):
        if s == "platform" or s.startswith("sandbox_"):
            continue
        m = ok.match(s)
        if not m or m.group(2) not in sn.all_tenants:
            v.append(f"schema {s} does not follow <layer>_<tenant>")
    if sn.database != f"onboarding_{sn.environment}":
        v.append(f"database {sn.database} is not onboarding_{sn.environment}")
    return RuleResult("M7", "One naming convention: layer first, environment is the database", v)


def m8(sn: Snapshot) -> RuleResult:
    v = [
        f"{e.schema_name}.{e.table_name} has no owner or steward"
        for e in sn.registry
        if not (e.owner_role and e.steward)
    ]
    expected = {(e.schema_name, e.table_name) for e in sn.registry}
    live = {
        (s, t)
        for s, ts in sn.tables.items()
        for t in ts
        if s == "platform" or s.split("_", 1)[0] in ("bronze", "silver", "gold")
        if s == "platform" or s.split("_", 1)[-1] in sn.enabled
    }
    v += [f"{s}.{t} exists but is not in the registry" for s, t in sorted(live - expected)]
    v += [f"{s}.{t} is in the registry but does not exist" for s, t in sorted(expected - live)]
    return RuleResult("M8", "Every table has an owner and the registry matches reality", v)


def m9(sn: Snapshot) -> RuleResult:
    v = []
    for e in sn.registry:
        for col in e.pii_columns:
            base = re.sub(r"_(masked|hash)$", "", col)
            if not any(
                k == f"{e.table_name}.{base}" or k.startswith(f"{e.table_name}.{base}_") for k in sn.masking_keys
            ):
                v.append(f"PII column {e.table_name}.{col} has no masking entry")
    produced = {out for out, _ in sn.lineage}
    for e in sn.registry:
        if e.layer in ("silver", "gold") and f"{e.schema_name}.{e.table_name}" not in produced:
            v.append(f"{e.schema_name}.{e.table_name} has no lineage row")
    v += [f"mapping {t} v{ver} has no ADR reference" for t, ver, adr in sn.mappings if ver > 1 and not adr]
    return RuleResult("M9", "Governance exists before data lands", v)


def m10(sn: Snapshot) -> RuleResult:
    v = []
    for schema, view, reads in sn.views:
        semantic = schema.startswith(("semantic", "platinum")) or view.startswith(("semantic_", "platinum_"))
        if semantic and any(r.startswith(("silver_", "bronze_")) for r in reads):
            v.append(
                f"semantic object {schema}.{view} reads {sorted(r for r in reads if r.startswith(('silver_', 'bronze_')))}"
            )
    return RuleResult("M10", "Semantic and AI-ready outputs read certified gold only", v)


RULES = [m1, m2, m3, m4, m5, m6, m7, m8, m9, m10]


def run_rules(sn: Snapshot) -> list[RuleResult]:
    return [r(sn) for r in RULES]
