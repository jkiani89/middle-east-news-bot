"""Phase 17: run the approved repair experiment with the main project's key, safely.

The key is read from the main project's ``.env`` **into this process's environment only**
for the lifetime of the run. It is never printed, copied into another file, passed on a
command line, or logged. Only the number of keys found is reported.

The provider is built with a ``MemoryAdapter`` and ``RotatorConfig(max_retries=0)`` so
that:

* nothing is written to the production PostgreSQL database (no usage rows, no key state),
* the rotator cannot retry behind the experiment's request counter.

Usage:
    python docs/audits/v2_final_readiness/phase17_execute.py --dry-run
    python docs/audits/v2_final_readiness/phase17_execute.py
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

DEFAULT_ENV = Path("D:/joud files/middle-east-news-bot/.env")
OUT = Path(__file__).resolve().parent / "phase17_run"


def read_gemini_key(env_path: Path) -> str | None:
    """Return the GEMINI_API_KEY value from an env file, or None. Never prints it."""
    if not env_path.is_file():
        return None
    for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if line.startswith("GEMINI_API_KEY="):
            value = line.split("=", 1)[1].strip().strip('"').strip("'")
            return value or None
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-path", type=Path, default=DEFAULT_ENV)
    parser.add_argument("--dry-run", action="store_true", help="plan only, no network")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    print(f"env file present: {args.env_path.is_file()}")
    key = read_gemini_key(args.env_path)
    print(f"gemini key found: {key is not None}")
    if key is None:
        print("No GEMINI_API_KEY in the main project's .env; nothing was sent.")
        return 2

    # Set for this process only. No file is written and no other variable is imported.
    os.environ["GEMINI_API_KEY"] = key

    from app.config import settings

    print(f"settings.get_gemini_keys(): {len(settings.get_gemini_keys())} key(s)")

    experiment_path = Path(__file__).resolve().parent
    sys.path.insert(0, str(experiment_path))
    import phase16_repair_experiment as experiment

    if args.dry_run:
        return experiment.dry_run()

    from gemini_rotator import GeminiAPIRotator
    from gemini_rotator.adapters import MemoryAdapter

    from app.ai.experiment_guard import GuardedGeminiProvider, rotator_config

    rotator = GeminiAPIRotator(keys=[key], config=rotator_config(), db=MemoryAdapter())
    provider = GuardedGeminiProvider(rotator=rotator)
    try:
        return experiment.execute(provider=provider, out_dir=args.out)
    finally:
        provider.close()


if __name__ == "__main__":
    sys.exit(main())
