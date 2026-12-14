"""Offline or local run of the match and pitch pipeline.

    python -m iseloop.cli --offline "Django, React, 1 year, Lagos"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from iseloop.config import load_settings
from iseloop.pipeline import close_default_runner, run_pipeline
from iseloop.reply import render


def bundled_fixture() -> Path:
    return Path(__file__).resolve().parent / "fixtures" / "jobs.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Iseloop match and pitch pipeline.")
    parser.add_argument(
        "profile",
        nargs="?",
        default="Django, React, 1 year, Lagos",
        help="Skills, experience, and city.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use the bundled fictional jobs and skip Nebius and Luxor.",
    )
    args = parser.parse_args(argv)
    settings = load_settings()
    if args.offline:
        settings.local_fallback = True
        settings.job_fixture = str(bundled_fixture())
        settings.nebius_api_key = ""
        settings.luxor_api_key = ""
    try:
        outcome = run_pipeline(args.profile, settings=settings)
    finally:
        close_default_runner()
    sys.stdout.write(render(outcome))
    return 0 if outcome.kind in {"matches", "help", "empty"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
