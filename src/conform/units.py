from __future__ import annotations

import re


def normalise_unit(raw: str) -> str:
    """lower-case, strip dots and spaces (rule 5)."""
    return re.sub(r"[.\s]+", "", raw.lower())
