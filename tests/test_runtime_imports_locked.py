"""Every third-party package the backend imports is installed in production (requirements.lock),
not only in the development lock: photo_xmp once imported defusedxml, which only the tests had, and
reading any XMP sidecar failed on the real machine (4 Dec)."""

import ast
import importlib.metadata
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _locked() -> set[str]:
    text = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    return {_norm(m.group(1)) for m in re.finditer(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==", text, re.M)}


def _imported_top_names() -> dict[str, str]:
    """Top-level module name -> one file that imports it, for every import in backend/."""
    seen: dict[str, str] = {}
    for path in (ROOT / "backend").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                seen.setdefault(name.split(".")[0], str(path.relative_to(ROOT)))
    return seen


def test_every_third_party_import_is_in_the_production_lock():
    dists = importlib.metadata.packages_distributions()
    locked = _locked()
    missing = []
    for top, where in sorted(_imported_top_names().items()):
        if top in sys.stdlib_module_names or top in ("backend", "tests", "__future__"):
            continue
        owners = dists.get(top)
        if not owners:
            continue  # not installed here either: an optional import guarded where it is used
        if not any(_norm(d) in locked for d in owners):
            missing.append(f"{top} ({', '.join(owners)}) imported by {where}")
    assert not missing, "imported by the backend but not in requirements.lock: " + "; ".join(missing)


def test_both_locks_satisfy_the_direct_requirements():
    """A Dependabot change to a text file alone would test and ship the previous versions."""
    from packaging.requirements import Requirement

    from scripts.check_lock_versions import locked_versions

    runtime = locked_versions((ROOT / "requirements.lock").read_text(encoding="utf-8"))
    dev = locked_versions((ROOT / "requirements-dev.lock").read_text(encoding="utf-8"))
    for name, version in runtime.items():
        assert dev.get(name) == version, f"{name} differs between the runtime and test locks"
    for source, pins in (("requirements.txt", runtime), ("requirements-dev.txt", dev)):
        for line in (ROOT / source).read_text(encoding="utf-8").splitlines():
            spec = line.partition("#")[0].strip()
            if not spec or spec.startswith("-r "):
                continue
            req = Requirement(spec)
            if req.marker and not req.marker.evaluate():
                continue
            locked = pins.get(_norm(req.name))
            assert locked and locked in req.specifier, f"{source} requires {req}, locked {locked}"
