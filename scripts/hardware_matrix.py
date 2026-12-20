"""Offline hardware report drafts and the public Kiboto OS physical test matrix.

draft < report.txt   print a restricted inventory with every result still untested
write                validate reviewed reports and regenerate docs/HARDWARE_MATRIX.md
check                fail on invalid reports or a stale page, as in the unit tests
"""

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
SOURCE = DOCS / "hardware-reports.json"
PAGE = DOCS / "HARDWARE_MATRIX.md"

# Only reviewed labels reach the public table. A target is not a claim of compatibility.
TARGETS = {
    "d4": "Zettlab D4",
    "d6u": "Zettlab D6U",
    "d8u": "Zettlab D8U",
    "r1": "Aoostar R1",
    "wtr-pro": "Aoostar WTR Pro",
    "mini-pc": "Mini PC with NVMe",
    "onboard": "PC with onboard SATA",
    "hba": "PC with an HBA in IT mode",
}
CHECKS = ("install", "restart", "ethernet", "drives", "sleep", "update", "rollback")
RESULTS = {"pass": "Pass", "fail": "**Fail**", "untested": "—"}
BOOTS = {"boot: UEFI": "UEFI", "boot: BIOS (legacy)": "BIOS"}
BUSES = {"sata", "sas", "nvme", "usb"}
DRIVERS = {"igc", "igb", "ixgbe", "e1000e", "i40e", "r8169", "r8125", "atlantic", "tg3", "mlx5_core"}


def draft(text: str) -> dict:
    """Only copy known categories. Kernel logs and free text can contain machine identifiers."""
    section = boot = ""
    amd64 = False
    buses, drivers = set(), set()
    for line in text.splitlines():
        if line.startswith("== "):
            section = line[3:]
        elif section == "System":
            if re.fullmatch(r"Linux \S+ x86_64", line):
                amd64 = True
            if line in BOOTS:
                boot = BOOTS[line]
        elif section == "Drives (no serial numbers)":
            fields = line.split()
            if len(fields) >= 5 and fields[-1] == "disk" and fields[-3] in BUSES:
                buses.add(fields[-3])
        elif section == "Network ports (no addresses)":
            match = re.fullmatch(r"\S+ driver=(\S+) state=\S* speed=\S*", line)
            if match and match[1] in DRIVERS:
                drivers.add(match[1])
    if not amd64 or not boot:
        raise ValueError("Expected an amd64 hardware_report.sh inventory with a boot mode.")
    return {
        "target": None,
        "version": None,
        "date": None,
        "issue": None,
        "physical": None,
        "boot": boot,
        "buses": sorted(buses),
        "drivers": sorted(drivers),
        "checks": dict.fromkeys(CHECKS, "untested"),
    }


def _categories(items, allowed: set[str]) -> bool:
    return (
        isinstance(items, list)
        and all(isinstance(i, str) and i in allowed for i in items)
        and len(items) == len(set(items))
    )


def validate(report: dict) -> None:
    if not isinstance(report, dict) or set(report) != {
        "target",
        "version",
        "date",
        "issue",
        "physical",
        "boot",
        "buses",
        "drivers",
        "checks",
    }:
        raise ValueError("Use exactly the fields in a draft.")
    if report["physical"] is not True or report["target"] not in tuple(TARGETS):
        raise ValueError("Confirm a physical test and select a listed target.")
    if not isinstance(report["version"], str) or not re.fullmatch(
        r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", report["version"]
    ):
        raise ValueError("Expected a Kiboto release number.")
    day = report["date"]
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Expected a test date in YYYY-MM-DD format.") from None
    if type(report["issue"]) is not int or not 1 <= report["issue"] <= 999_999_999:
        raise ValueError("Expected a public Kiboto issue number.")
    if (
        report["boot"] not in BOOTS.values()
        or not _categories(report["buses"], BUSES)
        or not _categories(report["drivers"], DRIVERS)
    ):
        raise ValueError("Unknown boot mode, storage bus or network driver.")
    checks = report["checks"]
    if (
        not isinstance(checks, dict)
        or set(checks) != set(CHECKS)
        or any(v not in tuple(RESULTS) for v in checks.values())
    ):
        raise ValueError("Use pass, fail or untested for every check.")
    if all(v == "untested" for v in checks.values()):
        raise ValueError("Inventory alone provides no test result.")


