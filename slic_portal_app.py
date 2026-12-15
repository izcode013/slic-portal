"""SLIC Portal — SLICBOT technician template + fleet board.

Run: streamlit run slic_portal_app.py --server.port 8502
"""
import os
from pathlib import Path

# Must be set before app.py runs set_page_config / require_access.
os.environ["SLIC_PORTAL"] = "1"

import runpy

runpy.run_path(str(Path(__file__).resolve().parent / "app.py"), run_name="__main__")
