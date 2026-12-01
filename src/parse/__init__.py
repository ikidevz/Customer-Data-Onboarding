"""Parse customer files into text tables with lineage. No business cleanup happens here."""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from src.parse.common import ParsedTable, Quarantine
from src.parse.csvparse import read_csv
from src.parse.ndjson import read_ndjson
from src.parse.xlsx import open_workbook, parse_workbook, read_sheet, sheet_inventory

if TYPE_CHECKING:
    from src.mapping.models import Mapping
    from src.settings import Tenant

__all__ = ["EntityTable", "Quarantine", "family_pattern", "parse_for_mapping", "parse_generic", "period_key"]


@dataclass
class EntityTable:
    entity: str
    bronze_table: str
    table: ParsedTable


def period_key(file_name: str) -> str:
    """Digits in the file name (month, week or day). Silver orders files by this so arrival order cannot matter."""
    return "".join(re.findall(r"\d+", file_name))[:12]


def family_pattern(file_name: str) -> str:
    stem, dot, ext = file_name.rpartition(".")
    return re.sub(r"\d.*$", "", stem) + "*" + dot + ext


def parse_generic(data: bytes, file_name: str, tenant: Tenant) -> tuple[list[tuple[str, ParsedTable]], list[str]]:
    """Profile-time parse: auto header detection, every visible sheet / every document type. Returns ([(group, table)], hidden_sheets)."""
    if tenant.format == "xlsx":
        wb = open_workbook(data)
        visible, hidden = sheet_inventory(wb)
        return [(ws_name, read_sheet(wb[ws_name])) for ws_name in visible], hidden
    if tenant.format == "csv":
        return [(family_pattern(file_name), read_csv(data, encoding=tenant.encoding, delimiter=tenant.delimiter))], []
    return [(t, tbl) for t, tbl in read_ndjson(data).items()], []


def parse_for_mapping(
    data: bytes, file_name: str, tenant: Tenant, mapping: Mapping
) -> tuple[list[EntityTable], list[str]]:
    """Approved-mapping parse. Raises Quarantine when the file cannot be read or matches no mapped source."""
    ents = mapping.entities
    out: list[EntityTable] = []
    hidden: list[str] = []
    if tenant.format == "xlsx":
        specs = [(e, e.source.as_sheet_spec()) for e in ents if e.source.sheet]
        parsed, hidden = parse_workbook(data, [s for _, s in specs])
        by_sheet = {str(s["sheet"]).lower(): e for e, s in specs}
        for spec, table in parsed:
            e = by_sheet[str(spec["sheet"]).lower()]
            out.append(EntityTable(e.name, e.bronze_table, table))
    elif tenant.format == "csv":
        matches = [e for e in ents if fnmatch.fnmatch(file_name.lower(), e.source.file_pattern.lower())]
        for e in matches:
            tbl = read_csv(
                data,
                encoding=e.source.encoding or tenant.encoding,
                delimiter=e.source.delimiter or tenant.delimiter,
                header_row=e.source.header_row,
                skip=e.source.skip_rows_matching,
            )
            out.append(EntityTable(e.name, e.bronze_table, tbl))
    else:
        docs = read_ndjson(data)
        for e in ents:
            if (
                fnmatch.fnmatch(file_name.lower(), e.source.file_pattern.lower())
                and (e.source.type or "").lower() in docs
            ):
                out.append(EntityTable(e.name, e.bronze_table, docs[(e.source.type or "").lower()]))
    if not out:
        raise Quarantine("no_mapping_match", f"{file_name} matches no source in the approved mapping")
    return out, hidden
