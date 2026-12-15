"""Run the golden question cases against the real AI, using the app's own prompt code.

    python tests/golden/run_golden.py                  all cases in driller_tpc.yaml
    python tests/golden/run_golden.py --only d3        cases whose id starts with d3
    python tests/golden/run_golden.py --provider claude
    python tests/golden/run_golden.py --show-live      print the live values the AI is given

Read-only: it never talks to the PLC. The snapshot comes from the YAML file.
Exit code is 1 when any case fails, so it can run in a script.
"""
import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from slicbot import ai, config, prefs  # noqa: E402

FIXED_CLOCK = datetime(2026, 12, 2, 14, 30)  # the same clock line every run


def sentence_count(text: str) -> int:
    text = re.sub(r"[*_`#>]", "", text)
    text = re.sub(r"(?i)^\s*(yes|no)[.,!]\s*", "", text)  # a one-word Yes/No lead-in is not a sentence
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return len([p for p in parts if re.search(r"\w", p)])


def check(case: dict, res: dict) -> tuple[list[str], list[str]]:
    """Compare one AI result with the case. Returns (failures, warnings)."""
    answer, notes = res["answer"], res["tech_notes"]
    fails, warns = [], []
    flags = re.IGNORECASE | re.MULTILINE

    # What the Driller sees.
    for pattern in case.get("must_match", []):
        if not re.search(pattern, answer, flags):
            fails.append(f"missing: {pattern}")
    any_of = case.get("must_match_any", [])
    if any_of and not any(re.search(p, answer, flags) for p in any_of):
        fails.append("none of these matched: " + " | ".join(any_of))
    for pattern in case.get("must_not_match", []):
        if re.search(pattern, answer, flags):
            fails.append(f"should not contain: {pattern}")
    leaks = ai.plain_violations(answer)  # tag names, addresses, N5, mode 2, VFD, PLC, True/False...
    if leaks:
        fails.append("Driller answer has technical words: " + ", ".join(leaks))
    count = sentence_count(answer)
    if count > 3:
        fails.append(f"Driller answer has {count} sentences (limit 3)")
    if not answer.strip() or answer == ai.EMPTY_ANSWER:
        fails.append("empty answer")
    order = re.search(r"(?:^|[.!?]\s+)(?:yes|no)?[,.\s]*(turn|press|switch|set|put|change|use|wait|call|check|have)\b", answer, re.I)
    if order:
        fails.append(f"gives the driller an instruction ('{order.group(1)}'): explain, don't instruct")
    if re.search(r"don.t add up", answer, re.I):
        fails.append("uses the stock phrase \"the readings don't add up\"")
    if res.get("empty_retry"):
        warns.append("the first AI reply was empty, so it was asked again")
    if res.get("stripped"):
        fails.append("a sentence had to be stripped: the model kept using technical words")
    elif res.get("regenerated"):
        warns.append("the first reply had technical words, so it was regenerated once")

    # The technical notes kept for the electrician.
    if case.get("tech_notes_required", True) and not notes.strip():
        fails.append("no technical notes were returned")
    tech_any = case.get("tech_must_match_any", [])
    if tech_any and not any(re.search(p, notes, flags) for p in tech_any):
        fails.append("technical notes: none of these matched: " + " | ".join(tech_any))
    return fails, warns


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", default=str(Path(__file__).with_name("driller_tpc.yaml")))
    ap.add_argument("--only", default="", help="run cases whose id starts with this text")
    ap.add_argument("--provider", default="", help="grok or claude (default: the one chosen in Settings)")
    ap.add_argument("--show-live", action="store_true", help="print the live values text and stop")
    args = ap.parse_args()

    spec = yaml.safe_load(Path(args.file).read_text(encoding="utf-8"))
    role = spec["role"]
    snap = spec["snapshot"]
    live = ai.live_text(snap, now=FIXED_CLOCK)
    if args.show_live:
        print(live)
        return 0

    pack_path = config.PACKS_DIR / "TPC.md"
    pack_text = pack_path.read_text(encoding="utf-8")
    operator_path = config.PACKS_DIR / "TPC_operator.md"
    if operator_path.exists():
        pack_text += "\n\n" + operator_path.read_text(encoding="utf-8")
    provider = (args.provider or prefs.active_ai()).lower()
    cases = [c for c in spec["cases"] if c["id"].startswith(args.only)]
    print(f"{len(cases)} case(s), role={role}, provider={provider}, model={config.MODELS[provider]}, "
          f"prompt={ai.prompt_version(role)}\n")

    failed = 0
    cost = 0.0
    for case in cases:
        try:
            res = ai.ask(case["question"], pack_text, live, [], provider=provider, role=role)
        except Exception as e:  # service down, no credits, bad key
            failed += 1
            print(f"ERROR {case['id']}: {type(e).__name__}: {str(e)[:200]}\n")
            continue
        cost += res["cost_usd"]
        fails, warns = check(case, res)
        failed += bool(fails)
        print(f"{'FAIL' if fails else 'PASS'}  {case['id']}   ({res['latency_ms'] / 1000:.1f}s, "
              f"{res['tokens_in']} in / {res['tokens_out']} out)")
        print(f"  Q: {case['question']}")
        print("  Driller sees: " + res["answer"].strip().replace("\n", "\n     "))
        print("  Technical details: " + (res["tech_notes"].strip().replace("\n", "\n     ") or "(none)"))
        print("  Expected: " + " ".join(str(case["expected"]).split()))
        for f in fails:
            print(f"  ! {f}")
        for w in warns:
            print(f"  ~ {w}")
        print()
    print(f"{len(cases) - failed} passed, {failed} failed, about ${cost:.3f}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
