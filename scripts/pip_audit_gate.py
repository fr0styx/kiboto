"""The Python side of the vulnerability gate (ARC-32): any known advisory in requirements.lock fails.

One kind of exception, each named below: an advisory with no fixed release yet, in a part of a
package Kiboto never calls (tests/test_pip_audit_gate.py checks that it stays uncalled). It ends by
itself: as soon as pip-audit lists a fixed version, the gate fails again, so the fix is taken.
Run: python scripts/pip_audit_gate.py  (CI runs it in place of a bare pip-audit)
"""

from __future__ import annotations

import json
import subprocess
import sys

EXCEPTIONS: dict[str, dict[str, str]] = {
    # Pillow ImageMath integer division/modulo can raise a hardware exception (22 Dec 2026, medium,
    # every Pillow up to 13.0.0, no fix yet). Kiboto never uses ImageMath. Owner's decision: a narrow
    # exception until Pillow ships a fix.
    "GHSA-rr9w-vmjp-9cg9": {"package": "pillow", "unused": "ImageMath"},
}


def problems(audit: dict, exceptions: dict[str, dict[str, str]] = EXCEPTIONS) -> list[str]:
    """One line per advisory that fails the gate; empty when it passes."""
    out: list[str] = []
    for dep in audit.get("dependencies", []):
        name = str(dep.get("name", "")).lower()
        for vuln in dep.get("vulns", []):
            ids = {vuln.get("id", ""), *vuln.get("aliases", [])}
            fixes = vuln.get("fix_versions") or []
            allowed = next((i for i in ids if i in exceptions), None)
            label = f"{name} {dep.get('version', '?')} {vuln.get('id', '?')}"
            if allowed is None:
                out.append(f"{label}: known vulnerability (fix: {', '.join(fixes) or 'none yet'})")
            elif exceptions[allowed]["package"] != name:
                out.append(f"{label}: exception {allowed} names {exceptions[allowed]['package']}, not {name}")
            elif fixes:
                out.append(f"{label}: {', '.join(fixes)} is out; update {name} and remove exception {allowed}")
    return out


def main() -> int:
    run = subprocess.run(
        [
            "pip-audit",
            "-r",
            "requirements.lock",
            "--no-deps",
            "--disable-pip",
            "--progress-spinner",
            "off",
            "-f",
            "json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        audit = json.loads(run.stdout)
    except json.JSONDecodeError:
        print(run.stdout + run.stderr)
        print("pip-audit gate: pip-audit gave no report")
        return 1
    bad = problems(audit)
    for line in bad:
        print(line)
    print("pip-audit gate: " + ("FAILED" if bad else f"no known vulnerabilities ({len(EXCEPTIONS)} excepted, unfixed)"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
