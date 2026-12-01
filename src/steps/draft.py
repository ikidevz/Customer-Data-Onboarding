"""Step 03: draft config/mappings/<tenant>.yaml and its contract. Never overwrites an approved mapping."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from src import db
from src.exceptions import Blocked
from src.files import sample_files
from src.mapping.draft import comparable, draft_mapping
from src.mapping.models import Mapping
from src.mapping.store import mapping_path, sync
from src.parse import parse_generic
from src.parse.common import ParsedTable, Quarantine

if TYPE_CHECKING:
    from src.ledger import RunLedger
    from src.settings import Settings, Tenant


def step(s: Settings, t: Tenant, run: RunLedger) -> str:
    groups: dict[str, list[tuple[str, ParsedTable]]] = defaultdict(list)
    for p in sample_files(s, t):
        try:
            tables, _ = parse_generic(p.read_bytes(), p.name, t)
        except Quarantine:
            continue
        for g, tb in tables:
            groups[g].append((p.name, tb))
    if not groups:
        raise Blocked("nothing readable to draft from: run scripts/02_profile_exports.py and check the profile")
    path = mapping_path(t.code)
    existing = Mapping.from_yaml(path) if path.exists() else None
    version = 1 if existing is None else (existing.version + 1 if existing.approved else existing.version)
    draft, notes = draft_mapping(t, groups, version)
    if existing is not None and existing.approved:
        if comparable(existing) == comparable(draft):
            return f"Approved mapping v{existing.version} already covers the sample; no new version needed."
        path = path.with_name(f"{t.code}.v{version}.draft.yaml")
    draft.to_yaml(path)
    with db.engineer(s, autocommit=True) as conn:
        sync(conn, draft)
    cols = [c for e in draft.entities for c in e.columns]
    exact = sum(c.confidence == "exact" for c in cols)
    fuzzy = sum(c.confidence.startswith("fuzzy") for c in cols)
    unm = sum(c.confidence == "unmapped" for c in cols)
    run.counts.update(columns=len(cols), exact=exact, fuzzy=fuzzy, unmapped=unm, entities=len(draft.entities))
    extra = f" Notes: {'; '.join(notes)}." if notes else ""
    return f"Draft mapping v{version} written to {path.name}: {len(cols)} columns, {exact} exact, {fuzzy} fuzzy, {unm} unmapped.{extra}"


NAME = "03_draft_mappings"
