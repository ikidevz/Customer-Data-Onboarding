"""Stage entry point. Same as: python3 onboard.py report

Run from anywhere:  python3 scripts/10_write_customer_reports.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repository root, so `src` is importable

from src.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(['report']))
