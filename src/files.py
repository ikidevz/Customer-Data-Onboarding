from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from src.parse import family_pattern, period_key

if TYPE_CHECKING:
    from pathlib import Path

    from src.settings import Settings, Tenant


def incoming_files(tenant: Tenant) -> list[Path]:
    folder = tenant.incoming_path
    if not folder.exists():
        return []
    return sorted(
        (p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")),
        key=lambda p: (period_key(p.name), p.name),
    )


def sample_files(settings: Settings, tenant: Tenant) -> list[Path]:
    """N files per file family: the oldest by default (what a customer sends when onboarding starts), or the newest."""
    fams: dict[str, list[Path]] = defaultdict(list)
    for p in incoming_files(tenant):
        if "_resend" in p.stem:
            continue
        fams[family_pattern(p.name)].append(p)
    out: list[Path] = []
    n = settings.profile_sample_size
    for files in fams.values():
        out += files[:n] if settings.profile_sample == "oldest" else files[-n:]
    return out
