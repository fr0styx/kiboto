"""Resource and UI evidence must be complete for the exact OS candidate."""

import json
import sys

import pytest

from scripts import os_qualification as q

SHA = "1" * 64


def complete():
    hw = {
        "values": {
            **q.LIMITS,
            "duration_seconds": 300,
            "viewers": 0,
            "viewers_observed": True,
            "restarted": False,
            "spawns_counted": True,
            "processes": 1,
            "backend_sampled": True,
        },
        "pass": dict.fromkeys(q.LIMITS, True),
    }
    report = q.worksheet(SHA, hw)
    for lang in report["ui"].values():
        lang.update(translated=True, first_load_kb=220)
        for view in q.VIEWS:
            lang[view] = dict.fromkeys(lang[view], True)
    return report


def test_all_views_required():
    assert q.gaps(complete(), SHA) == []
    for lang in q.LANGUAGES:
        for view in q.VIEWS:
            report = complete()
            del report["ui"][lang][view]
            assert f"{lang} {view} axe" in q.gaps(report, SHA)
    assert q.gaps(None, SHA) == ["candidate"]
    assert q.gaps(complete(), "2" * 64) == ["candidate"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("idle-cpu", 1.01),
        ("spawns_counted", False),
        ("duration_seconds", 299),
        ("processes", 0),
        ("processes", True),
        ("backend_sampled", False),
        ("backend_sampled", None),
        ("viewers_observed", False),
        ("viewers_observed", None),
        ("viewers", True),
        ("viewers", 1),
        ("restarted", True),
        ("backend-memory", 0),
        ("backend-memory", 301),
        ("wakeups", -1),
        ("idle-cpu", float("nan")),
        ("spawns", "1"),
    ],
)
def test_bad_sample_even_if_marked_good(key, value):
    report = complete()
    report["hardware"]["values"][key] = value
    assert q.gaps(report, SHA)


def test_skips_and_missing_fields():
    report = complete()
    report["hardware"]["pass"]["idle-cpu"] = None
    report["ui"]["zh"]["translated"] = "yes"
    report["ui"]["es"]["first_load_kb"] = 221.1
    assert set(q.gaps(report, SHA)) == {"idle-cpu", "zh text", "es first load"}


def test_private_worksheet(tmp_path, monkeypatch, capsys):
    src = tmp_path / "sample.json"
    dest = tmp_path / "private.json"
    src.write_text(json.dumps(complete()["hardware"]))
    monkeypatch.setattr(sys, "argv", ["check", SHA, str(src), "--prepare", str(dest)])
    assert q.main() == 0
    with pytest.raises(SystemExit):
        q.main()
    monkeypatch.setattr(sys, "argv", ["check", SHA, str(dest)])
    assert q.main() == 1
    dest.write_text(json.dumps(complete()))
    assert q.main() == 0
    assert "220" not in capsys.readouterr().out
