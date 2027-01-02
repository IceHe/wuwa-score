"""Keep installed user data outside the application files."""
import os
from pathlib import Path
import sys


FROZEN = getattr(sys, "frozen", False)
CACHE = (Path(os.environ["LOCALAPPDATA"]) / "wuwa-score" / "cache" if FROZEN
         else Path(__file__).resolve().parents[1] / "cache")
