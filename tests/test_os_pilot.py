"""Synthetic observations exercise the rules, not the release candidate."""

import json
import sys
from datetime import date

import pytest

from scripts import os_pilot as pilot

SHA = "a" * 64
END = date(2026, 2, 1)


def sample(n=20):
    rows = [
        dict(
            system=f"unit-{i}",
            record=f"log-{i}",
            family=f"type-{i % 3}",
            diy=i == 0,
            independent=True,
            consent=True,
            first_install="unaided",
            started="2026-01-02",
            checked="2026-02-01",
            reboot=True,
            share=True,
            backup=True,
            restore=True,
            contents_match=True,
            blockers=[],
        )
        for i in range(n)
    ]
    return {"candidate": SHA, "systems": rows}


def test_boundary_and_denominator():
    data = sample()
    data["systems"][1]["first_install"] = "assisted"
    assert not pilot.evaluate(data, SHA, END)["problems"]
    data["systems"][2]["first_install"] = "abandoned"
    result = pilot.evaluate(data, SHA, END)
    assert (result["attempts"], result["completed"], result["unaided"]) == (20, 19, 18)
    assert len(result["problems"]) == 2


@pytest.mark.parametrize(
    "patch",
    [
        {"system": "unit-2"},
        {"system": []},
        {"diy": False},
        {"checked": "2026-01-31"},
        {"checked": "2026-02-02"},
        {"started": "2026-02-31"},
        {"started": 0},
        {"first_install": "failed"},
        {"first_install": {}},
        {"family": ""},
        {"record": None},
        {"record": "log-1"},
        {"consent": 1},
        {"independent": False},
        {"contents_match": False},
        {"restore": "yes"},
        {"blockers": ["boot"]},
        {"blockers": None},
    ],
)
def test_unverified_systems_cannot_pass(patch):
    data = sample()
    data["systems"][0].update(patch)
    assert pilot.evaluate(data, SHA, END)["problems"]


def test_repeated_family_and_identity():
    data = sample()
    for row in data["systems"]:
        row["family"] = "same"
    assert pilot.evaluate(data, SHA, END)["families"] == 1
    assert pilot.evaluate(data, SHA, END)["problems"]
    assert pilot.evaluate(data, "b" * 64, END)["problems"]
    assert pilot.evaluate({}, SHA, END)["problems"]


def test_only_aggregate_output(tmp_path, monkeypatch, capsys):
    path = tmp_path / "pilot.json"
    path.write_text(json.dumps(sample()))
    monkeypatch.setattr(sys, "argv", ["pilot", SHA, str(path)])
    assert pilot.main() == 0
    out = capsys.readouterr().out
    assert "unit-" not in out and "type-" not in out
    assert json.loads(out)["completed"] == 20
