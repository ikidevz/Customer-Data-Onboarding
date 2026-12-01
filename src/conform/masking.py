"""PII masking at silver, driven by config/masking_profile.yaml and Iki_PII_Masker (hmac, partial).

Fake names are derived from the value itself (HMAC of salt + seed + value) so the same person always maps to the same
fake name in every run; the library's own `fake` strategy is seeded per batch, which would break idempotency.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from typing import TYPE_CHECKING, Any

import yaml
from Iki_PII_Masker import ProfileConfig, StrategyFactory
from Iki_PII_Masker import facade as masker_facade
from Iki_PII_Masker.config.enums import Strategy

from src.settings import Settings, workspace

if TYPE_CHECKING:
    from pathlib import Path

FIRST = [
    "Alex",
    "Bailey",
    "Casey",
    "Dana",
    "Eli",
    "Frankie",
    "Gray",
    "Harper",
    "Indy",
    "Jules",
    "Kai",
    "Lane",
    "Morgan",
    "Noor",
    "Oakley",
    "Parker",
]
LAST = [
    "Anderson",
    "Brooks",
    "Carter",
    "Dawson",
    "Ellis",
    "Foster",
    "Grant",
    "Hayes",
    "Irwin",
    "Jensen",
    "Keller",
    "Lowe",
    "Mercer",
    "Nash",
    "Ortiz",
    "Quinn",
]

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)(?:\+63[\s-]?|0)\d{2,3}[\s-]?\d{3}[\s-]?\d{4}(?!\d)")


class Masker:
    def __init__(self, settings: Settings, profile_path: Path | None = None):
        path = profile_path or workspace() / "config" / "masking_profile.yaml"
        self.profile = ProfileConfig.from_yaml(path)
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        self.placeholders = {
            "phone": "[PHONE]",
            "email": "[EMAIL]",
            **(raw.get("x_onboarding", {}).get("notes_placeholders", {})),
        }
        self.salt, self.seed = settings.masking_salt.get_secret_value(), settings.seed
        self.ctx = masker_facade.make_context(
            salt=self.salt,
            seed=self.seed,
            partial_keep=raw.get("partial_keep", 3),
            partial_side=raw.get("partial_side", "right"),
        )
        self._hmac = StrategyFactory.create(Strategy.hmac)
        self._partial = StrategyFactory.create(Strategy.partial)
        self.columns = {k: str(v.value if hasattr(v, "value") else v) for k, v in self.profile.columns.items()}

    def covers(self, column: str) -> bool:
        return column in self.columns

    def hmac_value(self, value: str | None) -> str | None:
        if value is None or str(value).strip() == "":
            return None
        return str(self._hmac.mask(str(value), None, self.ctx))

    def email_hash(self, value: str | None) -> str | None:
        return self.hmac_value(value.strip().lower()) if value else None

    def tax_hash(self, value: str | None) -> str | None:
        if not value:
            return None
        digits = re.sub(r"[^0-9A-Za-z]", "", value).upper()
        return self.hmac_value(digits) if digits else None

    def phone_masked(self, value: str | None) -> str | None:
        if not value or not value.strip():
            return None
        return str(self._partial.mask(value.strip(), None, self.ctx))

    def fake_name(self, value: str | None) -> str | None:
        if not value or not value.strip():
            return None
        h = hmac.new(self.salt.encode(), f"{self.seed}:{value.strip().lower()}".encode(), hashlib.sha256).digest()
        return f"{FIRST[h[0] % len(FIRST)]} {LAST[h[1] % len(LAST)]}"

    def redact_text(self, value: str | None) -> str | None:
        """Free text: value-based detection, typed placeholders. Names inside free text are out of scope (documented limit)."""
        if value is None:
            return None
        out = EMAIL_RE.sub(self.placeholders["email"], value)
        return PHONE_RE.sub(self.placeholders["phone"], out)


def find_pii(text: str | None) -> list[str]:
    """Residual PII patterns in a masked value (used by the privacy checks)."""
    if not text:
        return []
    return [k for k, rx in (("email", EMAIL_RE), ("phone", PHONE_RE)) if rx.search(text)]


def library_detect(values: dict[str, list[str | None]]) -> dict[str, str]:
    """Run Iki_PII_Masker's value-based detector over masked columns; returns {column: detected PII type}."""
    import io

    import polars as pl

    df = pl.DataFrame(
        {k: [v if v is not None else "" for v in vs] for k, vs in values.items()}, schema=dict.fromkeys(values, pl.Utf8)
    )
    buf = io.BytesIO()
    df.write_csv(buf)
    buf.seek(0)
    ad = masker_facade.create_adapter("polars")
    masker_facade.load_data(ad, buf, "csv")
    found: dict[str, Any] = masker_facade.detect_pii_by_value(ad, sample_rows=200, threshold=0.3)
    return {c: str(getattr(t, "name", t)) for c, t in found.items()}
