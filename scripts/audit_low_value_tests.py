#!/usr/bin/env python3
"""Identify low-value, redundant, brittle, or flaky tests across Python and JS suites.

Combines static AST/regex analysis, exact per-test Python coverage contexts
(`pytest --cov=backend --cov=app --cov-context=test`), per-file runtime profiles,
JS unmocked-module overlap, and git churn history to score every test file and
compute a coverage-safe greedy set-cover purge plan.

Usage:
    python scripts/audit_low_value_tests.py \
        --py-coverage /tmp/kb-purge-all/.coverage \
        --py-durations /tmp/kb-purge-cov/pytest.log \
        --js-json /tmp/kb-purge-js.json \
        --json-out /tmp/kb-audit-result.json \
        --report-md /tmp/kb-audit-report.md
"""

from __future__ import annotations

import argparse
import ast
import glob
import json
import os
import re
import sqlite3
import subprocess
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

# Core architectural ratchets, CI contract checks, E2E/hardware suites, and
# security/isolation invariants that must never be purged automatically.
PROTECTED_EXACT: frozenset[str] = frozenset(
    {
        "tests/test_adr6_spawns.py",
        "tests/test_arc22_arch_ratchets.py",
        "tests/test_arc5_chat_turn_characterization.py",
        "tests/test_arc5_fan_control_characterization.py",
        "tests/test_arc5_fs_characterization.py",
        "tests/test_arc5_network_characterization.py",
        "tests/test_arc5_pal_characterization.py",
        "tests/test_arc7_openapi_snapshot.py",
        "tests/test_arch2_layers.py",
        "tests/test_arch2_no_import_cycles.py",
        "tests/test_arch6_import_cycles.py",
        "tests/test_b9_compat_recordings.py",
        "tests/test_ci_notices.py",
        "tests/test_ci_playwright_cache.py",
        "tests/test_ci_pytest_shards.py",
        "tests/test_ci_release_gates.py",
        "tests/test_ci_speed.py",
        "tests/test_codeql_fixes.py",
        "tests/test_comp05_search_quality.py",
        "tests/test_e2e_a11y.py",
        "tests/test_e2e_integration.py",
        "tests/test_e2e_journeys.py",
        "tests/test_e2e_keyboard_german.py",
        "tests/test_e2e_reload.py",
        "tests/test_e2e_start_phone.py",
        "tests/test_iso_install_check.py",
        "tests/test_os_install_check.py",
        "tests/test_fan_control.py",
        "tests/test_host_door.py",
        "tests/test_legacy_renames.py",
        "tests/test_never_real_machine.py",
        "tests/test_nperf3_event_loop.py",
        "tests/test_nux2_confirm_text.py",
        "tests/test_photo_formats_raw.py",
        "tests/test_rag_eval_baseline.py",
        "tests/test_real_disks.py",
        "tests/test_rebrand_env_names.py",
        "tests/test_rebrand_image_bridge.py",
        "tests/test_ops13_supply_chain.py",
        "tests/test_rebrand_ratchet.py",
        "tests/test_search_speed.py",
        "tests/test_release_checksums.py",
        "tests/test_runtime_imports_locked.py",
        "tests/test_set16f_quiet_status.py",
        "tests/test_third_party.py",
        "tests/test_appb_themes.py",
        "tests/test_feature_matrix.py",
        "tests/test_install_secure_boot.py",
        "tests/test_light_theme.py",
        "tests/test_node_version.py",
        "tests/test_pools_at_boot.py",
        "tests/test_promote_pick.py",
        "tests/test_release_notes.py",
        "tests/test_release_soak.py",
        "tests/test_release_traps.py",
        "tests/test_ui_ratchets.py",
        "frontend/src/__tests__/api_page_key_urls.test.js",
        "frontend/src/__tests__/arc31_html_escape_ratchet.test.js",
        "frontend/src/__tests__/ci_test_shards.test.js",
        "frontend/src/__tests__/page_key_urls_guard.test.js",
        "frontend/src/__tests__/i18n_en_boot_sync.test.js",
        "frontend/src/__tests__/i18n_en_late.test.js",
        "frontend/src/__tests__/i18n_language_budget.test.js",
        "frontend/src/__tests__/i18n_lazy_locales.test.js",
        "frontend/src/__tests__/rebrand_storage.test.js",
    }
)

# Security, isolation, privilege-boundary, and hardware-safety tests kept intact.
SECURITY_PROTECTED_RE = re.compile(
    r"(?:"
    r"sec\d+|dec7sec|au10sec|au10door|au10_|doorfix|_door\b|door\d+|b3_|e5_|"
    r"codeql|host_door|elevation|auth|rbac|csrf|xss|page_key|lockout|portal_cookie|"
    r"smb_shut_out|admin_private|private_folder|spindown|standby|fan_control|"
    r"fan_watchdog|zero_rpm|thermal|hardware_budgets|machine_guard|luks|"
    r"pool_encryption|encrypted_folder|ssh_admin|smb_accounts|samba_trusted|"
    r"firewall|ransomware|audit_log|downgrade|release_floor|signature|cosign|"
    r"ratchet|openapi|import_cycle|security|secret_key|stack_secrets|totp|"
    r"no_follow|link_swap|link_hardening|never_through_a_link|safe_reads|"
    r"guard_owner|rclone|offsite_backup|config_backup_v2|test_no_[a-z]{2}_names"
    r")"
)

# Content-based guard: tests exercising symlink/FIFO/TOCTOU attacks, root host-door
# boundaries, hardware thermal failsafes, secrets/crypto, or real restic/rclone tools
# are protected even when happy-path tests already execute the same lines.
SECURITY_CONTENT_RE = re.compile(
    r"(?:"
    r"os\.mkfifo|follow_symlinks\s*=\s*False|O_NOFOLLOW|FAN_FAILSAFE|"
    r"fan_watchdog|KIBOTO_OWN_RCLONE_IN_CI|shutil\.which\([\x27\"]restic[\x27\"]\)|"
    r"\bhost_door\b|\bdoor_places\b|secret\.key|\bresolve_within\b|"
    r"\bsqlcipher\b|\bgocryptfs\b"
    r")"
)

SPRINT_PATCH_PY_RE = re.compile(
    r"^tests/test_(?:"
    r"r\d{2,4}|set\d+[a-z]*|nux\d+[a-z]*|ux\d+[a-z]*|dec\d+[a-z]*|rv\d+[a-z]*|"
    r"os\d+[a-z]*|fm\d+[a-z]*|au\d+[a-z]*|a\d+[a-z]*|b\d+[a-z]*|c\d+[a-z]*|"
    r"e\d+[a-z]*|p\d+[a-z]*|t\d+[a-z]*|batch\d+|phase\d+|arc\d+|arch\d+|"
    r"nfeat\d+|nperf\d+|narc\d+|ops\d+|ai\d+|vm\d+|rel\d+|audit\d+|"
    r"actlog|restorefix\d*|vmfix[a-z]*|cq|setui|filesui|vmui|startnet"
    r")_"
)

SPRINT_PATCH_JS_RE = re.compile(
    r"^frontend/src/__tests__/(?:"
    r"r\d{2,4}|set\d+[a-z]*|nux\d+[a-z]*|ux\d+[a-z]*|dec\d+[a-z]*|rv\d+[a-z]*|"
    r"os\d+[a-z]*|fm\d+[a-z]*|au\d+[a-z]*|a\d+[a-z]*|b\d+[a-z]*|c\d+[a-z]*|"
    r"e\d+[a-z]*|p\d+[a-z]*|t\d+[a-z]*|batch\d+|phase\d+|arc\d+|arch\d+|"
    r"filesui|setui|vmui|startnet|actlog|nfeat\d+|nperf\d+|ops\d+|ai\d+|"
    r"vmfix[a-z]*|restorefix\d*|audit\d+"
    r")[_-]"
)

PY_SOURCE_SCRAPE_RE = re.compile(
    r"(?:\.read_text\(|open\([^)]*(?:frontend|backend|docs|scripts|static|packaging|Dockerfile|compose|Caddyfile|\.css|\.html|\.js|\.md|\.ya?ml))"
)

JS_IMPORT_RE = re.compile(r"""(?:from|import\s*\()\s*['"](\.\./[^'"]+)['"]""")
JS_MOCK_RE = re.compile(r"""vi\.(?:mock|doMock)\s*\(\s*['"](\.\./[^'"]+)['"]""")
# Wall-clock JS timer waits (>= 20 ms); ignores deterministic setTimeout(..., 0) microtask flushes.
JS_WALL_TIMER_RE = re.compile(r"setTimeout\s*\([^,]+,\s*(?:[2-9]\d|\d{3,})\b")


@dataclass
class TestAuditRecord:
    path: str
    lang: str
    protected: bool = False
    protected_reason: str = ""
    loc: int = 0
    test_count: int = 0
    duration_sec: float = 0.0
    lines_covered: int = 0
    initial_unique_lines: int = 0
    marginal_lines_lost: int = 0
    unmocked_modules: list[str] = field(default_factory=list)
    mock_count: int = 0
    assert_count: int = 0
    uses_sleep_or_timer: bool = False
    pure_source_grep: bool = False
    mixed_source_grep: bool = False
    sprint_patch_name: bool = False
    git_churn: int = 0
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)
    purge_candidate: bool = False
    purge_phase: str = ""


def _discover_ci_referenced_tests(root: Path) -> set[str]:
    refs: set[str] = set()
    ref_re = re.compile(r"(?:tests/[A-Za-z0-9_./-]+\.py|frontend/src/__tests__/[A-Za-z0-9_./-]+\.test\.js)")
    for folder in (root / ".github" / "workflows", root / "scripts"):
        if not folder.is_dir():
            continue
        for p in folder.rglob("*"):
            if not p.is_file() or p.suffix not in (".yml", ".yaml", ".py", ".sh", ".mjs"):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for m in ref_re.findall(text):
                refs.add(m)
    return refs


def _discover_imported_py_tests(root: Path, py_paths: list[str]) -> dict[str, set[str]]:
    """Map test_file (or helper under tests/) -> set of tests/*.py files it imports."""
    deps: dict[str, set[str]] = defaultdict(set)
    abs_re = re.compile(r"(?:from|import)\s+(tests(?:\.[A-Za-z0-9_]+)+)")
    bare_re = re.compile(r"(?:^|\n)\s*(?:from|import)\s+(test_[A-Za-z0-9_]+)\b")
    rel_re = re.compile(r"from\s+\.\s+import\s+([A-Za-z0-9_]+)|from\s+\.([A-Za-z0-9_]+)\s+import")
    dyn_re = re.compile(r"import_module\(\s*[\x27\"](tests(?:\.[A-Za-z0-9_]+)+|test_[A-Za-z0-9_]+)[\x27\"]")
    known = set(py_paths)
    all_py_in_tests = sorted(os.path.relpath(fp, root) for fp in glob.glob(str(root / "tests/**/*.py"), recursive=True))
    for rel in all_py_in_tests:
        src_text = (root / rel).read_text(encoding="utf-8", errors="ignore")
        parent_dir = str(Path(rel).parent)
        for mod in abs_re.findall(src_text) + dyn_re.findall(src_text):
            target = (mod.replace(".", "/") if "." in mod else f"{parent_dir}/{mod}") + ".py"
            if target in known and target != rel:
                deps[rel].add(target)
        for mod in bare_re.findall(src_text):
            target = f"{parent_dir}/{mod}.py"
            if target in known and target != rel:
                deps[rel].add(target)
        for m1, m2 in rel_re.findall(src_text):
            name = m1 or m2
            target = f"{parent_dir}/{name}.py"
            if target in known and target != rel:
                deps[rel].add(target)
    return deps


def _discover_imported_js_tests(root: Path, js_paths: list[str]) -> dict[str, set[str]]:
    """Map JS test/helper file -> set of .test.js files it imports."""
    deps: dict[str, set[str]] = defaultdict(set)
    imp_re = re.compile(r"(?:from|import)\s*[\x27\"]((?:\.\.?/)[^\x27\"]+)[\x27\"]")
    known = set(js_paths)
    all_js_in_tests = sorted(
        os.path.relpath(fp, root) for fp in glob.glob(str(root / "frontend/src/__tests__/**/*.js"), recursive=True)
    )
    for rel in all_js_in_tests:
        src_text = (root / rel).read_text(encoding="utf-8", errors="ignore")
        base_dir = (root / rel).parent
        for spec in imp_re.findall(src_text):
            cand = (base_dir / spec).resolve()
            candidates = [cand] if cand.suffix == ".js" else [Path(str(cand) + ".js"), cand / "index.js"]
            for c in candidates:
                try:
                    t_rel = os.path.relpath(c, root)
                except ValueError:
                    continue
                if t_rel in known and t_rel != rel:
                    deps[rel].add(t_rel)
    return deps


