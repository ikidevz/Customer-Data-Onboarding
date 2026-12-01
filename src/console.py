"""User-facing output. Diagnostics go through `logging`; the one-line step results are the CLI's contract and go here."""

from __future__ import annotations

import sys


def echo(message: str = "", *, err: bool = False) -> None:
    print(message, file=sys.stderr if err else sys.stdout, flush=True)
