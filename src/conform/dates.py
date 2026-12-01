"""Section 9.3.6 rule 4: dates. Excel serials, ISO with offsets, and slash dates with the evidence rule."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from collections.abc import Sequence

EXCEL_EPOCH = date(1899, 12, 30)
_SLASH = re.compile(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*$")
_ISO = re.compile(r"^\s*\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?(Z|[+-]\d{2}:?\d{2})?\s*$")


class DateParseError(ValueError):
    pass


@dataclass(frozen=True)
class DateResult:
    value: date
    ambiguous: bool = False  # both parts <= 12 and no file evidence: tenant convention used and flagged


def slash_evidence(values: Sequence[str | None]) -> str | None:
    """'DD/MM', 'MM/DD', 'both' (inconsistent file) or None (no evidence), from every slash date in a file column."""
    first = second = False
    for v in values:
        m = _SLASH.match(v) if v else None
        if m:
            first |= int(m.group(1)) > 12
            second |= int(m.group(2)) > 12
    if first and second:
        return "both"
    return "DD/MM" if first else "MM/DD" if second else None


def parse_timestamp(text: str, tz: str) -> datetime:
    """ISO timestamp -> aware datetime in UTC. Naive values are taken in the tenant's zone."""
    s = text.strip()
    if not _ISO.match(s):
        raise DateParseError(f"not an ISO timestamp: {text!r}")
    s = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise DateParseError(str(exc)) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(tz))
    return dt.astimezone(UTC)


def parse_date(text: str, *, convention: str, tz: str, file_evidence: str | None = None) -> DateResult:
    s = str(text).strip()
    if not s:
        raise DateParseError("empty")
    if re.fullmatch(r"\d{5}(\.0+)?", s):
        n = int(float(s))
        if 30000 <= n <= 60000:
            return DateResult(EXCEL_EPOCH + timedelta(days=n))
        raise DateParseError(f"serial out of range: {s}")
    if _ISO.match(s):
        if len(s) == 10:
            return DateResult(date.fromisoformat(s))
        return DateResult(parse_timestamp(s, tz).astimezone(ZoneInfo(tz)).date())
    m = _SLASH.match(s)
    if not m:
        raise DateParseError(f"unrecognised date: {text!r}")
    a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    both_small = a <= 12 and b <= 12
    if a > 12 and b > 12:
        raise DateParseError(f"invalid day/month in {text!r}")
    if a > 12:
        fmt = "DD/MM"
    elif b > 12:
        fmt = "MM/DD"
    elif file_evidence == "both":
        raise DateParseError(f"ambiguous in an inconsistent file: {text!r}")
    elif file_evidence in ("DD/MM", "MM/DD"):
        fmt = file_evidence
    else:
        fmt = "DD/MM" if convention == "DD/MM/YYYY" else "MM/DD"
    day, month = (a, b) if fmt == "DD/MM" else (b, a)
    try:
        d = date(y, month, day)
    except ValueError as exc:
        raise DateParseError(str(exc)) from exc
    return DateResult(d, ambiguous=both_small and file_evidence is None)
