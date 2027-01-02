"""All records here are fixtures. A passing review can never launch a release."""

import json
import sys
from datetime import UTC, datetime

import pytest

from scripts import os_release_check as gate
from tests.test_os_pilot import sample
from tests.test_os_resources import complete

SHA = "a" * 64
REV = "d" * 40


@pytest.fixture(autouse=True)
def fixed_date(monkeypatch):
    monkeypatch.setattr(gate, "_now", lambda: datetime(2026, 3, 7, 12, tzinfo=UTC))


def bundle():
    review = gate.blank(SHA)
    review.update(revision=REV, blockers=[], reviewer="qa")
    review["nightlies"] = [
        dict(
            day=f"2026-03-0{i}",
            revision=REV,
            record=str(100 + i),
            scheduled=True,
            passed=True,
            workflow="os-candidate.yml",
            candidate=SHA,
            image="sha256:" + "b" * 64,
            base="sha256:" + "c" * 64,
            checks=["install", "upgrade", "secure-boot", "published"],
        )
        for i in range(1, 8)
    ]
    review["first_share"] = [
        dict(operator=f"person-{i}", unaided=i != 0, wrong_disk=False, false_confidence=False) for i in range(6)
    ]
    for key in gate.CHECKS:
        review["checks"][key] = {"passed": True, "record": key}
    for key, row in review["features"].items():
        row.update(record=key.lower(), passed=True, limitation_published=True, fallback_published=True)
    return review, dict(complete(), candidate=SHA), sample()


def test_skipped_night_cannot_be_replaced_by_an_older_success():
    review, hw, obs = bundle()
    # Seven distinct successful dates ending today, but no run on March 3.
    review["nightlies"][:3] = [
        dict(row, day=day)
        for row, day in zip(review["nightlies"], ["2026-02-28", "2026-03-01", "2026-03-02"], strict=False)
    ]
    assert gate.evaluate(SHA, review, hw, obs) == ["seven scheduled nights"]


def test_missing_evidence_cannot_authorize_release():
    assert gate.evaluate(SHA, *bundle()) == []
    assert gate.evaluate(SHA, *([None] * 3)) == ["candidate"]
    assert gate.evaluate(SHA, gate.blank(SHA), {}, {})
    for key in gate.CHECKS:
        review, hw, obs = bundle()
        review["checks"][key] = None
        assert gate.evaluate(SHA, review, hw, obs) == [key]


@pytest.mark.parametrize(
    "change",
    [
        {"day": "2026-01-09"},
        {"day": "2026-01-01"},
        {"revision": "b" * 40},
        {"scheduled": False},
        {"candidate": "b" * 64},
        {"workflow": "os-nightly.yml"},
        {"image": "sha256:" + "d" * 64},
        {"base": "sha256:" + "d" * 64},
        {"base": "sha256:" + "b" * 64},
        {"image": "sha256:bad"},
        {"base": None},
        {"checks": ["install", "upgrade", "published"]},
        {"passed": 1},
        {"record": "101"},
        {"record": "run-3"},
        {"record": "00103"},
        {"record": "0"},
        {"record": 103},
        {"record": "1" * 20},
        {"day": "2026-03-04"},
        {"day": "2026-03-02"},
    ],
)
def test_nightly_identity_and_continuity(change):
    review, hw, obs = bundle()
    review["nightlies"][2].update(change)
    assert gate.evaluate(SHA, review, hw, obs) == ["seven scheduled nights"]


@pytest.mark.parametrize(
    "change", [{"operator": "person-0"}, {"wrong_disk": True}, {"unaided": False}, {"false_confidence": True}]
)
def test_independent_first_share(change):
    review, hw, obs = bundle()
    review["first_share"][1].update(change)
    assert gate.evaluate(SHA, review, hw, obs) == ["first share study"]


def test_missing_scope_failed_preview_and_unreviewed_blockers():
    review, hw, obs = bundle()
    review["blockers"] = None
    review["reviewer"] = ""
    required = next(k for k, v in gate.scope().items() if v == "Required")
    preview = next(k for k, v in gate.scope().items() if v == "Preview")
    del review["features"][required]
    review["features"][preview]["limitation_published"] = False
    assert set(gate.evaluate(SHA, review, hw, obs)) == {
        required,
        preview,
        "missing reviewer",
        "open or unreviewed blockers",
    }


def test_gate_is_read_only_and_aggregates_by_digest(tmp_path, monkeypatch, capsys):
    args = ["os_release_check", SHA, str(tmp_path)]
    monkeypatch.setattr(sys, "argv", args + ["--prepare"])
    assert gate.main() == 0
    with pytest.raises(SystemExit):
        gate.main()
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit):
        gate.main()
    for key, record in zip(("review", "resources", "pilot"), bundle(), strict=True):
        (tmp_path / f"{key}.json").write_text(json.dumps(record))
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    assert gate.main() == 0
    assert "human review" in capsys.readouterr().out
    assert before == {p: p.read_bytes() for p in tmp_path.iterdir()}
    (tmp_path / "pilot.json").write_text("{}")
    assert gate.main() == 1
    assert "HOLD" in capsys.readouterr().out


def test_scheduled_week_must_be_current(monkeypatch):
    monkeypatch.setattr(gate, "_now", lambda: datetime(2026, 3, 8, 2, 39, tzinfo=UTC))
    assert gate.evaluate(SHA, *bundle()) == []
    monkeypatch.setattr(gate, "_now", lambda: datetime(2026, 3, 8, 2, 40, tzinfo=UTC))
    assert gate.evaluate(SHA, *bundle()) == ["seven scheduled nights"]


def test_preview_fallback_is_required():
    review, hw, obs = bundle()
    code = next(k for k, v in gate.scope().items() if v == "Preview")
    del review["features"][code]["fallback_published"]
    assert gate.evaluate(SHA, review, hw, obs) == [code]


@pytest.mark.parametrize(
    "patch",
    [
        {"checked": "2026-04-01"},
        {"checked": "bad"},
        {"checked": None, "restore": False},
        {"checked": "2026-01-07", "contents_match": False},
    ],
)
def test_extra_system_must_not_hide_a_failed_recovery(patch):
    review, hw, _ = bundle()
    obs = sample(21)
    obs["systems"][-1].update(patch)
    assert gate.evaluate(SHA, review, hw, obs)
