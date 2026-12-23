"""The SLICBOT portal guide must not drift from the portal: every UI label it names must still exist in the portal source."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GUIDE = ROOT / "slicbot" / "portal_guide.md"
JS = ROOT / "portal_web" / "resources" / "js"


def _labels() -> list[str]:
    m = re.search(r"<!--\s*ui-labels:\s*(.*?)\s*-->", GUIDE.read_text(encoding="utf-8"))
    assert m, "portal_guide.md must start with a <!-- ui-labels: ... --> line"
    return [x.strip() for x in m.group(1).split("|") if x.strip()]


def test_guide_has_labels():
    assert len(_labels()) >= 10


@pytest.mark.skipif(not JS.is_dir(), reason="portal_web is not in this checkout")
def test_every_guide_label_exists_in_the_portal():
    source = "\n".join(p.read_text(encoding="utf-8", errors="ignore")
                       for ext in ("*.tsx", "*.ts") for p in JS.rglob(ext))
    missing = [x for x in _labels() if x not in source]
    assert not missing, (
        "These labels are in slicbot/portal_guide.md but no longer in the portal: " + ", ".join(missing)
        + ". Update the guide (and its ui-labels line) to the new wording.")
