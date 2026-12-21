#!/usr/bin/env python3
"""Audit and safely prune dead code across Python, JS, CSS, locales, and scripts.

Detects:
  1. Dead top-level Python functions/classes and class methods via iterative
     fixed-point AST + token reachability (excluding decorated routes/handlers,
     dunders, stdlib overrides, generated response models, and test-reset hooks).
  2. Dead frontend JS exported symbols (0 internal calls, 0 other prod refs).
  3. Strictly static unreferenced CSS rules (excluding dynamic template-literal
     prefixes, state/theme prefixes, and test-referenced selectors).
  4. Strictly unused locale keys across all 5 language files (excluding dynamic
     key prefixes, plural stems, server-side prefixes, and test references).
  5. Orphaned standalone scripts in `scripts/`.

Usage:
    python scripts/audit_dead_code.py --report-md /tmp/dead_code.md --json-out /tmp/dead_code.json
    python scripts/audit_dead_code.py --apply-css --apply-locales
"""

from __future__ import annotations

import argparse
import ast
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

TOKEN_RE = re.compile(r"\b[A-Za-z_$][A-Za-z0-9_$]*\b")
DOTTED_KEY_RE = re.compile(r"[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+")
JS_EXPORT_RE = re.compile(r"^export\s+(?:async\s+)?(?:function|const|let|var|class)\s+([A-Za-z_$][A-Za-z0-9_$]*)", re.M)
CSS_CLASS_RE = re.compile(r"\.([a-zA-Z][a-zA-Z0-9_-]{2,})")

# Stdlib/framework method overrides invoked dynamically by base classes.
STDLIB_METHOD_OVERRIDES: frozenset[str] = frozenset(
    {
        "handle_starttag",
        "handle_endtag",
        "handle_data",
        "handle_comment",
        "handle_entityref",
        "handle_charref",
        "version_string",
        "log_message",
        "do_GET",
        "do_POST",
        "do_PUT",
        "do_DELETE",
        "do_HEAD",
        "do_OPTIONS",
        "readinto",
        "readinto1",
        "readable",
        "writable",
        "seekable",
        "fileno",
        "isatty",
        "truncate",
        "readline",
        "readlines",
        "writelines",
        "format",
        "emit",
        "filter",
        "run",
        "setUp",
        "tearDown",
    }
)

# Locale prefixes exported to backend/locales/*.json or constructed dynamically.
LOCALE_PROTECTED_PREFIXES: tuple[str, ...] = (
    "alert.",
    "ev.",
    "dh.label.",
    "dh.f.",
    "gate.",
    "outside.",
    "confirm.",
    "srv.",
    "nav.",
    "err.",
    "role.",
    "scope.",
    "widget.",
    "theme.",
    "audit.",
)

# CSS prefixes commonly toggled dynamically via JS state/theme helpers.
CSS_PROTECTED_PREFIXES: tuple[str, ...] = (
    "is-",
    "has-",
    "theme-",
    "mode-",
    "kb-",
    "no-",
    "os-",
    "light-",
    "dark-",
    "zi-",
    "h-",
    "s-",
    "bg-",
    "dot-",
    "role-",
    "smart-test-status-",
    "smart-report-badge-",
    "space-kind-",
    "fm-ico-",
    "banner-",
    "led-",
    "proto-",
    "sec-",
)

LOCALE_FILES: tuple[str, ...] = (
    "frontend/src/locales/en.js",
    "frontend/src/locales/de.js",
    "frontend/src/locales/es.js",
    "frontend/src/locales/fr.js",
    "frontend/src/locales/zh.js",
)


def _read_glob_map(root: Path, patterns: list[str], exclude: tuple[str, ...] = ()) -> dict[str, str]:
    out: dict[str, str] = {}
    for pat in patterns:
        for p in sorted(root.glob(pat)):
            if not p.is_file():
                continue
            rel = str(p.relative_to(root))
            if any(x in rel for x in exclude):
                continue
            out[rel] = p.read_text(encoding="utf-8", errors="ignore")
    return out