def _git_churn(root: Path, depth: int) -> Counter[str]:
    counts: Counter[str] = Counter()
    if depth <= 0:
        return counts
    try:
        out = subprocess.check_output(
            [
                "git",
                "-C",
                str(root),
                "log",
                f"-n{depth}",
                "--name-only",
                "--pretty=format:",
                "--",
                "tests/",
                "frontend/src/__tests__/",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return counts
    for line in out.splitlines():
        line = line.strip()
        if line:
            counts[line] += 1
    return counts


def _load_py_coverage_contexts(
    cov_path: Path, root: Path
) -> tuple[dict[str, set[tuple[str, int]]], set[tuple[str, int]]]:
    """Read SQLite coverage DB with `--cov-context=test` into test_file -> {(src_file, line)}."""
    if not cov_path.is_file():
        return {}, set()
    test_to_lines: dict[str, set[tuple[str, int]]] = defaultdict(set)
    all_lines: set[tuple[str, int]] = set()
    root_prefix = str(root).rstrip("/") + "/"
    conn = sqlite3.connect(str(cov_path))
    try:
        cur = conn.cursor()
        files = {row[0]: row[1] for row in cur.execute("SELECT id, path FROM file")}
        contexts = {row[0]: row[1] for row in cur.execute("SELECT id, context FROM context")}
        for file_id, context_id, numbits in cur.execute("SELECT file_id, context_id, numbits FROM line_bits"):
            src = files.get(file_id, "")
            if src.startswith("/src/"):
                src = src[len("/src/") :]
            elif src.startswith(root_prefix):
                src = src[len(root_prefix) :]
            if not (src.startswith("backend/") or src == "app.py"):
                continue
            if src == "backend/models/responses.py":
                continue
            ctx = contexts.get(context_id, "")
            test_file = ctx.split("::", 1)[0].strip()
            lines_set: list[int] = []
            for byte_idx, byte_val in enumerate(numbits):
                if not byte_val:
                    continue
                base = byte_idx * 8
                for bit in range(8):
                    if byte_val & (1 << bit):
                        lines_set.append(base + bit)
            for ln in lines_set:
                key = (src, ln)
                all_lines.add(key)
                if test_file.startswith("tests/") and test_file.endswith(".py"):
                    test_to_lines[test_file].add(key)
    finally:
        conn.close()
    return test_to_lines, all_lines


def _load_py_durations(log_path: Path) -> dict[str, float]:
    """Parse pytest `--durations=0` output into per-file total seconds."""
    if not log_path.is_file():
        return {}
    totals: dict[str, float] = defaultdict(float)
    dur_re = re.compile(r"^\s*([0-9]+\.[0-9]+)s\s+(?:call|setup|teardown)\s+(tests/[^\s:]+\.py)::")
    for line in log_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = dur_re.match(line)
        if m:
            totals[m.group(2)] += float(m.group(1))
    return totals


def _load_js_durations(js_json_path: Path | None, root: Path) -> dict[str, float]:
    totals: dict[str, float] = {}
    timings_file = root / "frontend" / "test-timings.json"
    if timings_file.is_file():
        try:
            raw = json.loads(timings_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(v, (int, float)):
                        totals[k] = float(v)
        except (OSError, ValueError):
            pass
    if js_json_path and js_json_path.is_file():
        try:
            data = json.loads(js_json_path.read_text(encoding="utf-8"))
            prefix = str(root).rstrip("/") + "/"
            for res in data.get("testResults", []):
                name = str(res.get("name", ""))
                if name.startswith(prefix):
                    name = name[len(prefix) :]
                elif "/frontend/src/__tests__/" in name:
                    name = name[name.index("frontend/src/__tests__/") :]
                dur = max(0.0, (res.get("endTime", 0) - res.get("startTime", 0)) / 1000.0)
                totals[name] = round(dur, 3)
        except (OSError, ValueError):
            pass
    return totals


def _analyze_python_file(
    rel: str,
    root: Path,
    ci_refs: set[str],
    churn: Counter[str],
    durations: dict[str, float],
    test_to_lines: dict[str, set[tuple[str, int]]],
    line_freq: Counter[tuple[str, int]],
) -> TestAuditRecord:
    rec = TestAuditRecord(path=rel, lang="python")
    src = (root / rel).read_text(encoding="utf-8", errors="ignore")
    rec.loc = len(src.splitlines())
    rec.duration_sec = round(durations.get(rel, 0.0), 3)
    rec.git_churn = churn.get(rel, 0)

    if rel in PROTECTED_EXACT:
        rec.protected = True
        rec.protected_reason = "core_ratchet_or_contract"
    elif rel in ci_refs:
        rec.protected = True
        rec.protected_reason = "referenced_by_ci_or_scripts"
    elif SECURITY_PROTECTED_RE.search(rel):
        rec.protected = True
        rec.protected_reason = "security_or_safety_invariant"
    elif SECURITY_CONTENT_RE.search(src):
        rec.protected = True
        rec.protected_reason = "security_or_safety_content"

    imports: set[str] = set()
    try:
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    imports.add(a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".")[0])
        rec.test_count = sum(
            1
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
        )
        rec.assert_count = sum(1 for n in ast.walk(tree) if isinstance(n, ast.Assert)) + src.count("pytest.raises")
    except SyntaxError:
        rec.test_count = len(re.findall(r"^\s*(?:async\s+)?def\s+test_", src, re.M))
        rec.assert_count = src.count("assert ") + src.count("pytest.raises")

    uses_prod = "backend" in imports or "app" in imports
    reads_repo = bool(PY_SOURCE_SCRAPE_RE.search(src))
    rec.pure_source_grep = reads_repo and not uses_prod
    rec.mixed_source_grep = reads_repo and uses_prod
    rec.mock_count = (
        src.count("monkeypatch.setattr") + src.count("patch(") + src.count("MagicMock") + src.count("SimpleNamespace")
    )
    rec.uses_sleep_or_timer = ("time.sleep" in src) or ("asyncio.sleep" in src)
    rec.sprint_patch_name = bool(SPRINT_PATCH_PY_RE.match(rel))

    cov_lines = test_to_lines.get(rel, set())
    rec.lines_covered = len(cov_lines)
    rec.initial_unique_lines = sum(1 for key in cov_lines if line_freq[key] == 1)

    score = 0.0
    reasons: list[str] = []
    if rec.pure_source_grep:
        score += 45.0
        reasons.append("pure_source_string_grep")
    elif rec.mixed_source_grep:
        score += 18.0
        reasons.append("source_string_grep")
    if rec.lines_covered == 0 and test_to_lines:
        score += 35.0
        reasons.append("zero_backend_lines_covered")
    elif rec.initial_unique_lines == 0 and test_to_lines:
        score += 25.0
        reasons.append("zero_unique_backend_lines")
    elif rec.initial_unique_lines <= 5 and test_to_lines:
        score += 14.0
        reasons.append(f"low_unique_lines({rec.initial_unique_lines})")
    elif rec.initial_unique_lines <= 12 and test_to_lines:
        score += 7.0
        reasons.append(f"modest_unique_lines({rec.initial_unique_lines})")
    if rec.sprint_patch_name:
        score += 16.0
        reasons.append("sprint_one_off_file")
    if rec.test_count <= 2:
        score += 12.0
        reasons.append(f"tiny_file({rec.test_count}_tests)")
    elif rec.test_count <= 4:
        score += 5.0
        reasons.append(f"small_file({rec.test_count}_tests)")
    mock_ratio = rec.mock_count / max(rec.test_count, 1)
    if mock_ratio >= 4.0:
        score += 15.0
        reasons.append(f"heavy_mocking({mock_ratio:.1f}/test)")
    elif mock_ratio >= 2.5:
        score += 7.0
        reasons.append(f"moderate_mocking({mock_ratio:.1f}/test)")
    if rec.uses_sleep_or_timer:
        score += 10.0
        reasons.append("uses_sleep")
    if rec.duration_sec >= 2.0 and rec.initial_unique_lines <= 5:
        score += 12.0
        reasons.append(f"slow_low_signal({rec.duration_sec:.2f}s)")
    if rec.assert_count == 0 and rec.test_count > 0:
        score += 25.0
        reasons.append("zero_asserts")

    rec.score = round(score, 1)
    rec.reasons = reasons
    return rec


def _analyze_js_file(
    rel: str,
    root: Path,
    ci_refs: set[str],
    churn: Counter[str],
    durations: dict[str, float],
) -> TestAuditRecord:
    rec = TestAuditRecord(path=rel, lang="js")
    src = (root / rel).read_text(encoding="utf-8", errors="ignore")
    rec.loc = len(src.splitlines())
    rec.duration_sec = round(durations.get(rel, 0.0), 3)
    rec.git_churn = churn.get(rel, 0)

    if rel in PROTECTED_EXACT:
        rec.protected = True
        rec.protected_reason = "core_ratchet_or_contract"
    elif rel in ci_refs:
        rec.protected = True
        rec.protected_reason = "referenced_by_ci_or_scripts"
    elif SECURITY_PROTECTED_RE.search(rel):
        rec.protected = True
        rec.protected_reason = "security_or_safety_invariant"

    mocked = {os.path.normpath(os.path.join(os.path.dirname(rel), m)) for m in JS_MOCK_RE.findall(src)}
    mods: set[str] = set()
    for m in JS_IMPORT_RE.findall(src):
        norm = os.path.normpath(os.path.join(os.path.dirname(rel), m))
        if norm.startswith("frontend/src/") and not norm.startswith("frontend/src/__tests__/") and norm not in mocked:
            mods.add(norm)
    rec.unmocked_modules = sorted(mods)

    rec.test_count = len(re.findall(r"\b(?:it|test)\s*\(", src))
    rec.assert_count = len(re.findall(r"\bexpect\s*\(", src))
    rec.mock_count = len(re.findall(r"\bvi\.(?:mock|doMock|fn|spyOn)\b", src))
    reads_fs = "readFileSync" in src
    rec.pure_source_grep = reads_fs and len(mods) == 0
    rec.mixed_source_grep = reads_fs and len(mods) > 0
    rec.uses_sleep_or_timer = bool(JS_WALL_TIMER_RE.search(src))
    rec.sprint_patch_name = bool(SPRINT_PATCH_JS_RE.match(rel))

    score = 0.0
    reasons: list[str] = []
    if rec.pure_source_grep:
        score += 50.0
        reasons.append("pure_readFileSync_source_grep")
    elif len(mods) == 0:
        score += 40.0
        reasons.append("zero_unmocked_src_imports")
    elif rec.mixed_source_grep:
        score += 22.0
        reasons.append("mixed_readFileSync_source_grep")
    if rec.sprint_patch_name:
        score += 22.0
        reasons.append("sprint_one_off_file")
    if rec.test_count <= 2:
        score += 14.0
        reasons.append(f"tiny_file({rec.test_count}_tests)")
    elif rec.test_count <= 4:
        score += 8.0
        reasons.append(f"small_file({rec.test_count}_tests)")
    elif rec.test_count <= 6:
        score += 4.0
        reasons.append(f"narrow_file({rec.test_count}_tests)")
    mock_ratio = rec.mock_count / max(rec.test_count, 1)
    if mock_ratio >= 4.0:
        score += 14.0
        reasons.append(f"heavy_mocking({mock_ratio:.1f}/test)")
    elif mock_ratio >= 2.5:
        score += 6.0
        reasons.append(f"moderate_mocking({mock_ratio:.1f}/test)")
    if rec.uses_sleep_or_timer:
        score += 10.0
        reasons.append("wall_clock_setTimeout")
    if rec.assert_count == 0 and rec.test_count > 0:
        score += 25.0
        reasons.append("zero_asserts")

    rec.score = round(score, 1)
    rec.reasons = reasons
    return rec


def _plan_python_purge(
    records: list[TestAuditRecord],
    test_to_lines: dict[str, set[tuple[str, int]]],
    max_marginal_loss_phase2: int,
    max_total_loss_ratio: float,
    min_score_phase1: float,
    min_score_phase2: float,
) -> dict[str, Any]:
    """Greedy set-cover purge over Python test files with strict coverage guardrails."""
    line_counts: Counter[tuple[str, int]] = Counter()
    for rec in records:
        for key in test_to_lines.get(rec.path, set()):
            line_counts[key] += 1

    total_covered = len(line_counts)
    max_lines_drop = int(total_covered * max_total_loss_ratio)
    lines_dropped = 0

    candidates = [r for r in records if not r.protected]
    candidates.sort(key=lambda r: (-r.score, r.initial_unique_lines, r.test_count, -r.duration_sec, r.path))

    # Phase 1: Zero-coverage-loss subsumption (0 production lines lost)
    for rec in candidates:
        if rec.score < min_score_phase1:
            continue
        cov = test_to_lines.get(rec.path, set())
        marginal = sum(1 for key in cov if line_counts[key] == 1)
        if marginal == 0:
            rec.purge_candidate = True
            rec.purge_phase = "phase1_zero_cov_loss"
            rec.marginal_lines_lost = 0
            for key in cov:
                line_counts[key] -= 1

    # Phase 2: Bounded low-marginal-loss purge on scored low-value files
    for rec in candidates:
        if rec.purge_candidate or rec.score < min_score_phase2:
            continue
        cov = test_to_lines.get(rec.path, set())
        marginal = sum(1 for key in cov if line_counts[key] == 1)
        if marginal <= max_marginal_loss_phase2 and (lines_dropped + marginal) <= max_lines_drop:
            rec.purge_candidate = True
            rec.purge_phase = "phase2_low_marginal_loss"
            rec.marginal_lines_lost = marginal
            lines_dropped += marginal
            for key in cov:
                line_counts[key] -= 1

    remaining_covered = sum(1 for c in line_counts.values() if c > 0)
    return {
        "total_covered_lines_before": total_covered,
        "total_covered_lines_after": remaining_covered,
        "lines_dropped": lines_dropped,
        "retained_ratio": round(remaining_covered / max(total_covered, 1), 4),
    }


def _plan_js_purge(
    records: list[TestAuditRecord],
    min_score_js: float,
    min_mod_redundancy: int,
) -> dict[str, Any]:
    """Greedy module-coverage-preserving purge over JS Vitest files."""
    mod_counts: Counter[str] = Counter()
    for rec in records:
        for mod in rec.unmocked_modules:
            mod_counts[mod] += 1

    candidates = [r for r in records if not r.protected]
    candidates.sort(key=lambda r: (-r.score, len(r.unmocked_modules), r.test_count, -r.duration_sec, r.path))

    for rec in candidates:
        if rec.pure_source_grep or len(rec.unmocked_modules) == 0:
            rec.purge_candidate = True
            rec.purge_phase = "js_zero_src_imports"
            continue
        if rec.score < min_score_js:
            continue
        if all(mod_counts[mod] > min_mod_redundancy for mod in rec.unmocked_modules):
            rec.purge_candidate = True
            rec.purge_phase = "js_redundant_low_value"
            for mod in rec.unmocked_modules:
                mod_counts[mod] -= 1

    mods_before = len(mod_counts)
    mods_after = sum(1 for c in mod_counts.values() if c > 0)
    return {
        "js_modules_covered_before": mods_before,
        "js_modules_covered_after": mods_after,
    }


def _render_markdown(
    py_records: list[TestAuditRecord],
    js_records: list[TestAuditRecord],
    py_stats: dict[str, Any],
    js_stats: dict[str, Any],
) -> str:
    py_purge = [r for r in py_records if r.purge_candidate]
    js_purge = [r for r in js_records if r.purge_candidate]
    all_recs = py_records + js_records
    all_purge = py_purge + js_purge

    lines = [
        "# Low-Value Test Audit Report",
        "",
        "## Summary",
        "",
        "| Suite | Total Files | Purge Candidates | % Files Purged | Tests Removed | Lines Removed | Est. File Runtime Saved |",
        "|---|---:|---:|---:|---:|---:|---:|",
        f"| Python (`pytest`) | {len(py_records)} | {len(py_purge)} | {100.0 * len(py_purge) / max(len(py_records), 1):.1f}% | {sum(r.test_count for r in py_purge)} | {sum(r.loc for r in py_purge):,} | {sum(r.duration_sec for r in py_purge):.1f}s |",
        f"| Frontend (`Vitest`) | {len(js_records)} | {len(js_purge)} | {100.0 * len(js_purge) / max(len(js_records), 1):.1f}% | {sum(r.test_count for r in js_purge)} | {sum(r.loc for r in js_purge):,} | {sum(r.duration_sec for r in js_purge):.1f}s |",
        f"| **Total** | **{len(all_recs)}** | **{len(all_purge)}** | **{100.0 * len(all_purge) / max(len(all_recs), 1):.1f}%** | **{sum(r.test_count for r in all_purge)}** | **{sum(r.loc for r in all_purge):,}** | **{sum(r.duration_sec for r in all_purge):.1f}s** |",
        "",
        "## Coverage & Safety Preservation",
        "",
        f"- **Python backend covered lines retained:** {py_stats['total_covered_lines_after']:,} / {py_stats['total_covered_lines_before']:,} ({100.0 * py_stats['retained_ratio']:.2f}%, {py_stats['lines_dropped']} marginal lines dropped)",
        f"- **JS unmocked `frontend/src/` modules covered:** {js_stats['js_modules_covered_after']} / {js_stats['js_modules_covered_before']} (100% module coverage preserved)",
        f"- **Protected high-value files kept untouched:** {sum(1 for r in all_recs if r.protected)}",
        "",
        "## Breakdown by Purge Phase",
        "",
    ]
    phase_counts = Counter(r.purge_phase for r in all_purge)
    for phase, cnt in phase_counts.most_common():
        lines.append(f"- `{phase}`: **{cnt}** files")

    lines.extend(
        [
            "",
            "## Top 40 Highest-Score Purge Candidates",
            "",
            "| Score | File | Tests | LOC | Dur | Marginal Cov Loss | Reasons |",
            "|---:|---|---:|---:|---:|---:|---|",
        ]
    )
    for r in sorted(all_purge, key=lambda x: (-x.score, -x.duration_sec))[:40]:
        lines.append(
            f"| {r.score:.0f} | `{r.path}` | {r.test_count} | {r.loc} | {r.duration_sec:.2f}s | {r.marginal_lines_lost} | {', '.join(r.reasons)} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Identify low-value tests across Python and JS suites.")
    ap.add_argument("--root", type=Path, default=REPO_ROOT)
    ap.add_argument("--py-coverage", type=Path, default=None)
    ap.add_argument("--py-durations", type=Path, default=None)
    ap.add_argument("--js-json", type=Path, default=None)
    ap.add_argument("--git-history", type=int, default=500)
    ap.add_argument("--py-min-score-phase1", type=float, default=0.0)
    ap.add_argument("--py-min-score-phase2", type=float, default=7.0)
    ap.add_argument("--py-max-marginal-loss", type=int, default=35)
    ap.add_argument("--py-max-total-loss-ratio", type=float, default=0.068)
    ap.add_argument("--js-min-score", type=float, default=6.0)
    ap.add_argument("--js-min-mod-redundancy", type=int, default=1)
    ap.add_argument("--json-out", type=Path, default=None)
    ap.add_argument("--report-md", type=Path, default=None)
    ap.add_argument("--apply", action="store_true", help="Delete all flagged purge candidates from disk.")
    args = ap.parse_args()

    root = args.root.resolve()
    ci_refs = _discover_ci_referenced_tests(root)
    churn = _git_churn(root, args.git_history)

    test_to_lines: dict[str, set[tuple[str, int]]] = {}
    if args.py_coverage:
        test_to_lines, _ = _load_py_coverage_contexts(args.py_coverage, root)
    line_freq: Counter[tuple[str, int]] = Counter()
    for cov in test_to_lines.values():
        for key in cov:
            line_freq[key] += 1

    py_durations = _load_py_durations(args.py_durations) if args.py_durations else {}
    js_durations = _load_js_durations(args.js_json, root)

    py_paths = sorted(os.path.relpath(p, root) for p in glob.glob(str(root / "tests/**/test_*.py"), recursive=True))
    js_paths = sorted(
        os.path.relpath(p, root) for p in glob.glob(str(root / "frontend/src/__tests__/**/*.test.js"), recursive=True)
    )

    py_records = [
        _analyze_python_file(rel, root, ci_refs, churn, py_durations, test_to_lines, line_freq) for rel in py_paths
    ]
    js_records = [_analyze_js_file(rel, root, ci_refs, churn, js_durations) for rel in js_paths]

    py_stats = _plan_python_purge(
        py_records,
        test_to_lines,
        max_marginal_loss_phase2=args.py_max_marginal_loss,
        max_total_loss_ratio=args.py_max_total_loss_ratio,
        min_score_phase1=args.py_min_score_phase1,
        min_score_phase2=args.py_min_score_phase2,
    )
    # Never purge a Python test file whose fixtures/helpers are imported by a kept test or helper
    py_deps = _discover_imported_py_tests(root, py_paths)
    py_by_path = {r.path: r for r in py_records}
    for importer, targets in py_deps.items():
        if importer not in py_by_path:
            for dep in targets:
                dep_rec = py_by_path.get(dep)
                if dep_rec and dep_rec.purge_candidate:
                    dep_rec.purge_candidate = False
                    dep_rec.purge_phase = ""
                    dep_rec.protected = True
                    dep_rec.protected_reason = f"imported_by:{importer}"
    changed = True
    while changed:
        changed = False
        for rec in py_records:
            if rec.purge_candidate:
                continue
            for dep in py_deps.get(rec.path, ()):
                dep_rec = py_by_path.get(dep)
                if dep_rec and dep_rec.purge_candidate:
                    dep_rec.purge_candidate = False
                    dep_rec.purge_phase = ""
                    dep_rec.protected = True
                    dep_rec.protected_reason = f"imported_by:{rec.path}"
                    changed = True

    js_stats = _plan_js_purge(
        js_records,
        min_score_js=args.js_min_score,
        min_mod_redundancy=args.js_min_mod_redundancy,
    )
    # Never purge a JS test file imported by a kept JS test or helper
    js_deps = _discover_imported_js_tests(root, js_paths)
    js_by_path = {r.path: r for r in js_records}
    for importer, targets in js_deps.items():
        if importer not in js_by_path:
            for dep in targets:
                dep_rec = js_by_path.get(dep)
                if dep_rec and dep_rec.purge_candidate:
                    dep_rec.purge_candidate = False
                    dep_rec.purge_phase = ""
                    dep_rec.protected = True
                    dep_rec.protected_reason = f"imported_by:{importer}"
    changed = True
    while changed:
        changed = False
        for rec in js_records:
            if rec.purge_candidate:
                continue
            for dep in js_deps.get(rec.path, ()):
                dep_rec = js_by_path.get(dep)
                if dep_rec and dep_rec.purge_candidate:
                    dep_rec.purge_candidate = False
                    dep_rec.purge_phase = ""
                    dep_rec.protected = True
                    dep_rec.protected_reason = f"imported_by:{rec.path}"
                    changed = True

    md = _render_markdown(py_records, js_records, py_stats, js_stats)
    print(md)

    if args.report_md:
        args.report_md.write_text(md, encoding="utf-8")
    if args.json_out:
        payload = {
            "python_stats": py_stats,
            "js_stats": js_stats,
            "python_purge": [r.path for r in py_records if r.purge_candidate],
            "js_purge": [r.path for r in js_records if r.purge_candidate],
            "records": [asdict(r) for r in (py_records + js_records)],
        }
        args.json_out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    if args.apply:
        removed = 0
        for rec in py_records + js_records:
            if rec.purge_candidate:
                target = root / rec.path
                if target.is_file():
                    target.unlink()
                    removed += 1
        print(f"Applied purge: deleted {removed} test files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
