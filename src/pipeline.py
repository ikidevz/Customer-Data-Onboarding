"""The standard run: steps 04 to 10 for every enabled tenant, then the standard check (11)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.console import echo
from src.runner import run_for_tenants
from src.steps import conform, contracts, gold, land, parse_bronze, quality, report, standard

if TYPE_CHECKING:
    from src.settings import Settings

TENANT_STEPS = (land, parse_bronze, contracts, conform, quality, gold, report)


def run_all(settings: Settings) -> int:
    """Run the pipeline. A tenant that blocks stops on its own; the others carry on.

    The standard check runs only when every tenant completed, because it lints a *finished* warehouse.
    Returns the worst exit code: 0 ok, 1 blocked, 2 failed.
    """
    stopped: set[str] = set()
    worst = 0
    for step_module in TENANT_STEPS:
        live = settings.model_copy(
            update={
                "tenants": [
                    t.model_copy(update={"enabled": t.enabled and t.code not in stopped}) for t in settings.tenants
                ]
            }
        )
        if not live.enabled_tenants():
            break
        worst = max(worst, run_for_tenants(step_module.NAME, step_module.step, live, stopped))
    if stopped:
        echo(
            f"[run_all] stopped for: {', '.join(sorted(stopped))} (see the messages above); "
            "the standard check (11) is skipped until every tenant completes"
        )
        return max(worst, 1)
    return max(worst, standard.run(settings))
