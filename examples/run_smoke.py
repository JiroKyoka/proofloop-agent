"""Run from the repository root with: python3 examples/run_smoke.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.run_smoke import run

if __name__ == "__main__":
    run()
