"""Explain nightly misses without changing scores, rerunning the model or exposing test cases.

Compare two eval-answer-rows.json artifacts from the same model, newest file first:
    python -m tests.rag_eval.answer_review current.json prior.json
"""

import argparse
import hashlib
import json
import math
from pathlib import Path

from tests.rag_eval.run_eval import faithfulness, load_qa

CASE_FIELDS = ("question", "expected", "expected_all", "unanswerable", "relevant", "lang", "split")


def _index(rows):
    by_id = {}
    for row in rows:
        if row["id"] in by_id or type(row["auto_correct"]) is not bool:
            raise ValueError("Duplicate case or invalid verdict")
        by_id[row["id"]] = row
    if not by_id:
        raise ValueError("No answers recorded")
    return by_id


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


class GroundingCoverageError(ValueError):
    """Scores are valid but cover fewer answers than the baseline."""


def cohort_manifest(cases):
    """Pin the answerable cases at the baseline commit, including expectations and split."""
    return {
        "ids": [q["id"] for q in cases],
        "sha256": hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest(),
    }


def check_nightly(now, base, rows):
    """Reject incomplete evidence for the gated nightly model before comparing scores."""
    current, prior = now.get("answers"), base.get("answers")
    if not current or not prior or not prior.get("model") or current.get("model") != prior["model"]:
        raise ValueError("Expected scored answers for the baseline model")
    for result in (current, prior):
        for key in ("accuracy", "faithfulness", "fully_supported"):
            value = result.get(key)
            if not _number(value) or not 0 <= value <= 1:
                raise ValueError(f"Missing or invalid {key}")
        ft = result.get("first_token") or {}
        median, p95 = ft.get("p50_ms"), ft.get("p95_ms")
        if not _number(median) or not _number(p95) or not 0 < median <= p95:
            raise ValueError("Missing or invalid first-token percentiles")
    by_id = _index(rows)
    cases = load_qa()
    if by_id.keys() != {q["id"] for q in cases}:
        raise ValueError("Incomplete answer rows")
    ft = current["first_token"]
    for key, expected in (("measured", len(cases)), ("missing", 0)):
        if type(ft.get(key)) is not int or ft[key] != expected:
            raise ValueError("Incomplete first-token measurements")
    for q in cases:
        r = by_id[q["id"]]
        if (
            any(q[k] != r[k] for k in ("question", "lang", "split"))
            or r["unanswerable"] is not bool(q.get("unanswerable"))
            or r["expected"] != (q.get("answer_any") or [])
            or r["expected_all"] != (q.get("answer_all") or [])
            or r["relevant"] != (q.get("relevant") or [])
            or not isinstance(r["answer"], str)
            or not isinstance(r["sources"], list)
        ):
            raise ValueError("Answer rows differ from the benchmark")
        score = r["faithful"]
        if score is not None and not (_number(score) and 0 <= score <= 100):
            raise ValueError("Invalid grounding score")
    answerable = [r for r in rows if not r["unanswerable"]]
    # The scorer excludes answers with no checkable sentence.
    scores = faithfulness(answerable)
    if type(current.get("faithfulness_scored")) is not int or any(current.get(k) != v for k, v in scores.items()):
        raise ValueError("Missing or inconsistent faithfulness scores")
    if current["accuracy"] != round(sum(r["auto_correct"] for r in answerable) / len(answerable), 3):
        raise ValueError("Answer accuracy differs from the recorded verdicts")
    # A new answerable question must never make up for a lost score or a
    # regression on the original benchmark. Keep full-run checks as well.
    required = prior.get("faithfulness_scored")
    manifest = prior["cohort"]
    ids = manifest["ids"]
    original = {q["id"]: q for q in cases if not q.get("unanswerable")}
    if (
        type(required) is not int
        or not 0 < required == len(ids) == len(set(ids))
        or cohort_manifest([original[i] for i in ids]) != manifest
    ):
        raise ValueError("Answerable cases differ from the baseline")
    matched = [by_id[i] for i in ids]
    comparable = faithfulness(matched)
    if comparable["faithfulness_scored"] < required:
        raise GroundingCoverageError(
            f"Grounding scored {comparable['faithfulness_scored']} baseline answers, baseline requires {required}"
        )
    comparable["accuracy"] = round(sum(r["auto_correct"] for r in matched) / required, 3)
    return {"model": current["model"], **comparable}


def render(rows, earlier=None):
    current = _index(rows)
    failed = [r for r in rows if not r["auto_correct"] and not r["unanswerable"]]
    misses = sum(not set(r["relevant"]).issubset(r["sources"]) for r in failed)
    result = {
        "Answerable questions": sum(not r["unanswerable"] for r in rows),
        "Missing expected sources": misses,
        "Expected sources present": len(failed) - misses,
        "Missed refusals": sum(r["unanswerable"] and not r["auto_correct"] for r in rows),
    }
    if earlier is not None:
        old = _index(earlier)
        if current.keys() != old.keys() or any(
            case.get(k) != old[i].get(k) for i, case in current.items() for k in CASE_FIELDS
        ):
            raise ValueError("Question sets or expected answers differ")
        new = [r for r in failed if old[r["id"]]["auto_correct"]]
        changed = sum(r["sources"] != old[r["id"]]["sources"] for r in new)
        result["New misses, same sources"] = len(new) - changed
        result["New misses, changed sources"] = changed
        result["Recovered"] = sum(
            not r["unanswerable"] and r["auto_correct"] and not old[i]["auto_correct"] for i, r in current.items()
        )
    lines = ["### Answer review", "", "| Answer checks | Count |", "|---|---:|"]
    lines.extend(f"| {title} | {n} |" for title, n in result.items())
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("current", type=Path)
    parser.add_argument("previous", type=Path, nargs="?")
    args = parser.parse_args(argv)
    rows = json.loads(args.current.read_text(encoding="utf-8"))
    prior = json.loads(args.previous.read_text(encoding="utf-8")) if args.previous else None
    print(render(rows, prior))


if __name__ == "__main__":
    main()
