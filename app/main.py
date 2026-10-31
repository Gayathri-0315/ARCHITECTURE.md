"""Entry point: ``python -m app.main``.

Step 0: loads settings, configures logging, runs the self-test and exits.
The voice loop is wired in here in step 7.
"""

from __future__ import annotations

import argparse
import logging
import sys

from app.selftest import format_results, has_failures, run_selftest
from config.logging import setup_logging
from config.settings import SettingsError, load_settings

log = logging.getLogger("app")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.main", description="AI Desktop Voice Assistant")
    parser.add_argument("--selftest", action="store_true", help="run the startup checks and exit")
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
    except SettingsError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    setup_logging(settings.log_level, settings.log_dir, secrets=(settings.anthropic_api_key.get(),))
    log.info("starting; settings=%s", settings.summary())

    results = run_selftest(settings)
    print(format_results(results))
    if has_failures(results):
        log.error("self-test failed")
        return 1

    if args.selftest:
        return 0
    print("Self-test passed. The voice loop is not implemented yet (arrives in step 7).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
