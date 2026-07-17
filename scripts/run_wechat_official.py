"""Run the local endpoint that an HTTPS tunnel exposes to the WeChat test account."""

from __future__ import annotations

import sys
from pathlib import Path

import uvicorn

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.wechat_official.app import app


if __name__ == "__main__":
    # Callback query strings may include third-party identifiers; database audit
    # records already contain the minimal metadata required for operations.
    uvicorn.run(app, host="127.0.0.1", port=8787, reload=False, access_log=False)
