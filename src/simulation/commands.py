"""Simulation commands: truth -> clean native export -> defects -> delivery to incoming/."""

from __future__ import annotations

import json
import os
import shutil
import time
from typing import TYPE_CHECKING

import polars as pl

from src.settings import Settings, workspace
from src.simulation.common import sim_dir, timeline
from src.simulation.defects import DefectPlan
from src.simulation.render import RenderedFile, render_all
from src.simulation.truth import make_truth

if TYPE_CHECKING:
    from pathlib import Path


def load_truth(tenant: str) -> dict[str, pl.DataFrame]:
    d = sim_dir("truth") / tenant
    if not d.exists():
        raise SystemExit(f"no truth for {tenant}: run `python3 onboard.py simulate truth` first")
    return {p.stem: pl.read_parquet(p) for p in d.glob("*.parquet")}


def make_truth_files(s: Settings) -> list[str]:
    """Generate the clean truth tables per tenant (Parquet)."""
    messages: list[str] = []
    for t in s.enabled_tenants():
        tables = make_truth(t.code, s.seed, s.scale)
        out = sim_dir("truth") / t.code
        out.mkdir(parents=True, exist_ok=True)
        for name, df in tables.items():
            df.write_parquet(out / f"{name}.parquet")
        start, end, n = timeline(t.code, s.scale)
        (out / "meta.json").write_text(
            json.dumps({"start": str(start), "end": str(end), "files": n, "seed": s.seed, "scale": s.scale_profile})
        )
        messages.append(f"[simulate truth] {t.code}: " + ", ".join(f"{k}={v.height}" for k, v in tables.items()))
    return messages


def render_clean(s: Settings) -> list[str]:
    """Render each tenant's native files from truth with no defect noise."""
    messages: list[str] = []
    for t in s.enabled_tenants():
        truth = load_truth(t.code)
        files = render_all(t.code, truth, DefectPlan(t.code, s.seed, False, truth), s.scale, s.seed)
        out = sim_dir("rendered") / t.code
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        for f in files:
            (out / f.name).write_bytes(f.data)
        messages.append(
            f"[simulate render] {t.code}: rendered {len(files)} clean native files to {out.relative_to(workspace())}"
        )
    return messages


LEDGER_SCHEMA = {
    "ledger_id": pl.Int64,
    "defect_id": pl.Utf8,
    "tenant": pl.Utf8,
    "file_name": pl.Utf8,
    "row_ref": pl.Utf8,
    "kind": pl.Utf8,
    "truth_contribution": pl.Utf8,
    "expected_outcome": pl.Utf8,
}
CANARY_SCHEMA = {"canary_id": pl.Utf8, "kind": pl.Utf8, "value": pl.Utf8, "tenant": pl.Utf8, "ref": pl.Utf8}


