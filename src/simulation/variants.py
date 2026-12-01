"""Section 7.5.1 and 7.5.2: supplier name variants and unit variants."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import random

UNIT_VARIANTS = {
    "pcs": ["pcs", "pc", "piece", "PCS", "Pcs."],
    "box": ["box", "bx", "BOX", "Box."],
    "kg": ["kg", "kgs", "KG", "kilo"],
    "liter": ["L", "ltr", "liter", "lt"],
    "bag": ["bag", "bg"],
    "set": ["set", "SET"],
    "roll": ["roll", "rl"],
}
_SUFFIX_GROUPS = [
    ["Inc", "Inc.", "Incorporated"],
    ["Corp", "Corp.", "Corporation"],
    ["Co", "Co.", "Company"],
    ["Ltd", "Ltd."],
]
_SUFFIX_RE = re.compile(r"\s+(Inc\.?|Incorporated|Corp\.?|Corporation|Co\.?|Company|Ltd\.?)$")


def _typo(name: str, rng: random.Random) -> str:
    words = name.split(" ")
    cands = [i for i, w in enumerate(words) if len(w) >= 5 and w.isalpha()]
    if not cands:
        return name
    i = rng.choice(cands)
    w = words[i]
    j = rng.randrange(1, len(w) - 1)
    op = rng.choice(["drop", "dup", "swap"])
    if op == "drop":
        w = w[:j] + w[j + 1 :]
    elif op == "dup":
        w = w[:j] + w[j] + w[j:]
    else:
        w = w[:j] + w[j + 1] + w[j] + w[j + 2 :]
    words[i] = w
    return " ".join(words)


def _apply(name: str, op: str, rng: random.Random) -> str:
    m = _SUFFIX_RE.search(name)
    if op == "upper":
        return name.upper()
    if op == "lower":
        return name.lower()
    if op == "title":
        return name.title()
    if op == "suffix" and m:
        cur = m.group(1)
        group = next((g for g in _SUFFIX_GROUPS if cur in g), None)
        if group:
            return name[: m.start(1)] + rng.choice([x for x in group if x != cur] or group)
    if op == "comma" and m:
        return name[: m.start()] + "," + name[m.start() :]
    if op == "amp":
        return name.replace(" & ", " and ") if " & " in name else name.replace(" and ", " & ")
    if op == "space":
        return name.replace(" ", "  ", 1)
    if op == "abbr":
        first, _, rest = name.partition(" ")
        return f"{first[0]}. {rest}" if rest else name
    if op == "typo":
        return _typo(name, rng)
    return name


def make_variants(name: str, rng: random.Random) -> list[tuple[str, str]]:
    """1 to 4 variants; the first is always the truth name. Returns (variant, kind)."""
    n = rng.choices([1, 2, 3, 4], weights=[20, 35, 30, 15])[0]
    out: list[tuple[str, str]] = [(name, "truth")]
    safe_ops = ["upper", "lower", "title", "suffix", "comma", "amp", "space"]
    tries = 0
    while len(out) < n and tries < 30:
        tries += 1
        roll = rng.random()
        if roll < 0.05:
            op = "abbr"
        elif roll < 0.10:
            op = "typo"
        else:
            op = rng.choice(safe_ops)
        v = _apply(name, op, rng)
        if rng.random() < 0.3 and op not in ("abbr", "typo"):
            v = _apply(v, rng.choice(safe_ops), rng)
        if v not in [x for x, _ in out]:
            out.append((v, op))
    return out


def unit_variant(canonical: str, rng: random.Random) -> str:
    return rng.choice(UNIT_VARIANTS[canonical])
