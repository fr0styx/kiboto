"""The Python vulnerability gate (scripts/pip_audit_gate.py) and the promise behind its exceptions."""

import importlib.util
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("pip_audit_gate", ROOT / "scripts" / "pip_audit_gate.py")
assert _spec and _spec.loader
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

EXC = {"GHSA-x": {"package": "pillow", "unused": "ImageMath"}}


def _audit(name="pillow", vid="PYSEC-1", aliases=("GHSA-x",), fixes=()):
    return {
        "dependencies": [
            {
                "name": name,
                "version": "1.0",
                "vulns": [{"id": vid, "aliases": list(aliases), "fix_versions": list(fixes)}],
            }
        ]
    }


def test_clean_report_passes():
    assert gate.problems({"dependencies": [{"name": "pillow", "version": "1.0", "vulns": []}]}, EXC) == []


def test_unfixed_excepted_advisory_passes_by_alias_or_id():
    assert gate.problems(_audit(), EXC) == []
    assert gate.problems(_audit(vid="GHSA-x", aliases=()), EXC) == []


def test_other_advisory_fails():
    assert gate.problems(_audit(aliases=("GHSA-other",)), EXC)


def test_exception_ends_once_a_fix_is_listed():
    (line,) = gate.problems(_audit(fixes=("13.0.1",)), EXC)
    assert "13.0.1 is out" in line


def test_exception_only_covers_its_own_package():
    assert gate.problems(_audit(name="requests"), EXC)


def test_excepted_parts_stay_unused():
    """Each exception promises Kiboto never calls the affected part; this keeps the promise."""
    for adv, exc in gate.EXCEPTIONS.items():
        hits = subprocess.run(
            [
                "git",
                "grep",
                "-n",
                "-w",
                exc["unused"],
                "--",
                "*.py",
                ":!scripts/pip_audit_gate.py",
                ":!tests/test_pip_audit_gate.py",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        assert hits == "", f"{adv}: Kiboto now uses {exc['unused']}; take the exception out\n{hits}"
