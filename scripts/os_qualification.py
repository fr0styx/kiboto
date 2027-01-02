"""Review one candidate's private resource and UI evidence. Never publish raw readings."""

import argparse
import json
import math
import re
from pathlib import Path

LIMITS = {"idle-cpu": 1.0, "backend-memory": 300, "spawns": 10, "wakeups": 1500}
LANGUAGES = ("en", "de", "es", "fr", "zh")
VIEWS = ("desktop", "phone")


def candidate_id(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value))


def number(value):
    return type(value) in (int, float) and (type(value) is int or math.isfinite(value)) and value >= 0


def object_or_empty(value):
    return value if isinstance(value, dict) else {}


def gaps(report, candidate):
    """Return only fixed field names. Missing, skipped or malformed results cannot pass."""
    data = object_or_empty(report)
    if not candidate_id(candidate) or data.get("candidate") != candidate:
        return ["candidate"]
    problems = []
    hardware = object_or_empty(data.get("hardware"))
    values = object_or_empty(hardware.get("values"))
    verdicts = object_or_empty(hardware.get("pass"))
    count = values.get("processes")
    if type(count) is not int or count < 1 or values.get("backend_sampled") is not True:
        problems.append("backend sample")
    duration = values.get("duration_seconds")
    if not number(duration) or duration < 300:
        problems.append("idle duration")
    if values.get("restarted") is not False or type(values.get("viewers")) is not int or values.get("viewers") != 0:
        problems.append("idle interrupted")
    if values.get("viewers_observed") is not True:
        problems.append("connection counters")
    if values.get("spawns_counted") is not True:
        problems.append("process counter")
    for name, limit in LIMITS.items():
        value = values.get(name)
        if (
            not number(value)
            or value > limit
            or verdicts.get(name) is not True
            or (name == "backend-memory" and value == 0)
        ):
            problems.append(name)
    for lang in LANGUAGES:
        ui = object_or_empty(object_or_empty(data.get("ui")).get(lang))
        size = ui.get("first_load_kb")
        if not number(size) or not 0 < size <= 221:
            problems.append(f"{lang} first load")
        if ui.get("translated") is not True:
            problems.append(f"{lang} text")
        for view in VIEWS:
            checks = object_or_empty(ui.get(view))
            for check in ("light", "dark", "keyboard", "axe"):
                if checks.get(check) is not True:
                    problems.append(f"{lang} {view} {check}")
    return problems


def worksheet(candidate, hardware):
    return {
        "candidate": candidate,
        "hardware": hardware,
        "ui": {
            lang: {
                "first_load_kb": None,
                "translated": None,
                **{v: dict.fromkeys(("light", "dark", "keyboard", "axe")) for v in VIEWS},
            }
            for lang in LANGUAGES
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", help="Candidate ISO SHA-256")
    parser.add_argument("report", type=Path)
    parser.add_argument(
        "--prepare", type=Path, metavar="NEW_FILE", help="Read hardware results and create a blank private worksheet"
    )
    args = parser.parse_args()
    if not candidate_id(args.candidate):
        parser.error("Expected a lowercase SHA-256 digest")
    try:
        data = json.loads(args.report.read_text(encoding="utf-8"))
        if args.prepare:
            with args.prepare.open("x", encoding="utf-8") as target:
                json.dump(worksheet(args.candidate, data), target, indent=2)
            return 0
    except (OSError, ValueError):
        parser.error("Check input JSON and use a new output file")
    missing = gaps(data, args.candidate)
    print("Needs review — " + ", ".join(missing) if missing else "Resource and interface checks complete")
    return int(bool(missing))


if __name__ == "__main__":
    raise SystemExit(main())
