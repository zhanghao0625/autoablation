"""Run straight from a checkout with Python 3.9+."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from autoablation.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
