"""Shared simulation helpers: data folders, seeded streams, per-tenant specs, timeline arithmetic."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING

from src.settings import workspace

if TYPE_CHECKING:
    from pathlib import Path


def sim_dir(kind: str) -> Path:
    """`truth`, `rendered` or `ledger` under data/simulation/ (gitignored runtime data)."""
    return workspace() / "data" / "simulation" / kind


STATUS_SOURCE = {  # canonical -> source vocabulary (section 7.7, inverted)
    "buildright": {"draft": "For Approval", "approved": "Approved", "received": "Delivered", "cancelled": "Cancelled"},
    "fiestafoods": {"approved": "A", "partially_received": "P", "received": "R", "cancelled": "X"},
    "northfield": {"draft": "pending", "approved": "approved", "received": "fulfilled", "cancelled": "cancelled"},
}


@dataclass(frozen=True)
class TenantSpec:
    code: str
    prefix: str
    flavor: str
    cadence: str  # monthly | weekly | daily
    pii_in_po: bool = True


SPECS = {
    "buildright": TenantSpec("buildright", "BR", "construction_material", "monthly"),
    "fiestafoods": TenantSpec("fiestafoods", "FF", "ingredient", "weekly"),
    "northfield": TenantSpec("northfield", "NF", "office_supply", "daily"),
}


def rng(seed: int, tenant: str, entity: str) -> random.Random:
    """One stream per (seed, tenant, entity) so one tenant regenerates alone."""
    return random.Random(f"{seed}:{tenant}:{entity}")


def timeline(tenant: str, scale: dict[str, int]) -> tuple[date, date, int]:
    """(start, end, number_of_files). T1 months / T2 weeks / T3 days."""
    if tenant == "buildright":
        start = date(2026, 1, 1)
        n = scale["months"]
        y, m = 2026 + (n // 12), (n % 12) + 1
        end = date(y, m, 1) - timedelta(days=1)
        return start, end, n
    start = date(2026, 1, 5)
    if tenant == "fiestafoods":
        n = scale["weeks"]
        return start, start + timedelta(days=7 * n - 1), n
    n = scale["days"]
    return start, start + timedelta(days=n - 1), n


def period_index(tenant: str, d: date, start: date) -> int:
    if tenant == "buildright":
        return (d.year - start.year) * 12 + d.month - start.month
    if tenant == "fiestafoods":
        return (d - start).days // 7
    return (d - start).days


def period_start(tenant: str, idx: int, start: date) -> date:
    if tenant == "buildright":
        m = start.month - 1 + idx
        return date(start.year + m // 12, m % 12 + 1, 1)
    if tenant == "fiestafoods":
        return start + timedelta(days=7 * idx)
    return start + timedelta(days=idx)
