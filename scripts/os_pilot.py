"""Evaluate a private Kiboto OS pilot log. Print aggregate counts only."""

import argparse
import json
import re
from datetime import UTC, date, datetime
from pathlib import Path

if __package__:
    from .os_qualification import candidate_id, object_or_empty
else:
    from os_qualification import candidate_id, object_or_empty


def day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def label(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", value))


def evaluate(data, candidate, today=None):
    """One row per independent system. Failed starts remain in the denominator."""
    today = today or datetime.now(UTC).date()
    data = object_or_empty(data)
    rows = data.get("systems")
    if not candidate_id(candidate) or data.get("candidate") != candidate or not isinstance(rows, list):
        return {"problems": ["candidate or pilot format"]}
    seen = set()
    records = set()
    families = set()
    problems = set()
    complete = unaided = 0
    diy = False
    for value in rows:
        row = object_or_empty(value)
        code = row.get("system")
        if not label(code) or code in seen:
            problems.add("missing or duplicate system")
            continue
        seen.add(code)
        if row.get("consent") is not True or row.get("independent") is not True:
            problems.add("consent or independence unconfirmed")
            continue
        if row.get("blockers") != []:
            problems.add("open or unreviewed incident")
        start = day(row.get("started"))
        if not start or start > today:
            problems.add("invalid start date")
            continue
        outcome = row.get("first_install")
        if outcome not in ("unaided", "assisted", "failed", "abandoned"):
            problems.add("unknown outcome")
            continue
        fields = ("reboot", "share", "backup", "restore", "contents_match")
        if any(row.get(field) is not None and row.get(field) is not True for field in fields):
            problems.add("incomplete recovery checks")
        end = day(row.get("checked"))
        if row.get("checked") not in (None, "") and (not end or end > today or end < start):
            problems.add("invalid check date")
            continue
        if outcome == "unaided":
            unaided += 1
        if outcome in ("failed", "abandoned"):
            continue
        family = row.get("family")
        if not end or end > today or (end - start).days < 30:
            continue
        if not label(family) or type(row.get("diy")) is not bool or not label(row.get("record")):
            problems.add("incomplete hardware evidence")
            continue
        if any(row.get(key) is not True for key in fields):
            problems.add("incomplete recovery checks")
            continue
        if row["record"] in records:
            problems.add("duplicate evidence")
            continue
        records.add(row["record"])
        families.add(family)
        diy = diy or row["diy"]
        complete += 1
    if complete < 20:
        problems.add("fewer than 20 completed 30-day observations")
    if len(families) < 3 or not diy:
        problems.add("need three hardware families including a DIY system")
    if unaided * 100 < 95 * len(rows):
        problems.add("under 95 percent unaided first installs")
    return {
        "attempts": len(rows),
        "completed": complete,
        "families": len(families),
        "unaided": unaided,
        "problems": sorted(problems),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", help="ISO SHA-256")
    parser.add_argument("log", type=Path)
    args = parser.parse_args()
    try:
        data = json.loads(args.log.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        parser.error("Cannot read the private pilot log")
    result = evaluate(data, args.candidate)
    print(json.dumps(result))
    return int(bool(result["problems"]))


if __name__ == "__main__":
    raise SystemExit(main())
