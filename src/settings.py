"""Settings, tenants and the ONE place that builds schema names.

Rule from the blueprint (section 16): no schema, role or bucket name is typed by hand
anywhere else. Everything is built here from the layer, the tenant and config/standard.toml.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict


def workspace() -> Path:
    """The project workspace: where `config/`, `docs/` and `data/` live.

    `ONBOARDING_ROOT` if set (containers, experiments), otherwise the repository root (the folder that contains
    `src/`), so every command works from any current directory.
    """
    return Path(os.environ.get("ONBOARDING_ROOT") or Path(__file__).resolve().parents[1])


# Section 7.2: scale profiles (per tenant) and timeline length (T1 months / T2 weeks / T3 days).
SCALE: dict[str, dict[str, int]] = {
    "dev": {"suppliers": 30, "items": 120, "pos": 600, "invoices": 500, "months": 4, "weeks": 8, "days": 15},
    "demo": {"suppliers": 150, "items": 800, "pos": 6000, "invoices": 5000, "months": 12, "weeks": 26, "days": 60},
    "stress": {
        "suppliers": 1500,
        "items": 8000,
        "pos": 60000,
        "invoices": 50000,
        "months": 36,
        "weeks": 104,
        "days": 180,
    },
}
TIMELINE_START = "2026-01-05"  # a Monday; every tenant timeline starts here

AREAS = ("landing", "archive", "reports", "gold_exports")


class AwsSettings(BaseModel):
    enabled: bool = False
    endpoint_url: str = "http://localhost:4566"
    region: str = "us-east-1"
    access_key_id: str = "test"
    secret_access_key: SecretStr = SecretStr("test")
    use_secrets: bool = False
    bucket_prefix: str = "onboarding"


class Tenant(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9]{1,30}$")
    name: str
    enabled: bool = False
    format: Literal["xlsx", "csv", "ndjson"]
    incoming_folder: str
    currency: str = "PHP"
    date_convention: Literal["DD/MM/YYYY", "MM/DD/YYYY", "ISO"] = "ISO"
    encoding: str = "auto"
    delimiter: str | None = None
    decimal_separator: str = "."
    thousands_separator: str = ","
    timezone: str = "Asia/Manila"
    cadence: Literal["daily", "weekly", "monthly"] = "daily"
    null_tokens: list[str] = Field(default_factory=lambda: ["", "N/A", "NA", "-", "null", "None"])

    @property
    def incoming_path(self) -> Path:
        return workspace() / self.incoming_folder


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ONBOARDING_", env_nested_delimiter="__", env_file=str(workspace() / ".env"), extra="ignore"
    )

    environment: Literal["dev", "test", "prod"] = "dev"
    scale_profile: Literal["dev", "demo", "stress"] = "dev"
    seed: int = 20260302
    rule_version: int = 1
    match_auto_threshold: float = 92
    match_review_threshold: float = 85
    match_scorer: Literal["token_sort_ratio", "token_set_ratio"] = "token_sort_ratio"
    tolerance_amount: float = 0.01
    po_match_tolerance_pct: float = 1.0
    grace_runs: int = 2
    landing_retention_days: int = 90
    bronze_retention_days: int = 30
    unresolved_alert_days: int = 3
    sandbox_ttl_days: int = 30
    profile_sample: Literal["oldest", "newest"] = "oldest"
    profile_sample_size: int = 3
    masking_salt: SecretStr = SecretStr("dev-only-salt")
    db_host: str = "localhost"
    db_port: int = 5432
    db_user: str = "onboarding"
    db_password: SecretStr = SecretStr("dev-only")
    role_password: SecretStr = SecretStr("dev-only-role")
    inject_defects: str = "auto"
    log_level: str = "INFO"
    aws: AwsSettings = Field(default_factory=AwsSettings)
    tenants: list[Tenant] = Field(default_factory=list)
    standard: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # environment variables and .env override the TOML files
        return env_settings, dotenv_settings, init_settings

    # ---- naming (the only place names are built) -------------------------------------------
    @property
    def database_name(self) -> str:
        return str(self.standard["environments"]["database_pattern"].format(env=self.environment))

    def schema_name(self, layer: str, tenant: str | None = None, name: str | None = None) -> str:
        pattern: str = self.standard["naming"][layer]
        return pattern.format(tenant=tenant, name=name)

    def reader_role(self, tenant: str) -> str:
        return str(self.standard["naming"]["tenant_reader_role"].format(tenant=tenant))

    @property
    def engineer_role(self) -> str:
        return str(self.standard["roles"]["engineer"])

    @property
    def success_role(self) -> str:
        return str(self.standard["roles"]["customer_success"])

    @property
    def admin_role(self) -> str:
        return str(self.standard["roles"]["admin"])

    # ---- tenants ---------------------------------------------------------------------------
    def enabled_tenants(self) -> list[Tenant]:
        return [t for t in self.tenants if t.enabled]

    def tenant(self, code: str) -> Tenant:
        for t in self.tenants:
            if t.code == code:
                return t
        raise KeyError(f"unknown tenant {code!r}")

    @property
    def scale(self) -> dict[str, int]:
        return SCALE[self.scale_profile]

    @property
    def inject_defects_on(self) -> bool:
        if self.inject_defects == "auto":
            return self.environment != "prod"
        return str(self.inject_defects).lower() in ("1", "true", "yes", "on")

    # ---- AWS resource names (all derived from environment) ----------------------------------
    def bucket(self, area: str) -> str:
        return f"{self.aws.bucket_prefix}-{self.environment}-{area.replace('_', '-')}"

    @property
    def landed_queue(self) -> str:
        return f"{self.aws.bucket_prefix}-{self.environment}-landed-files"

    @property
    def alerts_topic(self) -> str:
        return f"{self.aws.bucket_prefix}-{self.environment}-alerts"

    @property
    def alerts_queue(self) -> str:
        return f"{self.aws.bucket_prefix}-{self.environment}-alerts-queue"

    @property
    def log_group(self) -> str:
        return f"/{self.aws.bucket_prefix}/{self.environment}"

    @property
    def secret_name(self) -> str:
        return f"{self.aws.bucket_prefix}/{self.environment}/config"

    def glue_database(self, tenant: str) -> str:
        return f"{self.aws.bucket_prefix}_{self.environment}_{self.schema_name('gold', tenant)}"


def _toml(path: Path) -> dict[str, Any]:
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def load_settings(root: Path | None = None) -> Settings:
    root = root or workspace()
    cfg = _toml(root / "config" / "settings.toml")
    tenants = _toml(root / "config" / "tenants.toml").get("tenant", [])
    standard = _toml(root / "config" / "standard.toml")
    s = Settings(**cfg, tenants=tenants, standard=standard)
    if s.aws.enabled and s.aws.use_secrets:
        from src.aws.secrets import apply_secrets

        apply_secrets(s)
    return s


def load_approvals(root: Path | None = None) -> dict[str, list[dict[str, Any]]]:
    data = _toml((root or workspace()) / "config" / "approvals.toml")
    return {"drift": data.get("drift", []), "merge": data.get("merge", [])}
