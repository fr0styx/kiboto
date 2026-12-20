"""Keep a release decision and a distinct acceptance check for each pending OS feature."""

import json
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"


def test_each_unconfirmed_os_feature_has_an_explicit_qualification_plan():
    matrix = json.loads((DOCS / "feature-matrix.json").read_text(encoding="utf-8"))
    pending = {f["name"] for group in matrix["groups"] for f in group["features"] if f["os"] == "check"}
    lines = (DOCS / "OS_QUALIFICATION.md").read_text(encoding="utf-8").splitlines()
    rows = [line.strip("|").split(" | ") for line in lines if line.startswith("| Q")]
    assert len(rows) == len(pending)
    assert len({row[0] for row in rows}) == len(rows)
    assert {row[1] for row in rows} == pending
    assert len({row[-1] for row in rows}) == len(rows)
    for key, _, team, tier, check in rows:
        assert key.strip().startswith("Q") and key.strip()[1:].isdigit()
        assert team and tier in {"Required", "Preview"}
        assert len(check.split()) >= 6
