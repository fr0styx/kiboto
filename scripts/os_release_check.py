"""Read-only OS beta-exit review. No network calls, tag changes or promotion."""

import argparse
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

if __package__:
    from . import os_pilot as pilot
    from . import os_qualification as resources
else:
    import os_pilot as pilot
    import os_qualification as resources


REGISTER = Path(__file__).resolve().parents[1] / "docs/OS_QUALIFICATION.md"
CHECKS = (
    "regression",
    "installer_signature",
    "published_iso_boot",
    "bare_metal_restore",
    "database_recovery",
    "rebuild",
    "cooling_sleep_ups",
    "upgrade_rollback",
    "withdrawal",
    "compatibility",
    "known_limitations",
    "support_contact",
)


def scope():
    rows = {}
    for line in REGISTER.read_text(encoding="utf-8").splitlines():
        if line.startswith("| Q"):
            code, _, _, tier, _ = (s.strip() for s in line.strip("|").split(" | "))
            if code in rows or tier not in ("Required", "Preview"):
                raise ValueError("Invalid register")
            rows[code] = tier
    if not rows:
        raise ValueError("No feature reviews")
    return rows


def blank(candidate):
    return {
        "candidate": candidate,
        "revision": None,
        "checks": dict.fromkeys(CHECKS),
        "features": {name: {"scope": tier, "record": None} for name, tier in scope().items()},
        "nightlies": [],
        "first_share": [],
        "blockers": None,
        "reviewer": None,
    }


def reviewed(value):
    row = resources.object_or_empty(value)
    return row.get("passed") is True and pilot.label(row.get("record"))


def clean_week(rows, revision, candidate, today):
    if not isinstance(revision, str) or not re.fullmatch("[0-9a-f]{40}", revision):
        return False
    if not isinstance(rows, list) or len(rows) != 7:
        return False
    runs = set()
    pins = set()
    for index, row in enumerate(rows):
        if not reviewed(row) or row.get("revision") != revision or row.get("scheduled") is not True:
            return False
        if row.get("workflow") != "os-candidate.yml" or row.get("candidate") != candidate:
            return False
        if row.get("checks") != ["install", "upgrade", "secure-boot", "published"]:
            return False
        image, base = row.get("image"), row.get("base")
        if image == base or not all(
            isinstance(d, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", d) for d in (image, base)
        ):
            return False
        pins.add((image, base))
        if row.get("day") != (today - timedelta(days=6 - index)).isoformat():
            return False
        if not re.fullmatch(r"[1-9][0-9]{0,18}", row["record"]):
            return False
        runs.add(row["record"])
    return len(pins) == 1 and len(runs) == 7


def first_share(rows):
    if not isinstance(rows, list) or len(rows) < 6:
        return False
    seen = set()
    successes = 0
    for item in rows:
        row = resources.object_or_empty(item)
        ident = row.get("operator")
        if not pilot.label(ident) or ident in seen or type(row.get("unaided")) is not bool:
            return False
        if row.get("wrong_disk") is not False or row.get("false_confidence") is not False:
            return False
        seen.add(ident)
        successes += row["unaided"]
    return successes * 6 >= len(rows) * 5


def _now():
    return datetime.now(UTC)


def evaluate(candidate, review, hardware, observations):
    now = _now()
    today = now.date()
    # Nightly is scheduled at 02:40 UTC (.github/workflows/os-candidate.yml). An unfinished run holds the review.
    scheduled = today if (now.hour, now.minute) >= (2, 40) else today - timedelta(days=1)
    review = resources.object_or_empty(review)
    if not resources.candidate_id(candidate) or review.get("candidate") != candidate:
        return ["candidate"]
    problems = []
    if review.get("blockers") != []:
        problems.append("open or unreviewed blockers")
    if not pilot.label(review.get("reviewer")):
        problems.append("missing reviewer")
    if not clean_week(review.get("nightlies"), review.get("revision"), candidate, scheduled):
        problems.append("seven scheduled nights")
    if not first_share(review.get("first_share")):
        problems.append("first share study")
    checks = resources.object_or_empty(review.get("checks"))
    problems.extend(key for key in CHECKS if not reviewed(checks.get(key)))
    features = resources.object_or_empty(review.get("features"))
    for name, tier in scope().items():
        row = resources.object_or_empty(features.get(name))
        if (
            row.get("scope") != tier
            or not pilot.label(row.get("record"))
            or (tier == "Required" and not reviewed(row))
            or (
                tier == "Preview"
                and (row.get("limitation_published") is not True or row.get("fallback_published") is not True)
            )
        ):
            problems.append(name)
    problems.extend(resources.gaps(hardware, candidate))
    problems.extend(pilot.evaluate(observations, candidate, today)["problems"])
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", help="ISO SHA-256")
    parser.add_argument("folder", type=Path, help="Private evidence directory")
    parser.add_argument("--prepare", action="store_true", help="Create an incomplete review.json without overwriting")
    args = parser.parse_args()
    if not resources.candidate_id(args.candidate):
        parser.error("Expected a lowercase SHA-256 digest")
    path = args.folder / "review.json"
    try:
        if args.prepare:
            with path.open("x", encoding="utf-8") as out:
                json.dump(blank(args.candidate), out, indent=2)
            return 0
        records = [
            json.loads(p.read_text(encoding="utf-8"))
            for p in (path, args.folder / "resources.json", args.folder / "pilot.json")
        ]
        problems = evaluate(args.candidate, *records)
    except (OSError, ValueError):
        parser.error("Check the register and evidence files. Preparation requires a new file.")
    if problems:
        print("HOLD — " + ", ".join(problems))
        return 1
    print("Ready for human review. No release has been approved or published.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
