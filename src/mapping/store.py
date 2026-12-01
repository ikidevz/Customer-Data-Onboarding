"""Where mappings live (config/mappings/<tenant>.yaml) and how they reach the platform schema."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from src import db
from src.exceptions import Blocked
from src.mapping.models import Mapping
from src.settings import Settings, workspace

if TYPE_CHECKING:
    from pathlib import Path

    from src.db import Conn


def mapping_path(tenant: str) -> Path:
    return workspace() / "config" / "mappings" / f"{tenant}.yaml"


def sync(conn: Conn, m: Mapping) -> None:
    """Upsert the mapping and its contract into platform.mapping_spec / platform.contract_registry (same status, same approver)."""
    spec = json.dumps(m.model_dump(mode="json", exclude={"contract"}, exclude_none=True))
    conn.execute(
        "INSERT INTO platform.mapping_spec (tenant_code, version, status, spec, approved_by, approved_on) VALUES (%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (tenant_code, version) DO UPDATE SET status=EXCLUDED.status, spec=EXCLUDED.spec, approved_by=EXCLUDED.approved_by, approved_on=EXCLUDED.approved_on",
        (m.tenant, m.version, m.status, spec, m.approved_by, m.approved_on),
    )
    for entity, cols in m.contract.items():
        conn.execute(
            "INSERT INTO platform.contract_registry (tenant_code, entity, version, status, definition, approved_by, approved_on) VALUES (%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (tenant_code, entity, version) DO UPDATE SET status=EXCLUDED.status, definition=EXCLUDED.definition, approved_by=EXCLUDED.approved_by, approved_on=EXCLUDED.approved_on",
            (
                m.tenant,
                entity,
                m.version,
                m.status,
                json.dumps({k: v.model_dump(mode="json") for k, v in cols.items()}),
                m.approved_by,
                m.approved_on,
            ),
        )


def load_approved(settings: Settings, tenant: str) -> Mapping:
    path = mapping_path(tenant)
    if not path.exists():
        raise Blocked(f"no mapping for {tenant}: run scripts/02_profile_exports.py and scripts/03_draft_mappings.py")
    try:
        m = Mapping.from_yaml(path)
    except Exception as exc:
        raise Blocked(f"{path.name} is not valid: {exc}") from exc
    if not m.approved:
        raise Blocked(
            f"mapping {path.name} v{m.version} is a draft: review it, set status: approved with approved_by and approved_on"
        )
    with db.engineer(settings, autocommit=True) as conn:
        sync(conn, m)
    return m
