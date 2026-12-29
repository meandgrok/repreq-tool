#!/usr/bin/env python3
"""Root CLI entrypoint for bugBAY (bb.rqp), delegating to prod/rqp_sys/rqp.py."""
from __future__ import annotations

import sys
from pathlib import Path

SYS_DIR = Path(__file__).resolve().parent / "prod" / "rqp_sys"
if str(SYS_DIR) not in sys.path:
    sys.path.insert(0, str(SYS_DIR))

from rqp import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
