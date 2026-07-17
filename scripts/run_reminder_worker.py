"""Run the durable WeChat reminder queue."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.reminder_worker import run_reminder_delivery_once
from core.task_brief_worker import run_personal_task_brief_once
from core.life_monitor_worker import run_life_monitor_once


def main() -> None:
    parser = argparse.ArgumentParser(description="Deliver due reminders from the local persistent queue.")
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.once:
        run_reminder_delivery_once()
        run_personal_task_brief_once()
        run_life_monitor_once()
        return
    while True:
        try:
            run_reminder_delivery_once()
            run_personal_task_brief_once()
            run_life_monitor_once()
        except Exception as exc:
            print(f"reminder worker error: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        time.sleep(max(1.0, args.interval))


if __name__ == "__main__":
    main()