def _scan_dead_python(root: Path) -> dict[str, Any]:
    prod_py = _read_glob_map(root, ["app.py", "backend/**/*.py", "scripts/**/*.py"], exclude=("__pycache__",))
    extra_prod = _read_glob_map(
        root,
        [
            "packaging/**/*",
            "Dockerfile*",
            "docker-compose*.yml",
            ".github/workflows/*.yml",
            "frontend/src/**/*.js",
            "frontend/scripts/**/*",
        ],
        exclude=("/__tests__/", "/locales/", "__pycache__"),
    )
    extra_toks: set[str] = set()
    for txt in extra_prod.values():
        extra_toks.update(TOKEN_RE.findall(txt))

    test_toks: set[str] = set()
    for p in root.glob("tests/**/*.py"):
        if p.is_file():
            test_toks.update(TOKEN_RE.findall(p.read_text(encoding="utf-8", errors="ignore")))

    defs: dict[tuple[str, str], dict[str, Any]] = {}
    file_other_toks: dict[str, set[str]] = {}
    for rel, txt in prod_py.items():
        if not rel.startswith("backend/") or rel.endswith("__init__.py") or rel == "backend/models/responses.py":
            file_other_toks[rel] = set(TOKEN_RE.findall(txt))
            continue
        try:
            tree = ast.parse(txt)
        except SyntaxError:
            file_other_toks[rel] = set(TOKEN_RE.findall(txt))
            continue
        lines = txt.splitlines()
        removable_ranges: list[tuple[int, int]] = []
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            name = node.name
            if name.startswith("__") or name in ("main", "router", "app", "lifespan"):
                continue
            if getattr(node, "decorator_list", None):
                continue
            end_ln = getattr(node, "end_lineno", node.lineno) or node.lineno
            seg = "\n".join(lines[node.lineno - 1 : end_ln])
            body_toks = set(TOKEN_RE.findall(seg))
            body_toks.discard(name)
            defs[(rel, name)] = {
                "path": rel,
                "name": name,
                "lineno": node.lineno,
                "end_lineno": end_ln,
                "loc": end_ln - node.lineno + 1,
                "kind": type(node).__name__,
                "body_toks": body_toks,
                "in_tests": name in test_toks,
                "is_test_hook": bool(re.search(r"(?:for_tests|reset_.*state|clear_.*cache|reset_protected)", name)),
            }
            removable_ranges.append((node.lineno, end_ln))
        kept = [ln for i, ln in enumerate(lines, 1) if not any(a <= i <= b for a, b in removable_ranges)]
        file_other_toks[rel] = set(TOKEN_RE.findall("\n".join(kept)))

    alive = set(defs.keys())
    dead: list[dict[str, Any]] = []
    while True:
        live_toks = set(extra_toks)
        for toks in file_other_toks.values():
            live_toks.update(toks)
        for key in alive:
            live_toks.update(defs[key]["body_toks"])
        newly_dead = [k for k in alive if defs[k]["name"] not in live_toks]
        if not newly_dead:
            break
        for k in newly_dead:
            alive.remove(k)
            rec = {kk: vv for kk, vv in defs[k].items() if kk != "body_toks"}
            dead.append(rec)

    # Also scan dead class methods (excluding stdlib overrides)
    tok_files: dict[str, set[str]] = defaultdict(set)
    fcounts: dict[str, dict[str, int]] = {}
    for rel, txt in prod_py.items():
        c: dict[str, int] = defaultdict(int)
        for tok in TOKEN_RE.findall(txt):
            c[tok] += 1
            tok_files[tok].add(rel)
        fcounts[rel] = c

    dead_methods: list[dict[str, Any]] = []
    for rel, txt in sorted(prod_py.items()):
        if not rel.startswith("backend/") or rel == "backend/models/responses.py":
            continue
        try:
            tree = ast.parse(txt)
        except SyntaxError:
            continue
        c = fcounts[rel]
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            for item in node.body:
                if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                name = item.name
                if name.startswith("__") or name in STDLIB_METHOD_OVERRIDES or item.decorator_list:
                    continue
                if c[name] == 1 and not (tok_files[name] - {rel}) and name not in extra_toks:
                    end_ln = getattr(item, "end_lineno", item.lineno) or item.lineno
                    dead_methods.append(
                        {
                            "path": rel,
                            "name": f"{node.name}.{name}",
                            "lineno": item.lineno,
                            "end_lineno": end_ln,
                            "loc": end_ln - item.lineno + 1,
                            "kind": "Method",
                            "in_tests": name in test_toks,
                        }
                    )

    dead.sort(key=lambda x: (-x["loc"], x["path"], x["lineno"]))
    dead_methods.sort(key=lambda x: (-x["loc"], x["path"], x["lineno"]))
    return {"defs": dead, "methods": dead_methods}


