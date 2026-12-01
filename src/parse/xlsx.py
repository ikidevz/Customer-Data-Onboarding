"""Excel reader (openpyxl standard mode: it keeps merged ranges, read-only mode hides them)."""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from typing import TYPE_CHECKING, Any

from openpyxl import load_workbook

from src.parse.common import DEFAULT_SKIP, ParsedRow, ParsedTable, Quarantine, dedupe_names, snake

if TYPE_CHECKING:
    from openpyxl.workbook.workbook import Workbook
    from openpyxl.worksheet.worksheet import Worksheet

_NUM = re.compile(r"^[-+(]?[\d,]*\.?\d+\)?$")
_DATE = re.compile(r"^(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})")


def numeric_like(v: Any) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float, dt.date, dt.datetime)):
        return True
    return isinstance(v, str) and bool(_NUM.match(v.strip()) or _DATE.match(v.strip()))


def text_like(v: Any) -> bool:
    return isinstance(v, str) and v.strip() != "" and not numeric_like(v)


def cell_text(v: Any) -> tuple[str | None, str | None]:
    """Cell value as text exactly as stored; Excel date cells become ISO text with a warning."""
    if v is None:
        return None, None
    if isinstance(v, dt.datetime):
        return (v.date().isoformat() if v.time() == dt.time(0) else v.isoformat()), "excel_date_converted"
    if isinstance(v, dt.date):
        return v.isoformat(), "excel_date_converted"
    if isinstance(v, bool):
        return ("TRUE" if v else "FALSE"), None
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return str(int(v)), None
    return str(v), None


def detect_header_row(rows: list[list[Any]], max_scan: int = 15) -> tuple[int | None, dict[str, Any]]:
    """0-based index of the header row.

    First row in the first `max_scan` rows with >=5 non-empty cells of which >=60% are text, where the next
    non-empty row has >=2 numeric/date-like cells. (The blueprint asks for >=50% numeric cells; the PO Register has
    only 4 numeric columns out of 15, so the rule is relaxed to a count. See docs/adr/0004.)
    """
    for i, row in enumerate(rows[:max_scan]):
        filled = [v for v in row if v not in (None, "")]
        if len(filled) < 5:
            continue
        if sum(text_like(v) for v in filled) / len(filled) < 0.6:
            continue
        nxt = next((r for r in rows[i + 1 :] if any(v not in (None, "") for v in r)), None)
        if nxt is None:
            continue
        if sum(numeric_like(v) for v in nxt) >= 2:
            return i, {
                "non_empty": len(filled),
                "text_share": round(sum(text_like(v) for v in filled) / len(filled), 2),
            }
    return None, {}


def open_workbook(data: bytes) -> Workbook:
    if not data:
        raise Quarantine("empty_file")
    try:
        return load_workbook(io.BytesIO(data), data_only=True)
    except zipfile.BadZipFile as exc:
        raise Quarantine("corrupt_archive", str(exc)) from exc
    except Exception as exc:
        raise Quarantine("unreadable", f"{type(exc).__name__}: {exc}") from exc


def read_sheet(
    ws: Worksheet,
    header_row: int | str = "auto",
    span: int | str | None = None,
    data_start: int | None = None,
    skip: list[str] | None = None,
) -> ParsedTable:
    skip_res = [re.compile(p, re.I) for p in (skip if skip is not None else DEFAULT_SKIP)]
    grid = [list(r) for r in ws.iter_rows(values_only=True)]
    meta: dict[str, Any] = {}
    if header_row == "auto":
        idx, ev = detect_header_row(grid)
        if idx is None:
            raise Quarantine("unreadable", f"no header row found in sheet {ws.title!r}")
        meta["header_detection"] = ev
    else:
        idx = int(header_row) - 1
    excel_header_row = idx + 1
    names_row = grid[idx]
    ncols = max((i for i, v in enumerate(names_row) if v not in (None, "")), default=-1) + 1
    # two-level headers: merged cells in the row directly above the names
    groups: dict[int, str] = {}
    merged_rows = 0
    for rng in ws.merged_cells.ranges:
        if rng.min_row == rng.max_row == excel_header_row - 1 and rng.max_col > rng.min_col:
            val = ws.cell(row=rng.min_row, column=rng.min_col).value
            for c in range(rng.min_col, rng.max_col + 1):
                groups[c - 1] = str(val)
            merged_rows = 1
    if span not in (None, "auto") and int(span) == 1:
        groups, merged_rows = {}, 0
    cols = []
    for c in range(ncols):
        base = snake(str(names_row[c])) if names_row[c] not in (None, "") else ""
        cols.append(f"{snake(groups[c])}__{base}" if c in groups and base else base)
    cols = dedupe_names(cols)
    meta.update(
        header_row=excel_header_row, header_rows_span=1 + merged_rows, merged_ranges=len(ws.merged_cells.ranges)
    )
    table = ParsedTable(source=ws.title, columns=cols, meta=meta)
    start = (data_start - 1) if data_start else idx + 1
    header_texts = [str(v).strip().lower() for v in names_row[:ncols] if v not in (None, "")]
    for r in range(start, len(grid)):
        table.rows_read += 1
        row = grid[r][:ncols] + [None] * (ncols - len(grid[r][:ncols]))
        first = next((v for v in row if v not in (None, "")), None)
        if first is None:
            table.excluded["empty_row"] += 1
            continue
        texts = [str(v).strip().lower() for v in row if v not in (None, "")]
        if (
            len(texts) >= 3
            and sum(t in header_texts for t in texts) / len(texts) >= 0.5
            and all(isinstance(v, str) or v is None for v in row)
        ):
            table.excluded["repeat_header"] += 1
            continue
        if isinstance(first, str) and any(p.search(first.strip()) for p in skip_res):
            table.excluded["total_row"] += 1
            continue
        values: dict[str, str | None] = {}
        warns: list[str] = []
        for c, name in enumerate(cols):
            txt, w = cell_text(row[c])
            values[name] = txt
            if w:
                warns.append(w)
        table.rows.append(ParsedRow(row_number=r + 1, values=values, warnings=",".join(sorted(set(warns))) or None))
    return table


def sheet_inventory(wb: Workbook) -> tuple[list[str], list[str]]:
    visible = [ws.title for ws in wb.worksheets if ws.sheet_state == "visible"]
    hidden = [ws.title for ws in wb.worksheets if ws.sheet_state != "visible"]
    return visible, hidden


def parse_workbook(
    data: bytes, sheets: list[dict[str, Any]]
) -> tuple[list[tuple[dict[str, Any], ParsedTable]], list[str]]:
    """`sheets`: list of {'sheet', 'header_row', 'header_rows_span', 'data_starts_row', 'skip_rows_matching', 'include_hidden'}."""
    wb = open_workbook(data)
    visible, hidden = sheet_inventory(wb)
    out = []
    lookup = {t.lower(): t for t in visible + hidden}
    for spec in sheets:
        title = lookup.get(str(spec["sheet"]).lower())
        if title is None:
            continue
        if title in hidden and not spec.get("include_hidden"):
            continue
        out.append(
            (
                spec,
                read_sheet(
                    wb[title],
                    spec.get("header_row", "auto"),
                    spec.get("header_rows_span"),
                    spec.get("data_starts_row"),
                    spec.get("skip_rows_matching"),
                ),
            )
        )
    return out, hidden
