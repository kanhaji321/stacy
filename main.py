#!/usr/bin/env python3
"""Stacy — Voice assistant daemon entry point."""

import argparse
import asyncio
import os
import sys
import warnings

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Suppress noisy third-party warnings BEFORE anything else
warnings.filterwarnings("ignore", message="Core Pydantic V1")


def main():
    parser = argparse.ArgumentParser(description="Stacy Voice Assistant")
    parser.add_argument(
        "--debug", action="store_true",
        help="Show logs on console (always written to file regardless)")
    args = parser.parse_args()

    # Setup logging FIRST — before any other imports that use get_logger
    from stacy.log import setup_logging
    setup_logging(debug=args.debug)

    # Startup banner
    print("\n\033[1;35m  ╭─────────────────────────╮")
    print("  │    ✦  S T A C Y  ✦     │")
    print("  ╰─────────────────────────╯\033[0m\n")

    from stacy.log import get_logger
    log = get_logger("main")
    log.debug("Stacy starting (debug=%s, pid=%d)", args.debug, os.getpid())

    # Load environment variables
    from dotenv import load_dotenv
    load_dotenv()

    # Singleton check — if another instance is running, forward TOGGLE
    import config as cfg
    from stacy.core.singleton import check_singleton
    if not check_singleton(cfg.SOCKET_PATH, cfg.PID_FILE):
        log.info("Another instance handled the request")
        sys.exit(0)

    # Create and run daemon
    from stacy.core.daemon import StacyDaemon
    daemon = StacyDaemon()

    try:
        asyncio.run(daemon.run())
    except KeyboardInterrupt:
        log.info("Interrupted by Ctrl+C")
    except Exception as e:
        log.critical("Fatal error: %s", e, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