def _unique_fields(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("Repeated JSON field.")
    return dict(pairs)


def load() -> list[dict]:
    data = json.loads(SOURCE.read_text(encoding="utf-8"), object_pairs_hook=_unique_fields)
    if not isinstance(data, dict) or set(data) != {"reports"} or not isinstance(data["reports"], list):
        raise ValueError("Expected a reports list.")
    seen = set()
    for number, report in enumerate(data["reports"], 1):
        try:
            validate(report)
        except ValueError as exc:
            raise ValueError(f"Report {number}. {exc}") from None
        if report["issue"] in seen:
            raise ValueError(f"Report {number} repeats an issue.")
        seen.add(report["issue"])
    return data["reports"]


def markdown(reports: list[dict]) -> str:
    lines = [
        "<!-- Generated by scripts/hardware_matrix.py write -->",
        "# Kiboto OS hardware compatibility",
        "",
        "**Beta.** Check the [system requirements](KIBOTO_OS.md#what-it-runs-on) before choosing hardware.",
        "Use spare disks while testing. A result applies only to the machine and release in its linked issue.",
        "",
        "## Existing evidence",
        "",
        "| Source | What it covers | What remains open |",
        "| --- | --- | --- |",
        "| [Physical reference machine](KIBOTO_OS.md) | One tested model with fan and front panel controls | Model name and results by release |",
        "| [Debian 13 VM](KIBOTO_OS.md) | Physical disks passed through to the VM | Boot and drivers on the host hardware |",
        "| [Virtual install workflow](../.github/workflows/os-install.yml) | Install and restart, with separate update and Secure Boot checks | Physical firmware, Ethernet and storage controllers |",
        "| [Hardware runner](HARDWARE_RUNNER.md) | Idle resource and disk activity checks | Disk sleep state and per-model install results |",
        "",
        "## Physical machines",
        "",
        "A dash means the check is still open.",
        "A missing report leaves compatibility unknown. Each issue describes the exact hardware tested.",
        "",
        "| Target | Release and evidence | Boot, storage, network | Install | Restart | Ethernet | Drives | Sleep | Update | Rollback |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for target, label in TARGETS.items():
        rows = [r for r in reports if r["target"] == target]
        if not rows:
            lines.append(f"| {label} | No report | — |" + " — |" * len(CHECKS))
        for r in sorted(rows, key=lambda r: (r["date"], r["issue"]), reverse=True):
            issue = r["issue"]
            link = f"[#{issue}](https://github.com/fr0styx/kiboto/issues/{issue})"
            parts = [r["boot"], *sorted(r["buses"]), *sorted(r["drivers"])]
            values = [RESULTS[r["checks"][key]] for key in CHECKS]
            cells = [label, f"{r['version']} · {r['date']} · {link}", ", ".join(parts), *values]
            lines.append("| " + " | ".join(cells) + " |")
    lines.extend(
        [
            "",
            "Hardware details list recognized categories only. The [peripheral guide](HARDWARE_PROTOCOL.md)",
            "describes fan, screen and light bar interfaces. Each needs separate testing on the actual model.",
            "",
            "[Share a physical test or review a report](HARDWARE_RUNNER.md#physical-test-reports).",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("draft", "check", "write"))
    args = parser.parse_args(argv)
    try:
        if args.action == "draft":
            print(json.dumps(draft(sys.stdin.read()), indent=2))
            return 0
        page = markdown(load())
        if args.action == "write":
            PAGE.write_text(page, encoding="utf-8")
        elif not PAGE.is_file() or PAGE.read_text(encoding="utf-8") != page:
            print("Run python scripts/hardware_matrix.py write to refresh the matrix.", file=sys.stderr)
            return 1
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
