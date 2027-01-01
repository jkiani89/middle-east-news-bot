"""Compatibility alias for ``backfill_v1_content_hashes.py``."""

from __future__ import annotations

import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).with_name("backfill_v1_content_hashes.py")), run_name="__main__")
else:
    from backfill_v1_content_hashes import *  # noqa: F401,F403
PY