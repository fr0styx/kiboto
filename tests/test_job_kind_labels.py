"""Every kind of job the backend can start has a name in the Jobs centre, in all five languages.

The Jobs centre shows a job's kind next to its title. A kind missing from its KIND map was shown
as the raw word ("app_update") in every language. This reads the backend's source for every kind a
job is registered or listed with and checks the map and the locales name each one.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
JOBS_CENTRE = ROOT / "frontend" / "src" / "components" / "jobs-centre.js"
LOCALES = ("en", "de", "fr", "es", "zh")

# Functions that hand a kind they were given on to job_manager.register / Job(...), and where their
# callers name the kind in CALLERS. A new helper like these goes in both.
WRAPPERS = {
    ("backend/services/jobs.py", "register"),  # the registry itself
    ("backend/services/jobs.py", "note"),  # PassReport.note: the kind PassReport(...) was made with
    ("backend/services/jobs.py", "follow"),
    ("backend/services/vm_clone.py", "_job"),
    ("backend/services/vm_backup_plans.py", "_start"),
    ("backend/services/snapshot_service.py", "_in_a_job"),
    ("backend/services/jobs_waits.py", "waiting"),  # its _TITLES map; checked by test_jobs_waits_kinds below
    ("backend/services/update_runs.py", "_register"),
}
# Calls of those helpers: name -> (module the name is defined in or imported from, kind position).
CALLERS = {
    "follow": ("backend.services.jobs", 1),
    "PassReport": ("backend.services.jobs", 0),
    "_job": ("backend.services.vm_clone", 0),
    "_start": ("backend.services.vm_backup_plans", 1),
    "_in_a_job": ("backend.services.snapshot_service", 0),
    "_register": ("backend.services.update_runs", 0),
}


def _kind_arg(call: ast.Call, position: int) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == "kind":
            return kw.value
    return call.args[position] if len(call.args) > position else None


def _helpers_here(tree: ast.Module, module: str) -> dict[str, int]:
    """The helper names this module may call: imported from their home, or its own."""
    names = {name: pos for name, (home, pos) in CALLERS.items() if home == module}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                home_pos = CALLERS.get(alias.name)
                if home_pos and home_pos[0] == node.module and alias.asname is None:
                    names[alias.name] = home_pos[1]
    return names


def _calls_with_function(tree: ast.Module):
    def walk(node: ast.AST, func: str):
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else func
            if isinstance(child, ast.Call):
                yield child, inner
            yield from walk(child, inner)

    yield from walk(tree, "")


def backend_job_kinds() -> tuple[set[str], list[str]]:
    """(every literal kind, places that pass a kind this test cannot follow)."""
    kinds: set[str] = set()
    unknown: list[str] = []
    for path in sorted(BACKEND.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        module = rel[:-3].replace("/", ".")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        helpers = _helpers_here(tree, module)
        for call, func in _calls_with_function(tree):
            f = call.func
            if isinstance(f, ast.Attribute) and f.attr == "register" and _is_job_manager(f.value):
                arg = _kind_arg(call, 0)
            elif (isinstance(f, ast.Name) and f.id == "Job") or (isinstance(f, ast.Attribute) and f.attr == "Job"):
                arg = _kind_arg(call, 99)
            elif isinstance(f, ast.Name) and f.id in helpers:
                arg = _kind_arg(call, helpers[f.id])
                if arg is None:
                    continue
            else:
                continue
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                kinds.add(arg.value)
            elif (rel, func) not in WRAPPERS:
                unknown.append(f"{rel}:{call.lineno}")
    return kinds, unknown


def _is_job_manager(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "job_manager") or (
        isinstance(node, ast.Attribute) and node.attr == "job_manager"
    )


def kind_map() -> dict[str, str]:
    """The Jobs centre's KIND map: kind -> message key."""
    text = JOBS_CENTRE.read_text(encoding="utf-8")
    body = text.split("const KIND = {", 1)[1].split("\n};", 1)[0]
    return dict(re.findall(r"^\s+(\w+): \['([\w.]+)',", body, flags=re.M))


def locale_keys(lang: str) -> set[str]:
    text = (ROOT / "frontend" / "src" / "locales" / f"{lang}.js").read_text(encoding="utf-8")
    return set(re.findall(r'^\s+"([^"]+)":', text, flags=re.M))


def test_the_scan_finds_the_kinds_jobs_are_started_with():
    kinds, unknown = backend_job_kinds()
    assert not unknown, f"a job kind this test cannot read; add the helper to WRAPPERS/CALLERS: {unknown}"
    # helpers, the registry, sources and PassReport are all followed
    assert {"app_update", "apps_update_all", "vm_clone", "vm_plan_test", "rollback", "photo_vectors"} <= kinds
    assert {"transfer", "docker_cleanup", "thumbnails", "app_install"} <= kinds


def test_every_backend_job_kind_has_a_label():
    kinds, _ = backend_job_kinds()
    labelled = kind_map()
    missing = sorted(kinds - set(labelled))
    assert not missing, f"job kinds the Jobs centre would show as raw words: {missing}"


def test_every_label_is_in_all_five_languages():
    keys = set(kind_map().values())
    for lang in LOCALES:
        have = locale_keys(lang)
        assert not sorted(keys - have), f"{lang}: {sorted(keys - have)}"


def test_jobs_waits_kinds():
    from backend.services import jobs_waits

    assert {k for k, _t, _w in jobs_waits._TITLES.values()} <= set(kind_map())