def _scan_dead_js_exports(root: Path) -> list[dict[str, Any]]:
    fe_texts = _read_glob_map(
        root,
        [
            "frontend/index.html",
            "frontend/console-share/index.html",
            "frontend/watch/index.html",
            "frontend/port-test/index.html",
            "frontend/src/**/*.js",
            "frontend/src/**/*.html",
            "frontend/src/**/*.css",
            "frontend/scripts/**/*",
            "vite.config.mjs",
            "package.json",
            "backend/**/*.py",
        ],
        exclude=("/__tests__/", "/locales/", "__pycache__"),
    )
    tok_files: dict[str, set[str]] = defaultdict(set)
    fcounts: dict[str, dict[str, int]] = {}
    for rel, txt in fe_texts.items():
        c: dict[str, int] = defaultdict(int)
        for tok in TOKEN_RE.findall(txt):
            c[tok] += 1
            tok_files[tok].add(rel)
        fcounts[rel] = c

    test_toks: set[str] = set()
    for p in root.glob("frontend/src/__tests__/**/*.js"):
        if p.is_file():
            test_toks.update(TOKEN_RE.findall(p.read_text(encoding="utf-8", errors="ignore")))

    dead: list[dict[str, Any]] = []
    for rel, txt in sorted(fe_texts.items()):
        if not (rel.startswith("frontend/src/") and rel.endswith(".js")):
            continue
        if rel.endswith(".generated.js"):
            continue
        c = fcounts[rel]
        for m in JS_EXPORT_RE.finditer(txt):
            sym = m.group(1)
            if c[sym] == 1 and not (tok_files[sym] - {rel}):
                in_tests = sym in test_toks
                is_test_hook = bool(re.search(r"(?:ForTest|reset|Reset|_setAtLoad|_set[A-Z]|ForTesting)", sym))
                ln = txt[: m.start()].count("\n") + 1
                dead.append(
                    {
                        "path": rel,
                        "name": sym,
                        "lineno": ln,
                        "in_tests": in_tests,
                        "is_test_hook": is_test_hook,
                    }
                )
    return dead


def _find_dead_css(root: Path, apply_prune: bool = False) -> dict[str, Any]:
    fe_non_css = _read_glob_map(
        root,
        [
            "frontend/index.html",
            "frontend/console-share/index.html",
            "frontend/watch/index.html",
            "frontend/port-test/index.html",
            "frontend/src/**/*.js",
            "frontend/src/**/*.html",
            "frontend/scripts/**/*",
            "vite.config.mjs",
            "backend/**/*.py",
        ],
        exclude=("/__tests__/", "/locales/", "__pycache__"),
    )
    live_toks: set[str] = set()
    dyn_prefixes: set[str] = set(CSS_PROTECTED_PREFIXES)
    for rel, txt in fe_non_css.items():
        live_toks.update(re.findall(r"[A-Za-z0-9_-]+", txt))
        if rel.endswith((".js", ".mjs")):
            dyn_prefixes.update(re.findall(r"([a-zA-Z][a-zA-Z0-9_-]+-)\$\{", txt))
            dyn_prefixes.update(re.findall(r"""['"]([a-zA-Z][a-zA-Z0-9_-]+-)['"]\s*\+""", txt))

    test_toks: set[str] = set()
    for pat in ("tests/**/*.py", "frontend/src/__tests__/**/*.js"):
        for p in root.glob(pat):
            if p.is_file():
                test_toks.update(re.findall(r"[A-Za-z0-9_-]+", p.read_text(encoding="utf-8", errors="ignore")))

    def is_dead_class(cls: str) -> bool:
        if cls in live_toks or cls in test_toks:
            return False
        return not any(cls.startswith(pref) for pref in dyn_prefixes)

    rule_re = re.compile(r"(?m)^([ \t]*[^{}@/\n][^{}@]*?)\s*\{([^{}]*)\}[ \t]*\n?")
    files_report: list[dict[str, Any]] = []
    total_rules = 0
    total_lines = 0

    for p in sorted(root.glob("frontend/src/styles/**/*.css")):
        rel = str(p.relative_to(root))
        txt = p.read_text(encoding="utf-8", errors="ignore")
        # Track @keyframes ranges so we never touch animation stops
        kf_ranges: list[tuple[int, int]] = []
        for km in re.finditer(r"@keyframes\b[^{]*\{", txt):
            depth = 1
            idx = km.end()
            while idx < len(txt) and depth > 0:
                if txt[idx] == "{":
                    depth += 1
                elif txt[idx] == "}":
                    depth -= 1
                idx += 1
            kf_ranges.append((km.start(), idx))

        spans_to_drop: list[tuple[int, int, int, list[str]]] = []
        for m in rule_re.finditer(txt):
            if any(a <= m.start() < b for a, b in kf_ranges):
                continue
            sel = m.group(1).strip()
            if not sel or sel.startswith(("from", "to", "/*", "*")) or sel[0].isdigit():
                continue
            parts = [part.strip() for part in sel.split(",") if part.strip()]
            if not parts:
                continue
            all_dead = True
            matched: set[str] = set()
            for part in parts:
                if ":not(" in part or "/*" in part:
                    all_dead = False
                    break
                classes = CSS_CLASS_RE.findall(part)
                pdead = [c for c in classes if is_dead_class(c)]
                if not pdead:
                    all_dead = False
                    break
                matched.update(pdead)
            if all_dead and matched:
                loc = m.group(0).rstrip("\n").count("\n") + 1
                spans_to_drop.append((m.start(), m.end(), loc, sorted(matched)))

        if spans_to_drop:
            f_lines = sum(x[2] for x in spans_to_drop)
            total_rules += len(spans_to_drop)
            total_lines += f_lines
            files_report.append(
                {
                    "path": rel,
                    "rules": len(spans_to_drop),
                    "lines": f_lines,
                    "sample_classes": sorted({c for _, _, _, cs in spans_to_drop for c in cs})[:10],
                }
            )
            if apply_prune:
                out_parts: list[str] = []
                pos = 0
                for a, b, _, _ in spans_to_drop:
                    out_parts.append(txt[pos:a])
                    pos = b
                out_parts.append(txt[pos:])
                cleaned = re.sub(r"\n{3,}", "\n\n", "".join(out_parts))
                p.write_text(cleaned, encoding="utf-8")

    files_report.sort(key=lambda x: (-x["lines"], x["path"]))
    return {"total_rules": total_rules, "total_lines": total_lines, "files": files_report}


