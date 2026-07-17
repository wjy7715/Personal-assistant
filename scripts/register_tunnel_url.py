"""Persist a discovered quick-tunnel URL without exposing local secrets."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.service_health import register_tunnel_url


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: register_tunnel_url.py https://...trycloudflare.com")
    state = register_tunnel_url(sys.argv[1])
    print("changed" if state["changed"] else "ready")
