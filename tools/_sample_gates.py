"""Print layout results for every LD block in the hydraulics sample."""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from slicbot.importers.proficy import ir_from_swxcf

z = zipfile.ZipFile(ROOT / "plc_programs" / "samples" / "Akita28_Hydraulics_v108.zip")
data = z.read(next(n for n in z.namelist() if n.lower().endswith(".swxcf")))
ir = ir_from_swxcf(data)
print("block\trungs\tlayout\twarning\tfailed")
for block in ir["blocks"]:
    if not block.get("grid"):
        continue
    failed = [
        f"{g['name']}: {g['detail']}"
        for g in block.get("gates") or []
        if not g.get("pass")
    ]
    print(
        f"{block.get('key')}\t{len(block.get('networks') or [])}\t"
        f"{block.get('layout_source')}\t{block.get('warning') or ''}\t{'; '.join(failed)}"
    )
print("summary", ir.get("import_summary"))