def _find_dead_locales(root: Path, apply_prune: bool = False) -> dict[str, Any]:
    en_path = root / LOCALE_FILES[0]
    if not en_path.is_file():
        return {"unused_keys": [], "lines_across_5_locales": 0}
    en_txt = en_path.read_text(encoding="utf-8", errors="ignore")
    key_line_re = re.compile(r"""^[ \t]*['"]([a-zA-Z0-9_.-]+)['"]\s*:""", re.M)
    en_keys = key_line_re.findall(en_txt)

    prod_files = _read_glob_map(
        root,
        [
            "frontend/index.html",
            "frontend/console-share/index.html",
            "frontend/watch/index.html",
            "frontend/port-test/index.html",
            "frontend/src/**/*.js",
            "frontend/src/**/*.html",
            "frontend/scripts/**/*",
            "backend/**/*.py",
            "scripts/**/*.py",
            "docs/**/*.json",
        ],
        exclude=("/locales/", "/__tests__/", "__pycache__"),
    )
    seen_keys: set[str] = set()
    dyn_prefixes: set[str] = set(LOCALE_PROTECTED_PREFIXES)
    for txt in prod_files.values():
        seen_keys.update(DOTTED_KEY_RE.findall(txt))
        dyn_prefixes.update(re.findall(r"([a-zA-Z0-9_.-]+\.)\$\{", txt))
        dyn_prefixes.update(re.findall(r"""['"]([a-zA-Z0-9_.-]+\.)['"]\s*\+""", txt))
        dyn_prefixes.update(re.findall(r"([a-zA-Z0-9_.-]+_)\$\{", txt))
        dyn_prefixes.update(re.findall(r"""['"]([a-zA-Z0-9_.-]+_)['"]\s*\+""", txt))
        dyn_prefixes.update(re.findall(r"""f['"]([a-zA-Z0-9_.-]+[._])\{""", txt))

    test_seen: set[str] = set()
    for pat in ("tests/**/*.py", "frontend/src/__tests__/**/*.js"):
        for p in root.glob(pat):
            if p.is_file():
                test_seen.update(DOTTED_KEY_RE.findall(p.read_text(encoding="utf-8", errors="ignore")))

    dead_keys: list[str] = []
    for k in en_keys:
        base_k = re.sub(r"_(?:one|other|zero|few|many|two)$", "", k)
        if k in seen_keys or (base_k != k and base_k in seen_keys):
            continue
        if k in test_seen or (base_k != k and base_k in test_seen):
            continue
        if any(k.startswith(pref) for pref in dyn_prefixes):
            continue
        dead_keys.append(k)

    if apply_prune and dead_keys:
        dead_set = set(dead_keys)
        entry_re = re.compile(r"""^[ \t]*['"]([a-zA-Z0-9_.-]+)['"]\s*:""")
        for rel in LOCALE_FILES:
            lp = root / rel
            if not lp.is_file():
                continue
            lines = lp.read_text(encoding="utf-8").splitlines(keepends=True)
            kept: list[str] = []
            i = 0
            while i < len(lines):
                m = entry_re.match(lines[i])
                if m and m.group(1) in dead_set:
                    # Skip single-line or multi-line string entry ending in comma
                    while i < len(lines) and not lines[i].rstrip().endswith(","):
                        i += 1
                    i += 1
                    continue
                kept.append(lines[i])
                i += 1
            lp.write_text("".join(kept), encoding="utf-8")

    return {"unused_keys": dead_keys, "lines_across_5_locales": len(dead_keys) * len(LOCALE_FILES)}


