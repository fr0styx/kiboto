"""The nightly compares the same benchmark and never prints held-out answers."""

import json
from pathlib import Path

import pytest

from tests.rag_eval import answer_review, compare


def _row(num, *, hit=True, correct=False, unanswerable=False):
    return dict(
        id=f"qa-{num:03}",
        question="private question",
        expected=["private answer"],
        split="heldout",
        lang="de",
        answer="private text",
        relevant=[] if unanswerable else ["private source"],
        sources=["private source"] if hit else [],
        auto_correct=correct,
        unanswerable=unanswerable,
    )


def test_classifies_failures_without_leaking_questions_or_heldout_ids(tmp_path, capsys):
    now = [_row(1), _row(2, hit=False), _row(3, unanswerable=True), _row(4, correct=True)]
    then = [_row(4), _row(3, unanswerable=True), _row(2, correct=True), _row(1, correct=True)]
    paths = [tmp_path / "now.json", tmp_path / "then.json"]
    for path, rows in zip(paths, (now, then), strict=True):
        path.write_text(json.dumps(rows))
    answer_review.main([str(paths[0])])
    answer_review.main([str(p) for p in paths])
    out = capsys.readouterr().out
    assert "private" not in out and "qa-" not in out
    assert "Missing expected sources | 1" in out
    assert "Expected sources present | 1" in out
    assert "Missed refusals | 1" in out
    assert "New misses, same sources | 1" in out
    assert "New misses, changed sources | 1" in out
    assert "Recovered | 1" in out


@pytest.mark.parametrize("old", [[], [_row(1), _row(1)], [_row(3)], [dict(_row(1), question="changed")]])
def test_rejects_incomparable_recordings(old):
    with pytest.raises(ValueError):
        answer_review.render([_row(1)], old)


def test_diagnostics_cannot_turn_a_missing_or_regressed_result_green():
    base = {"answers": {"model": "a", "accuracy": 0.948}}
    assert compare.drops({}, base, 0.02)
    assert compare.drops({"answers": {"model": "a", "accuracy": 0.918}}, base, 0.02)
    assert not compare.drops({"answers": {"model": "a", "accuracy": 0.929}}, base, 0.02)


def _complete_rows():
    qa = answer_review.load_qa()
    rows = [
        {
            "id": q["id"],
            "question": q["question"],
            "lang": q["lang"],
            "split": q["split"],
            "unanswerable": bool(q.get("unanswerable")),
            "expected": q.get("answer_any", []),
            "expected_all": q.get("answer_all", []),
            "relevant": q.get("relevant", []),
            "answer": "synthetic",
            "sources": [],
            "auto_correct": True,
            "faithful": None if q.get("unanswerable") else 100,
        }
        for q in qa
    ]
    return rows


def test_gated_answer_evidence(tmp_path):
    rows = _complete_rows()
    measured = {"p50_ms": 10, "p95_ms": 30, "measured": len(rows), "missing": 0}
    good = dict(model="Qwen", accuracy=1.0, first_token=measured, **answer_review.faithfulness(rows))
    baseline, result, recording = (tmp_path / name for name in ("baseline", "result", "recording"))
    args = [str(result), str(baseline), "--answer-rows", str(recording), "--first-token-p95-ms", "120000"]

    answerable_cases = [q for q in answer_review.load_qa() if not q.get("unanswerable")]
    manifest = answer_review.cohort_manifest(answerable_cases)

    def save_answers(path, summary):
        if path == baseline:
            summary = {"cohort": manifest, **summary}
        path.write_text(json.dumps({"answers": summary}))

    save_answers(result, good)
    recording.write_text(json.dumps(rows))
    assert compare.main(args) == 1
    for invalid in (None, dict(manifest, sha256="changed"), dict(manifest, ids=["qa-001"] * 98)):
        save_answers(baseline, dict(good, cohort=invalid))
        assert compare.main(args) == 1
    save_answers(baseline, good)
    assert compare.main(args) == 0
    for field in ("model", "faithfulness", "fully_supported", "faithfulness_scored", "first_token", "accuracy"):
        save_answers(result, {k: v for k, v in good.items() if k != field})
        assert compare.main(args) == 1
    for timing in ({"p95_ms": None}, {"p95_ms": 0}, {"p50_ms": -1}, {"measured": 1}, {"missing": 1}):
        save_answers(result, dict(good, first_token=measured | timing))
        assert compare.main(args) == 1
    for bad in ({"model": "Phi"}, {"faithfulness": 0.999}, {"faithfulness_scored": 0}, {"accuracy": float("nan")}):
        save_answers(result, good | bad)
        assert compare.main(args) == 1
    assert not compare.drops({"answers": dict(good, model="Phi", accuracy=0)}, {"answers": good}, 0.02)
    save_answers(result, good)
    for broken in (
        [],
        rows[:-1],
        rows + [rows[0]],
        [dict(rows[0], question="altered"), *rows[1:]],
        [dict(rows[0], faithful=None), *rows[1:]],
    ):
        recording.write_text(json.dumps(broken))
        assert compare.main(args) == 1
    # Nulling all but one score must not pass even when the summary matches the rows.
    save_answers(
        baseline, dict(good, faithfulness_scored=97, cohort=answer_review.cohort_manifest(answerable_cases[:97]))
    )
    for count, code in ((1, 1), (96, 1), (97, 0), (98, 0)):
        partial = [dict(r, faithful=None) for r in rows]
        answerable = [r for r in partial if not r["unanswerable"]]
        for r in answerable[:count]:
            r["faithful"] = 100
        recording.write_text(json.dumps(partial))
        save_answers(result, good | answer_review.faithfulness(partial))
        assert compare.main(args) == code
    for invalid in (None, 0, True, 99):
        save_answers(baseline, dict(good, faithfulness_scored=invalid))
        assert compare.main(args) == 1
    save_answers(baseline, good)
    recording.unlink()
    assert compare.main(args) == 1


def test_added_answer_cannot_mask_a_nightly_regression(tmp_path, capsys):
    baseline = Path(answer_review.__file__).with_name("baseline_nightly_answers.json")
    base = json.loads(baseline.read_text())
    rows = _complete_rows()
    original = [r for r in rows if r["id"] in base["answers"]["cohort"]["ids"]]
    assert len(original) == 97
    result, recording = tmp_path / "result", tmp_path / "rows"
    args = [str(result), str(baseline), "--answer-rows", str(recording)]

    def check():
        answered = [r for r in rows if not r["unanswerable"]]
        summary = json.loads(baseline.read_text())["answers"] | answer_review.faithfulness(answered)
        summary.pop("cohort")
        summary["first_token"]["measured"] = len(rows)
        summary["accuracy"] = round(sum(r["auto_correct"] for r in answered) / len(answered), 3)
        result.write_text(json.dumps({"answers": summary}))
        recording.write_text(json.dumps(rows))
        return compare.main(args)

    assert check() == 0
    for row in original[78:]:
        row["faithful"] = 50
    assert answer_review.faithfulness(rows)["fully_supported"] == 0.806
    assert check() == 1
    assert "fully_supported: 0.825 -> 0.804" in capsys.readouterr().out
    for row in original:
        row["faithful"] = 100
    original[0]["faithful"] = None
    assert check() == 1
    original[0]["faithful"] = 100
    for row in original[:7]:
        row["auto_correct"] = False
    assert check() == 0  # 90/97 rounds to 0.928, exactly at the allowed two-point drop.
    original[7]["auto_correct"] = False
    assert check() == 1
    assert "baseline cohort answers accuracy: 0.948 -> 0.918" in capsys.readouterr().out
