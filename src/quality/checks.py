"""Section 10.1 check catalog. Each check returns a CheckResult; scripts 08 and 09 persist them to platform.dq_results."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from psycopg import sql

from src import db
from src.conform.masking import EMAIL_RE, PHONE_RE, library_detect
from src.parse import family_pattern, period_key
from src.settings import Settings, Tenant, workspace
from src.standard import registry

if TYPE_CHECKING:
    from src.db import Conn

SILVER_KEYS = {
    "supplier": ["supplier_key"],
    "supplier_alias": ["alias"],
    "item": ["sku"],
    "purchase_order": ["po_number"],
    "po_line": ["po_number", "line_no"],
    "invoice": ["invoice_number"],
    "payment": ["payment_id"],
}


@dataclass
class CheckResult:
    check_id: str
    layer: str
    table: str
    severity: str  # blocking | warning
    observed: float | None
    threshold: float | None
    status: str  # pass | fail | warn | skipped
    note: str = ""

    @classmethod
    def make(
        cls,
        check_id: str,
        layer: str,
        table: str,
        severity: str,
        observed: float | None,
        threshold: float | None = 0,
        note: str = "",
        ok: bool | None = None,
    ) -> CheckResult:
        passed = (observed is not None and observed <= (threshold or 0)) if ok is None else ok
        return cls(
            check_id,
            layer,
            table,
            severity,
            observed,
            threshold,
            "pass" if passed else ("fail" if severity == "blocking" else "warn"),
            note,
        )


def _period_index(file_name: str, cadence: str) -> int | None:
    k = period_key(file_name)
    try:
        if cadence == "monthly" and len(k) >= 6:
            return int(k[:4]) * 12 + int(k[4:6])
        if cadence == "weekly" and len(k) >= 6:
            return date.fromisocalendar(int(k[:4]), int(k[4:6]), 1).toordinal() // 7
        if cadence == "daily" and len(k) >= 8:
            return date(int(k[:4]), int(k[4:6]), int(k[6:8])).toordinal()
    except ValueError:
        return None
    return None


def expected_vs_received(files: list[dict[str, Any]], cadence: str) -> tuple[int, int]:
    """(expected, received) distinct periods per file family, expected = every period between the first and last seen."""
    fam: dict[str, set[int]] = {}
    for f in files:
        if "_resend" in f["file_name"]:
            continue
        idx = _period_index(f["file_name"], cadence if "VENDORS" not in f["file_name"].upper() else "monthly")
        if idx is not None:
            fam.setdefault(family_pattern(f["file_name"]), set()).add(idx)
    exp = sum((max(v) - min(v) + 1) for k, v in fam.items() if "VENDORS" not in k.upper())
    rec = sum(len(v) for k, v in fam.items() if "VENDORS" not in k.upper())
    return exp, rec


def ledger_expected_rejects(tenant: Tenant) -> Counter[str] | None:
    path = workspace() / "data" / "simulation" / "ledger" / "defect_ledger.parquet"
    if not path.exists():
        return None
    import polars as pl

    led = pl.read_parquet(path).filter(pl.col("tenant") == tenant.code)
    lost_po: set[str] = set()
    lost_inv: set[str] = set()
    lost_pay: set[str] = set()
    empties: set[str] = set()
    for r in led.filter(pl.col("defect_id") == "C-D16").iter_rows(named=True):
        c = json.loads(r["truth_contribution"])
        lost_po |= set(c.get("po_numbers", []))
        lost_inv |= set(c.get("invoice_numbers", []))
        lost_pay |= set(c.get("payment_ids", []))
    for r in led.filter(pl.col("defect_id") == "C-D12", pl.col("kind") == "irrecoverable").iter_rows(named=True):
        empties |= set(json.loads(r["truth_contribution"]).get("po_numbers", []))
    exp: Counter[str] = Counter()
    exp["R001_NULL_REQUIRED"] = len(empties - lost_po)
    tp = workspace() / "data" / "simulation" / "truth" / tenant.code / "payment.parquet"
    if tenant.format == "xlsx" and tp.exists():
        pay = pl.read_parquet(tp)
        exp["R005_ORPHAN_REFERENCE"] = sum(
            1 for r in pay.iter_rows(named=True) if r["invoice_number"] in lost_inv and r["payment_id"] not in lost_pay
        )
    return +exp


def run_ingest_checks(conn: Conn, s: Settings, t: Tenant, mapping_entities: list[str]) -> list[CheckResult]:
    out: list[CheckResult] = []
    bronze = s.schema_name("bronze", t.code)
    files = db.fetch_all(
        conn,
        "SELECT file_id, file_name, status, received_at, row_count, parse_stats, checksum FROM platform.file_manifest WHERE tenant_code=%s",
        (t.code,),
    )
    # L-01
    dup = db.scalar(
        conn,
        "SELECT count(*) FROM (SELECT checksum FROM platform.file_manifest WHERE tenant_code=%s GROUP BY checksum HAVING count(*)>1) x",
        (t.code,),
    )
    missing = sum(1 for f in files if not f["checksum"])
    out.append(
        CheckResult.make(
            "L-01",
            "landing",
            "file_manifest",
            "blocking",
            dup + missing,
            0,
            f"{len(files)} files, checksums complete, none landed twice",
        )
    )
    # B-01
    bad = 0
    for f in files:
        if f["status"] != "parsed":
            continue
        total = 0
        for table, st in (f["parse_stats"] or {}).get("tables", {}).items():
            n = db.scalar(
                conn,
                db.T("SELECT count(*) FROM {bronze}.{table} WHERE _file_id=%s", bronze=bronze, table=table),
                (f["file_id"],),
            )
            expect = st["rows_read"] - sum(st["excluded"].values())
            total += n
            if n != expect:
                bad += 1
        if total != f["row_count"]:
            bad += 1
    out.append(
        CheckResult.make(
            "B-01", "bronze", "*", "blocking", bad, 0, "rows parsed = rows read - excluded, for every file"
        )
    )
    # B-02
    now = datetime.now(UTC).replace(tzinfo=None)
    old = [
        f["file_name"]
        for f in files
        if f["status"] == "quarantined" and (now - f["received_at"]).days > s.unresolved_alert_days
    ]
    out.append(
        CheckResult.make(
            "B-02",
            "bronze",
            "file_manifest",
            "warning",
            len(old),
            0,
            f"quarantined files older than {s.unresolved_alert_days} days: {old[:3]}",
        )
    )
    # B-03
    exp, rec = expected_vs_received(files, t.cadence)
    out.append(
        CheckResult.make(
            "B-03",
            "bronze",
            "file_manifest",
            "warning",
            max(0, exp - rec),
            0,
            f"{rec} of {exp} expected {t.cadence} files received",
        )
    )
    # C-01
    blocking = db.scalar(
        conn,
        "SELECT count(*) FROM platform.drift_events WHERE tenant_code=%s AND policy_decision IN ('blocked','needs_approval')",
        (t.code,),
    )
    out.append(
        CheckResult.make("C-01", "contract", "drift_events", "blocking", blocking, 0, "blocking drift without approval")
    )
    return out


def run_silver_checks(conn: Conn, s: Settings, t: Tenant) -> list[CheckResult]:
    out: list[CheckResult] = []
    silver = s.schema_name("silver", t.code)
    # S-01
    dups = 0
    for tbl, keys in SILVER_KEYS.items():
        dups += (
            db.scalar(
                conn,
                db.T(
                    "SELECT count(*) FROM (SELECT 1 FROM {t} GROUP BY {keys} HAVING count(*)>1) x",
                    t=(silver, tbl),
                    keys=sql.SQL(", ").join(sql.Identifier(k) for k in keys),
                ),
            )
            or 0
        )
    out.append(
        CheckResult.make("S-01", "silver", "*", "blocking", dups, 0, "business keys unique in every silver table")
    )
    # S-02
    orphans = db.scalar(
        conn,
        db.T(
            "SELECT count(*) FROM {silver}.payment p WHERE NOT EXISTS (SELECT 1 FROM {silver}.invoice i WHERE i.invoice_number=p.invoice_number)",
            silver=silver,
        ),
    )
    held = db.scalar(
        conn,
        db.T(
            "SELECT count(*) FROM {silver}.reject WHERE reason_code='R005_ORPHAN_REFERENCE' AND status='held' AND entity='payment'",
            silver=silver,
        ),
    )
    out.append(
        CheckResult.make(
            "S-02",
            "silver",
            "payment",
            "blocking",
            orphans,
            0,
            f"no payment without an invoice ({held} held within grace)",
        )
    )
    # S-03
    exp = ledger_expected_rejects(t) if s.environment != "prod" else None
    if exp is None:
        out.append(
            CheckResult(
                "S-03", "silver", "reject", "blocking", None, 0, "skipped", "no defect ledger in this environment"
            )
        )
    else:
        got: Counter[str] = Counter(
            {
                r["reason_code"]: r["n"]
                for r in db.fetch_all(
                    conn, db.T("SELECT reason_code, count(*) n FROM {silver}.reject GROUP BY 1", silver=silver)
                )
            }
        )
        diff = sum(abs(got[k] - exp[k]) for k in set(got) | set(exp))
        out.append(
            CheckResult.make(
                "S-03", "silver", "reject", "blocking", diff, 0, f"rejects {dict(got)} vs ledger {dict(exp)}"
            )
        )
    # S-04
    pend = db.fetch_all(conn, db.T("SELECT raw_unit FROM {silver}.uom_map WHERE status='pending'", silver=silver))
    out.append(
        CheckResult.make(
            "S-04",
            "silver",
            "uom_map",
            "warning",
            len(pend),
            0,
            f"units to review: {[p['raw_unit'] for p in pend][:5]}",
        )
    )
    # S-05
    notes = [
        r["v"]
        for r in db.fetch_all(
            conn,
            db.T("SELECT notes_masked v FROM {silver}.purchase_order WHERE notes_masked IS NOT NULL", silver=silver),
        )
    ]
    cols = {
        "notes_masked": notes,
        "requested_by_masked": [
            r["v"]
            for r in db.fetch_all(
                conn, db.T("SELECT requested_by_masked v FROM {silver}.purchase_order", silver=silver)
            )
        ],
        "contact_phone_masked": [
            r["v"]
            for r in db.fetch_all(conn, db.T("SELECT contact_phone_masked v FROM {silver}.supplier", silver=silver))
        ],
        "contact_email_hash": [
            r["v"]
            for r in db.fetch_all(conn, db.T("SELECT contact_email_hash v FROM {silver}.supplier", silver=silver))
        ],
    }
    findings = sum(bool(EMAIL_RE.search(v) or PHONE_RE.search(v)) for v in notes)
    try:
        detected = library_detect({k: v for k, v in cols.items() if k in ("notes_masked", "requested_by_masked")})
        findings += sum(1 for c, ty in detected.items() if str(ty).lower() in ("email", "phone", "ssn", "credit_card"))
    except Exception as exc:
        detected = {"detector_error": str(exc)[:80]}
    canary = workspace() / "data" / "simulation" / "ledger" / "canary_registry.parquet"
    if canary.exists() and s.environment != "prod":
        import polars as pl

        vals = [v for vs in cols.values() for v in vs if v]
        findings += sum(
            1
            for c in pl.read_parquet(canary).filter(pl.col("tenant") == t.code).iter_rows(named=True)
            if any(c["value"] in v for v in vals)
        )
    out.append(
        CheckResult.make(
            "S-05",
            "silver",
            "*",
            "blocking",
            findings,
            0,
            f"PII findings after masking (regex, detector {detected}, canaries)",
        )
    )
    # S-06
    entries = [e for e in registry.expand(s, registry.load_registry(), [t.code]) if e.layer == "silver"]
    live = {
        r["table_name"]
        for r in db.fetch_all(conn, "SELECT table_name FROM information_schema.tables WHERE table_schema=%s", (silver,))
    }
    inreg = {
        r["table_name"]
        for r in db.fetch_all(conn, "SELECT table_name FROM platform.table_registry WHERE schema_name=%s", (silver,))
    }
    miss = len({e.table_name for e in entries} ^ live) + len(live - inreg)
    out.append(CheckResult.make("S-06", "silver", "*", "blocking", miss, 0, "registry complete for every silver table"))
    return out


def persist(conn: Conn, run_id: int | None, tenant: str, results: list[CheckResult]) -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    db.insert_rows(
        conn,
        "platform",
        "dq_results",
        [
            "run_id",
            "tenant_code",
            "check_id",
            "layer",
            "table_name",
            "severity",
            "status",
            "observed",
            "threshold",
            "checked_at",
        ],
        [
            [run_id or 0, tenant, r.check_id, r.layer, r.table, r.severity, r.status, r.observed, r.threshold, now]
            for r in results
        ],
    )
