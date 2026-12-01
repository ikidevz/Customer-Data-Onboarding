"""Logging setup. Library code logs through `logging.getLogger(__name__)`; only the CLI configures handlers."""

from __future__ import annotations

import logging
import os


def configure_logging(verbose: bool = False) -> None:
    level = (
        logging.DEBUG
        if verbose
        else getattr(logging, os.environ.get("ONBOARDING_LOG_LEVEL", "WARNING").upper(), logging.WARNING)
    )
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", force=True)
    logging.getLogger("botocore").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
