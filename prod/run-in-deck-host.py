#!/usr/bin/env python3
"""REPREQ -> The Deck Host."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROD = Path(__file__).resolve().parent
SYS = PROD / "rqp_sys"
# prod -> REPREQ -> Maker_BB -> !POCKET_ROMS
DECK = PROD.parents[2] / "Maker_CC" / "ROM_DECK" / "shell" / "deck_host.py"
PORT = os.environ.get("REPREQ_PORT", "43193")
URL = f"http://127.0.0.1:{PORT}/"
HEALTH = f"http://127.0.0.1:{PORT}/api/health"


def main() -> int:
    if not (SYS / "server.py").is_file():
        print("server missing", file=sys.stderr)
        return 1
    if not DECK.is_file():
        print(f"Deck Host missing: {DECK}", file=sys.stderr)
        return 1
    width = os.environ.get("REPREQ_WIDTH", "1180")
    height = os.environ.get("REPREQ_HEIGHT", "760")
    cmd = [
        sys.executable,
        str(DECK),
        "--title",
        "REPREQ",
        "--profile",
        "desk",
        "--width",
        str(width),
        "--height",
        str(height),
        "--url",
        URL,
        "--health",
        HEALTH,
        "--health-timeout",
        "20",
        "--spawn",
        f"{sys.executable} server.py",
        "--spawn-cwd",
        str(SYS),
    ]
    print("REPREQ · bb.rqp · Deck Host")
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
