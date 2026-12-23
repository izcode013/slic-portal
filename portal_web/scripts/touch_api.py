"""TEMPORARY dev tool, remove before rig deployment.

On Unix, updates the mtime on ../slicbot_api.py so uvicorn --reload restarts.
On Windows, uvicorn's StatReload restarts by sending CTRL_C_EVENT to the shared
console/process group (which can kill php artisan dev / leave the API stopped),
so this script refuses to touch the file and returns a clear message instead.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

if sys.platform == "win32":
    sys.stderr.write(
        "Automatic API restart is disabled on Windows because uvicorn --reload "
        "sends CTRL_C_EVENT to the shared console and can leave the API stopped. "
        "Restart run_portal_web.bat manually.\n"
    )
    sys.exit(1)

target = Path(__file__).resolve().parents[2] / "slicbot_api.py"
os.utime(target, None)
