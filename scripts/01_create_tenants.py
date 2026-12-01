"""Stage entry point. Same as: python3 onboard.py init

Run from anywhere:  python3 scripts/01_create_tenants.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repository root, so `src` is importable

from src.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(['init']))
