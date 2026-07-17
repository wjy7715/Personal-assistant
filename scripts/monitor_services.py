"""Background health monitor for local services and the temporary HTTPS callback."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.service_health import monitor_once


def main(once: bool = False, interval: int = 30) -> int:
    while True:
        monitor_once()
        if once:
            return 0
        time.sleep(max(10, interval))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=30)
    args = parser.parse_args()
    raise SystemExit(main(args.once, args.interval))
