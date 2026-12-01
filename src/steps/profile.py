"""Step 02: profile each tenant's sample files and write data/profiles/<tenant>.md (read-only apart from the profile)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.exceptions import Blocked
from src.files import sample_files
from src.parse import parse_generic
from src.parse.common import Quarantine
from src.parse.profile import profile_table, render_markdown, summary_sentence
from src.settings import Settings, Tenant, workspace

if TYPE_CHECKING:
    from src.ledger import RunLedger


def step(s: Settings, t: Tenant, run: RunLedger) -> str:
    files = sample_files(s, t)
    if not files:
        raise Blocked(f"no files in {t.incoming_folder}: run the fixtures or drop the customer's files there")
    profiled, profs, hidden, unreadable = [], [], set(), []
    for p in files:
        try:
            tables, hid = parse_generic(p.read_bytes(), p.name, t)
        except Quarantine as exc:
            unreadable.append(f"{p.name} ({exc.reason})")
            continue
        hidden |= set(hid)
        pt = [profile_table(g, tb, t.null_tokens) for g, tb in tables]
        profs += pt
        profiled.append({"file": p.name, "hidden": hid, "tables": pt})
    if not profs:
        raise Blocked("unreadable sample: " + ", ".join(unreadable))
    summary = summary_sentence(t.format, profs, hidden)
    md = render_markdown(t.code, t.format, profiled, summary)
    if unreadable:
        md += "\n## Unreadable samples\n\n" + "\n".join(f"- {u}" for u in unreadable) + "\n"
    (workspace() / "data" / "profiles").mkdir(parents=True, exist_ok=True)
    (workspace() / "data" / "profiles" / f"{t.code}.md").write_text(md, encoding="utf-8")
    run.counts.update(files_profiled=len(profiled), unreadable=len(unreadable))
    return f"Profile written: {summary}."


NAME = "02_profile_exports"
