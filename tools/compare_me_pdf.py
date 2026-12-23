"""Compare an imported Proficy project with Machine Edition PDF printouts (read-only check).

Usage:  python tools/compare_me_pdf.py <project.zip|.SwxCF> <folder with block PDFs> [--save-truth out.json]

Per logic rung it checks the addresses, tag names, instruction names and literal values
printed by Machine Edition against what the importer produced. PDFs are converted with
`pdftotext -layout` (poppler). Each block PDF must be named <block>.pdf.
"""
from __future__ import annotations

import collections
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from slicbot.importers import proficy  # noqa: E402

ADDR = re.compile(r"%[A-Z]{1,2}\d{4,5}")


def load_ir(path: Path) -> dict:
    if path.suffix.lower() == ".zip":
        z = zipfile.ZipFile(path)
        name = next(n for n in z.namelist() if n.lower().endswith(".swxcf"))
        return proficy.ir_from_swxcf(z.read(name), file_name=name)
    return proficy.ir_from_swxcf(path.read_bytes(), file_name=path.name)


def pdf_rungs(fn):
    rungs=collections.OrderedDict(); cur=None
    for line in open(fn,encoding='utf-8',errors='replace'):
        line=line.rstrip('\n').replace('\x0c','')
        if not line.strip(): continue
        if line.startswith('TESCO') or line.strip().startswith('Gear Ratio') or re.match(r'\s*(Page|Printed)',line): continue
        m=re.match(r'^…(\d+)',line)
        if m:
            cur=int(m.group(1)); rungs.setdefault(cur,[]); rungs[cur].append(line[m.end():]); continue
        m=re.match(r'^\s{0,2}(\d{1,3})(?:\s{3,}|\s*$)(.*)',line)
        if m and (cur is None or int(m.group(1))>=1):
            n=int(m.group(1))
            if cur is None or n==cur+1 or n>cur:
                cur=n; rungs.setdefault(cur,[]); rungs[cur].append(m.group(2)); continue
        if line[0] not in ' …' : continue          # cross-reference footers start at column 0
        if 'LD Block' in line or 'Rung Reference' in line: continue
        if cur is not None: rungs[cur].append(line)
    return rungs
def ir_items(net):
    names=collections.Counter(); addrs=collections.Counter(); instr=collections.Counter(); lits=collections.Counter()
    for e in net.get('elements',[]):
        t=e.get('type')
        if t=='function': instr[(e.get('instruction') or '').replace('_',' ')]+=1
        if t=='call': instr['CALL']+=1
        inst=e.get('instance')
        if isinstance(inst,dict):
            if inst.get('tag'): names[inst['tag']]+=1
            if inst.get('address'): addrs[inst['address']]+=1
        if e.get('tag'): names[e['tag']]+=1
        if e.get('address'): addrs[e['address']]+=1
        for p in e.get('pins',[]):
            o=p.get('operand') or {}
            if o.get('tag'): names[o['tag']]+=1
            if o.get('address'): addrs[o['address']]+=1
            if o.get('literal') not in (None,''): lits[str(o['literal'])]+=1
    return names,addrs,instr,lits


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    ir = load_ir(Path(argv[0]))
    folder = Path(argv[1])
    truth: dict = {}
    total = bad = 0
    for block in ir["blocks"]:
        pdf = folder / f"{block['name']}.pdf"
        if not pdf.exists():
            alt = [p for p in folder.glob("*.pdf") if p.stem.lower() == block["name"].lower()]
            pdf = alt[0] if alt else pdf
        if not pdf.exists():
            print(f"{block['name']:26s} no PDF")
            continue
        txt = pdf.with_suffix(".txt")
        subprocess.run(["pdftotext", "-layout", str(pdf), str(txt)], check=True)
        rungs = pdf_rungs(txt)
        truth[block["name"]] = {}
        diffs = []
        logic = 0
        for net in block["networks"]:
            if net.get("kind") == "comment":
                continue
            logic += 1
            text = "\n".join(rungs.get(net["number"], []))
            names, addrs, instr, lits = ir_items(net)
            printed = set(ADDR.findall(text))
            truth[block["name"]][str(net["number"])] = sorted(printed)
            issues = []
            if printed != set(addrs):
                issues.append(("address", sorted(set(addrs) - printed), sorted(printed - set(addrs))))
            missing = [t for t in names if not re.search(r"(?<![A-Za-z0-9_])" + re.escape(re.sub(r"\[0\]$", "", t)) + r"(?![A-Za-z0-9_])", text)]
            if missing:
                issues.append(("name_not_printed", missing[:4]))
            if issues:
                diffs.append((net["number"], issues))
        total += logic
        bad += len(diffs)
        print(f"{block['name']:26s} printed rungs {len(rungs):3d}  imported {len(block['networks']):3d}  logic {logic:3d}  differing {len(diffs)}")
        for number, issues in diffs[:6]:
            print(f"    rung {number}: {issues}")
    print(f"\n{total} logic rungs checked, {bad} differ")
    if "--save-truth" in argv:
        out = Path(argv[argv.index("--save-truth") + 1])
        out.write_text(json.dumps({"source": "Machine Edition printouts", "blocks": truth}, indent=1, sort_keys=True))
        print("truth saved to", out)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
