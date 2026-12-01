"""The oracle: compare silver with the truth and the defect ledger (blueprint section 10.2)."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import combinations
from typing import Any

import polars as pl

from src import db
from src.conform.masking import EMAIL_RE, PHONE_RE
from src.console import echo
from src.settings import Settings, Tenant, workspace
from src.simulation.commands import load_truth
from src.simulation.common import sim_dir

TOL = Decimal("0.01")


def reconcile(s: Settings, t: Tenant) -> dict[str, Any]:
    truth = load_truth(t.code)
    ledger = pl.read_parquet(sim_dir("ledger") / "defect_ledger.parquet").filter(pl.col("tenant") == t.code)
    canaries = pl.read_parquet(sim_dir("ledger") / "canary_registry.parquet").filter(pl.col("tenant") == t.code)
    silver = s.schema_name("silver", t.code)
    res: dict[str, Any] = {"tenant": t.code, "metrics": {}, "passed": True}

    def metric(name: str, value: Any, target: Any, ok: bool, note: str = "") -> None:
        res["metrics"][name] = {"value": value, "target": target, "ok": ok, "note": note}
        res["passed"] &= ok

    lost: dict[str, set[str]] = {"po_numbers": set(), "invoice_numbers": set(), "payment_ids": set()}
    quarantine_expected: dict[str, str] = {}
    for r in ledger.filter(pl.col("defect_id") == "C-D16").iter_rows(named=True):
        contrib = json.loads(r["truth_contribution"])
        for k in lost:
            lost[k] |= set(contrib.get(k, []))
        quarantine_expected[r["file_name"]] = r["expected_outcome"].split(":", 1)[1]
    d12 = [
        json.loads(r["truth_contribution"])
        for r in ledger.filter(pl.col("defect_id") == "C-D12", pl.col("kind") == "irrecoverable").iter_rows(named=True)
    ]
    empty_pos = {p for c in d12 for p in c.get("po_numbers", [])}

    with db.engineer(s) as conn:

        def q(query: db.Query, *params: Any) -> list[db.Row]:
            return db.fetch_all(conn, query, params)

        po_s = {r["po_number"]: r for r in q(db.T("SELECT * FROM {silver}.purchase_order", silver=silver))}
        ln_s = {(r["po_number"], r["line_no"]): r for r in q(db.T("SELECT * FROM {silver}.po_line", silver=silver))}
        inv_s = {r["invoice_number"]: r for r in q(db.T("SELECT * FROM {silver}.invoice", silver=silver))}
        pay_s = q(db.T("SELECT * FROM {silver}.payment", silver=silver))
        alias = q(db.T("SELECT alias, supplier_key FROM {silver}.supplier_alias", silver=silver))
        rejects = Counter(r["reason_code"] for r in q(db.T("SELECT reason_code FROM {silver}.reject", silver=silver)))
        quar = {
            r["file_name"]: r["quarantine_reason"]
            for r in q(
                "SELECT file_name, quarantine_reason FROM platform.file_manifest WHERE tenant_code=%s AND status='quarantined'",
                t.code,
            )
        }
        drift = q(
            "SELECT m.file_name, d.kind, d.policy_decision FROM platform.drift_events d JOIN platform.file_manifest m USING (file_id) WHERE d.tenant_code=%s",
            t.code,
        )
        texts = q(
            db.T("SELECT requested_by_masked AS a, notes_masked AS b FROM {silver}.purchase_order", silver=silver)
        )
        sup_txt = q(
            db.T(
                "SELECT canonical_name AS a, contact_name_masked AS b, contact_email_hash AS c, contact_phone_masked AS d, tax_id_hash AS e FROM {silver}.supplier",
                silver=silver,
            )
        )
        amb = db.scalar(
            conn,
            "SELECT coalesce(sum((value)::numeric),0) FROM platform.run_ledger l, jsonb_each_text(l.counts) WHERE l.script='07_conform_to_silver' AND l.tenant_code=%s AND key LIKE 'ambiguous_dates:%%' AND l.run_id=(SELECT max(run_id) FROM platform.run_ledger WHERE script='07_conform_to_silver' AND tenant_code=%s)",
            (t.code, t.code),
        )

    # 1. quarantine matches the ledger exactly
    metric(
        "quarantined files match ledger",
        sorted(quar),
        sorted(quarantine_expected),
        set(quar) == set(quarantine_expected),
        "reasons: " + ", ".join(f"{k}:{quar.get(k)}~{v}" for k, v in quarantine_expected.items()),
    )

    # 2. row recovery
    tp = truth["purchase_order"]
    tl = truth["po_line"]
    ti = truth["invoice"]
    tpay = truth["payment"]
    exp_pos = set(tp["po_number"]) - lost["po_numbers"] - empty_pos
    exp_lines = {(r["po_number"], r["line_no"]) for r in tl.iter_rows(named=True) if r["po_number"] in exp_pos}
    exp_inv = set(ti["invoice_number"]) - lost["invoice_numbers"]
    exp_pay = {
        r["payment_id"]
        for r in tpay.iter_rows(named=True)
        if r["payment_id"] not in lost["payment_ids"] and r["invoice_number"] in exp_inv
    }

    def rec(name: str, expected: set[Any], got: set[Any]) -> None:
        rate = len(expected & got) / max(1, len(expected))
        metric(
            f"row recovery: {name}",
            round(rate, 4),
            ">= 0.995",
            rate >= 0.995,
            f"{len(expected & got)}/{len(expected)}; extras {len(got - expected)}",
        )

    rec("purchase_order", exp_pos, set(po_s))
    rec("po_line", exp_lines, set(ln_s))
    rec("invoice", exp_inv, set(inv_s))
    got_pay_inv = {r["invoice_number"] for r in pay_s}
    exp_pay_inv = {r["invoice_number"] for r in tpay.iter_rows(named=True) if r["payment_id"] in exp_pay}
    rec("payment (by invoice)", exp_pay_inv, got_pay_inv)

    # 3. amounts
    bad = 0
    n = 0
    for r in tl.iter_rows(named=True):
        s_r = ln_s.get((r["po_number"], r["line_no"]))
        if s_r:
            n += 1
            bad += abs(s_r["line_amount"] - Decimal(str(r["line_amount"]))) > TOL
    for r in ti.iter_rows(named=True):
        s_r = inv_s.get(r["invoice_number"])
        if s_r:
            n += 3
            bad += sum(abs(s_r[k] - Decimal(str(r[k]))) > TOL for k in ("net_amount", "tax_amount", "gross_amount"))
    paid_s: dict[str, Decimal] = defaultdict(Decimal)
    for r in pay_s:
        paid_s[r["invoice_number"]] += r["amount"]
    paid_t: dict[str, Decimal] = defaultdict(Decimal)
    for r in tpay.iter_rows(named=True):
        paid_t[r["invoice_number"]] += Decimal(str(r["amount"]))
    for inv, amt in paid_s.items():
        n += 1
        bad += abs(amt - paid_t.get(inv, Decimal(-1))) > TOL
    metric("amount reconciliation: values outside 0.01", bad, 0, bad == 0, f"{n} values compared")

    # 4. dates
    d_bad = d_n = 0
    for r in tp.iter_rows(named=True):
        if r["po_number"] in po_s:
            d_n += 1
            d_bad += po_s[r["po_number"]]["ordered_on"] != r["ordered_on"]
    for r in ti.iter_rows(named=True):
        if r["invoice_number"] in inv_s:
            d_n += 1
            d_bad += inv_s[r["invoice_number"]]["invoice_date"] != r["invoice_date"]
    acc = 1 - d_bad / max(1, d_n)
    metric(
        "date accuracy",
        round(acc, 4),
        ">= 0.995 (ambiguous rows reported separately)",
        acc >= 0.995 or d_bad <= amb,
        f"{d_bad} wrong of {d_n}; ambiguous rows flagged in the run: {int(amb)}",
    )

    # 5. supplier matching
    var = {r["variant"]: r["supplier_id"] for r in truth["supplier_variant"].iter_rows(named=True)}
    by_key: dict[int, list[str]] = defaultdict(list)
    for r in alias:
        if r["alias"] in var:
            by_key[r["supplier_key"]].append(r["alias"])
    made = [(a, b) for v in by_key.values() for a, b in combinations(sorted(v), 2)]
    ok_pairs = sum(var[a] == var[b] for a, b in made)
    truth_groups: dict[str, list[str]] = defaultdict(list)
    for a in {x for v in by_key.values() for x in v}:
        truth_groups[var[a]].append(a)
    truth_pairs = sum(len(list(combinations(v, 2))) for v in truth_groups.values())
    prec = ok_pairs / max(1, len(made)) if made else 1.0
    recall = ok_pairs / max(1, truth_pairs) if truth_pairs else 1.0
    metric(
        "supplier match precision",
        round(prec, 4),
        ">= 0.99",
        prec >= 0.99,
        f"{ok_pairs}/{len(made)} merged pairs correct",
    )
    metric(
        "supplier match recall",
        round(recall, 4),
        ">= 0.95",
        recall >= 0.95,
        f"{ok_pairs}/{truth_pairs} truth pairs found",
    )
    metric(
        "suppliers: silver vs truth",
        len(by_key),
        truth["supplier"].height,
        abs(len(by_key) - truth["supplier"].height) <= max(2, round(0.1 * truth["supplier"].height)),
        "identities after matching",
    )

    # 6. drift detection
    exp_files = {
        r["file_name"]
        for r in ledger.filter(pl.col("defect_id") == "C-D05").iter_rows(named=True)
        if r["expected_outcome"].startswith("drift:rename_candidate") and r["file_name"] not in quarantine_expected
    }
    got_files = {r["file_name"] for r in drift if r["kind"] == "rename_candidate"}
    dr = len(exp_files & got_files) / max(1, len(exp_files))
    metric(
        "drift detection recall (renames)",
        round(dr, 3),
        "1.0",
        dr == 1.0,
        f"{len(exp_files & got_files)}/{len(exp_files)} files; unexpected: {sorted(got_files - exp_files)[:3]}",
    )

    # 7. rejects explained by the ledger
    lost_inv_pay = [
        r
        for r in tpay.iter_rows(named=True)
        if r["invoice_number"] in lost["invoice_numbers"] and r["payment_id"] not in lost["payment_ids"]
    ]
    exp_r: Counter[str] = Counter()
    exp_r["R001_NULL_REQUIRED"] = len(empty_pos - lost["po_numbers"])
    if t.format == "xlsx":
        exp_r["R005_ORPHAN_REFERENCE"] = len(lost_inv_pay)
    metric(
        "rejects explained by ledger", dict(rejects), dict(exp_r), dict(+rejects) == dict(+exp_r), "reason code counts"
    )

    # 8. privacy
    values = [v for r in texts + sup_txt for v in r.values() if v]
    found = [c["canary_id"] for c in canaries.iter_rows(named=True) if any(c["value"] in v for v in values)]
    pii_left = sum(bool(EMAIL_RE.search(v) or PHONE_RE.search(v)) for r in texts for v in (r["b"],) if v)
    metric("canaries found downstream", len(found), 0, not found, f"{canaries.height} planted")
    metric("PII patterns left in masked notes", pii_left, 0, pii_left == 0)
    return res


def run_reconcile(s: Settings) -> int:
    """Print the oracle report; returns 1 when any target is missed."""
    code = 0
    (workspace() / "data" / "reports").mkdir(parents=True, exist_ok=True)
    for t in s.enabled_tenants():
        r = reconcile(s, t)
        (workspace() / "data" / "reports" / f"reconcile_{t.code}.json").write_text(json.dumps(r, indent=2, default=str))
        echo(f"\n== {t.code}: {'PASS' if r['passed'] else 'FAIL'}")
        for k, m in r["metrics"].items():
            echo(f"  [{'ok' if m['ok'] else 'XX'}] {k}: {m['value']} (target {m['target']}) {m['note']}")
        code |= 0 if r["passed"] else 1
    return code