def _corrupt(f: RenderedFile, mode: str) -> tuple[bytes, str]:
    if mode == "zero":
        return b"", "empty_file"
    cut = max(10, int(len(f.data) * 0.6))
    while cut > 1 and f.data[cut - 1 : cut] in (b"\n", b"\r"):
        cut -= 1
    if mode == "corrupt" and f.kind == "workbook":
        return f.data[: len(f.data) // 3] + b"\x00" * 64, "corrupt_archive"
    return f.data[:cut], "truncated"


def _merge(path: Path, new: pl.DataFrame, tenant: str) -> None:
    sim_dir("ledger").mkdir(parents=True, exist_ok=True)
    if path.exists():
        old = pl.read_parquet(path).filter(pl.col("tenant") != tenant)
        new = pl.concat([old, new]) if old.height else new
    new.write_parquet(path)


def inject_defects(s: Settings) -> list[str]:
    """Apply the defect catalog, write the ledger and canaries, deliver files to incoming/ in arrival order."""
    messages: list[str] = []
    for t in s.enabled_tenants():
        truth = load_truth(t.code)
        plan = DefectPlan(t.code, s.seed, s.inject_defects_on, truth)
        files = render_all(t.code, truth, plan, s.scale, s.seed)
        delivery: list[tuple[float, int, RenderedFile]] = []

        # ---- C-D16: truncated, empty or corrupt files (1% with a floor of one for csv/ndjson tenants) ----
        eligible = [
            f
            for f in files
            if f.kind in ("po", "invoice", "workbook", "ndjson")
            and f.keys.get("po_numbers", f.keys.get("invoice_numbers"))
            and not (f.kind == "ndjson" and f.period == 0)
        ]
        chosen = {f.name for f in eligible if plan.enabled and plan.pick(f.name, "corrupt").random() < 0.01}
        if plan.enabled and not chosen and t.format != "xlsx" and eligible:
            chosen.add(plan.pick("floor", "corruptfile").choice(eligible).name)
        # ---- C-D09 (csv): 5% of weekly files re-sent in full, floor one ----
        resend = {
            f.name
            for f in files
            if f.kind in ("po", "invoice")
            and f.name not in chosen
            and plan.enabled
            and plan.pick(f.name, "resend").random() < 0.05
        }
        if plan.enabled and t.format == "csv" and not resend:
            pool = [f for f in files if f.kind in ("po", "invoice") and f.name not in chosen]
            if pool:
                resend.add(plan.pick("floor", "resendfile").choice(pool).name)

        for idx, f in enumerate(files):
            data = f.data
            if f.name in chosen:
                mode = plan.pick(f.name, "corruptmode").choices(["zero", "truncated", "corrupt"], weights=[30, 40, 30])[
                    0
                ]
                data, reason = _corrupt(f, mode)
                plan.log("C-D16", f.name, "file", "irrecoverable", f.keys, f"quarantine:{reason}")
            late = plan.enabled and len(files) >= 5 and plan.pick(f.name, "late").random() < 0.05
            delay = plan.pick(f.name, "latedays").randint(1, 3) if late else 0
            if late:
                plan.log(
                    "C-D17",
                    f.name,
                    "file",
                    "recoverable",
                    {"cycles_late": delay},
                    "final state independent of arrival order",
                )
            delivery.append(
                (f.period + delay + idx * 1e-6, idx, RenderedFile(f.name, data, f.period, f.kind, f.keys, f.meta))
            )
            if f.name in resend:
                stem, ext = f.name.rsplit(".", 1)
                plan.log(
                    "C-D09",
                    f"{stem}_resend.{ext}",
                    "file",
                    "removable",
                    {"duplicate_of": f.name},
                    "duplicate_by_checksum",
                )
                delivery.append(
                    (
                        f.period + 1 + idx * 1e-6 + 5e-7,
                        idx,
                        RenderedFile(f"{stem}_resend.{ext}", data, f.period + 1, f.kind, {}, f.meta),
                    )
                )
        delivery.sort(key=lambda x: (x[0], x[1]))

        # files arrive 'just now' in delivery order, one minute apart (so quarantine ageing starts today)
        base_epoch = time.time() - (len(delivery) + 1) * 60
        inbox = t.incoming_path
        shutil.rmtree(inbox, ignore_errors=True)
        inbox.mkdir(parents=True, exist_ok=True)
        for pos, (_, _, f) in enumerate(delivery):
            p = inbox / f.name
            p.write_bytes(f.data)
            ts = base_epoch + pos * 60
            os.utime(p, (ts, ts))

        led = pl.DataFrame(plan.ledger, schema=LEDGER_SCHEMA) if plan.ledger else pl.DataFrame(schema=LEDGER_SCHEMA)
        can = pl.DataFrame(plan.canaries, schema=CANARY_SCHEMA) if plan.canaries else pl.DataFrame(schema=CANARY_SCHEMA)
        _merge(sim_dir("ledger") / "defect_ledger.parquet", led, t.code)
        _merge(sim_dir("ledger") / "canary_registry.parquet", can, t.code)
        n_bad = len(chosen)
        messages.append(
            f"[simulate inject] {t.code}: delivered {len(delivery)} files to {t.incoming_folder} ({n_bad} corrupted, {len(resend)} re-sent); "
            f"{led.height} ledger rows, {can.height} canaries; defects {'ON' if plan.enabled else 'OFF'}"
        )
    return messages
