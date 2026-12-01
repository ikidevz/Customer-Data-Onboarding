"""Exception hierarchy. Every error the platform raises on purpose derives from `OnboardingError`."""

from __future__ import annotations


class OnboardingError(Exception):
    """Base class for expected, explainable failures."""


class ConfigError(OnboardingError):
    """Configuration is missing or invalid (settings, tenants, mappings, secrets)."""


class Blocked(OnboardingError):
    """A gate failed. The tenant stops; other tenants carry on."""


class Quarantine(OnboardingError):
    """A file cannot be parsed: it is set aside with a reason and the batch continues."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail
