"""Step 04: copy files from data/incoming/<tenant>/ to landing, unchanged, with checksum and manifest row."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from src import db
from src.aws import notify
from src.aws.storage import make_store
from src.mapping.store import load_approved

if TYPE_CHECKING:
    from src.ledger import RunLedger
    from src.settings import Settings, Tenant


def step(s: Settings, t: Tenant, run: RunLedger) -> str:
    load_approved(s, t.code)  # nothing is processed until a person approves the mapping
    store = make_store(s)
    folder = t.incoming_path
    files = (
        sorted(
            (p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")),
            key=lambda p: (p.stat().st_mtime, p.name),
        )
        if folder.exists()
        else []
    )
    landed = dups = 0
    quarantined: list[str] = []
    with db.engineer(s) as conn:
        for p in files:
            data = p.read_bytes()
            size = len(data)
            checksum = hashlib.sha256(data).hexdigest() if size else f"empty:{p.name}"
            if db.scalar(
                conn, "SELECT 1 FROM platform.file_manifest WHERE tenant_code=%s AND checksum=%s", (t.code, checksum)
            ):
                dups += 1
                continue
            received = datetime.fromtimestamp(p.stat().st_mtime, tz=UTC).replace(tzinfo=None)
            key = f"{t.code}/{received:%Y-%m-%d}/{p.name}"
            if store.exists("landing", key):  # same name, different content: never overwrite a landed file
                key = f"{t.code}/{received:%Y-%m-%d}/{checksum[:8]}_{p.name}"
            uri = store.put("landing", key, data)
            status, reason = ("quarantined", "empty_file") if size == 0 else ("landed", None)
            row = db.fetch_one(
                conn,
                "INSERT INTO platform.file_manifest (tenant_code, file_name, landing_path, checksum, size_bytes, received_at, status, quarantine_reason) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING file_id",
                (t.code, p.name, uri, checksum, size, received, status, reason),
            )
            landed += 1
            if status == "quarantined":
                quarantined.append(f"{p.name} ({reason})")
                notify.alert(s, "quarantined_file", t.code, {"file": p.name, "reason": reason})
            else:
                assert row is not None  # INSERT ... RETURNING always yields a row
                notify.file_landed(s, t.code, row["file_id"], p.name, uri)
        conn.commit()
    run.counts.update(landed=landed, duplicates=dups, quarantined=len(quarantined))
    q = f", {len(quarantined)} quarantined ({', '.join(quarantined)})" if quarantined else ", 0 quarantined"
    return f"{landed} files landed, {dups} duplicates{q}."


NAME = "04_land_files"