def _scan_orphan_scripts(root: Path) -> list[dict[str, Any]]:
    non_test = _read_glob_map(
        root,
        [
            ".github/**/*",
            "package.json",
            "Dockerfile*",
            "packaging/**/*",
            "backend/**/*.py",
            "frontend/**/*",
            "scripts/**/*",
            "docs/**/*.md",
        ],
        exclude=("/__tests__/", "__pycache__"),
    )
    test_concat = "\n".join(
        p.read_text(encoding="utf-8", errors="ignore")
        for pat in ("tests/**/*.py", "frontend/src/__tests__/**/*.js")
        for p in root.glob(pat)
        if p.is_file()
    )
    orphans: list[dict[str, Any]] = []
    for p in sorted((root / "scripts").iterdir()):
        if not p.is_file() or p.name.startswith("__"):
            continue
        rel = str(p.relative_to(root))
        if rel == "scripts/audit_dead_code.py":
            continue
        base, stem = p.name, p.stem
        refs = [
            k for k, v in non_test.items() if k != rel and (base in v or f"import {stem}" in v or f"from {stem}" in v)
        ]
        if not refs:
            loc = len(p.read_text(encoding="utf-8", errors="ignore").splitlines())
            orphans.append({"path": rel, "loc": loc, "in_tests": (base in test_concat or stem in test_concat)})
    return orphans


def _render_markdown(report: dict[str, Any]) -> str:
    py_defs = report["python"]["defs"]
    py_zero = [d for d in py_defs if not d["in_tests"]]
    py_test = [d for d in py_defs if d["in_tests"] and not d["is_test_hook"]]
    js_zero = [d for d in report["js_exports"] if not d["in_tests"] and not d["is_test_hook"]]
    js_test = [d for d in report["js_exports"] if d["in_tests"] and not d["is_test_hook"]]
    css = report["css"]
    loc = report["locales"]
    orphans = [o for o in report["orphan_scripts"] if not o["in_tests"]]

    lines = [
        "# Dead Code Audit Report",
        "",
        "| Category | Findings | Est. Lines |",
        "|---|---:|---:|",
        f"| Dead Python defs/classes (0 refs anywhere) | {len(py_zero)} | {sum(d['loc'] for d in py_zero):,} |",
        f"| Dead Python defs/classes (test-only, non-hook) | {len(py_test)} | {sum(d['loc'] for d in py_test):,} |",
        f"| Dead Python class methods | {len(report['python']['methods'])} | {sum(d['loc'] for d in report['python']['methods']):,} |",
        f"| Dead JS exports (0 refs anywhere) | {len(js_zero)} | — |",
        f"| Dead JS exports (test-only, non-hook) | {len(js_test)} | — |",
        f"| Strictly static dead CSS rules | {css['total_rules']} rules ({len(css['files'])} files) | {css['total_lines']:,} |",
        f"| Strictly unused locale keys (×5 locales) | {len(loc['unused_keys'])} keys | {loc['lines_across_5_locales']:,} |",
        f"| Orphaned scripts (0 refs anywhere) | {len(orphans)} | {sum(o['loc'] for o in orphans):,} |",
        "",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit and prune dead code across Python, JS, CSS, locales, and scripts.")
    ap.add_argument("--root", type=Path, default=REPO_ROOT)
    ap.add_argument("--json-out", type=Path, default=None)
    ap.add_argument("--report-md", type=Path, default=None)
    ap.add_argument("--apply-css", action="store_true", help="Remove verified dead static CSS rules.")
    ap.add_argument(
        "--apply-locales", action="store_true", help="Remove verified unused locale keys across all 5 locales."
    )
    args = ap.parse_args()

    root = args.root.resolve()
    report = {
        "python": _scan_dead_python(root),
        "js_exports": _scan_dead_js_exports(root),
        "css": _find_dead_css(root, apply_prune=args.apply_css),
        "locales": _find_dead_locales(root, apply_prune=args.apply_locales),
        "orphan_scripts": _scan_orphan_scripts(root),
    }
    md = _render_markdown(report)
    print(md)
    if args.report_md:
        args.report_md.write_text(md, encoding="utf-8")
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
