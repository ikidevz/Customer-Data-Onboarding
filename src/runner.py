"""Loop a step over every enabled tenant: one ledger row each, one printed sentence each."""

from __future__ import annotations

import logging
from collections.abc import Callable

from src.console import echo
from src.exceptions import Blocked
from src.ledger import RunLedger
from src.settings import Settings, Tenant, load_settings

logger = logging.getLogger(__name__)

StepFn = Callable[[Settings, Tenant, RunLedger], str]

EXIT_OK, EXIT_BLOCKED, EXIT_FAILED = 0, 1, 2


def run_for_tenants(script: str, fn: StepFn, settings: Settings | None = None, failed: set[str] | None = None) -> int:
    """Run `fn` for each enabled tenant. Returns a process exit code (0 ok, 1 any blocked, 2 any failed).

    `failed`, when given, collects the codes of tenants that blocked or failed so a caller can stop them
    individually while the others carry on.
    """
    s = settings or load_settings()
    tenants = s.enabled_tenants()
    if not tenants:
        echo(f"[{script}] no tenant is enabled in config/tenants.toml")
        return EXIT_BLOCKED
    code = EXIT_OK
    for t in tenants:
        try:
            with RunLedger(s, script, t.code) as run:
                msg = fn(s, t, run)
                run.message = msg
            echo(f"[{script}] {t.code}: {msg}")
        except Blocked as exc:
            echo(f"[{script}] {t.code}: BLOCKED - {exc}")
            code = max(code, EXIT_BLOCKED)
            if failed is not None:
                failed.add(t.code)
        except Exception as exc:
            echo(f"[{script}] {t.code}: FAILED - {type(exc).__name__}: {exc}", err=True)
            logger.debug("step %s failed for %s", script, t.code, exc_info=True)
            code = max(code, EXIT_FAILED)
            if failed is not None:
                failed.add(t.code)
    return code
