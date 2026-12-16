"""OS9-UI-18: every error slug the server can send has words in the interface's language
(frontend/src/error-text.js MESSAGES), unless the error carries its own sentence (text=said(...)),
which the page shows in the reader's language. Otherwise a German reader sees only a sentence
picked by the status code."""

import ast
import pathlib
import re

from backend.errors import ERROR_SLUGS

ROOT = pathlib.Path(__file__).resolve().parents[1]
# slugs the interface words by itself, outside MESSAGES (explain() in error-text.js)
WORDED_ELSEWHERE = {"ai_off_for_role"}
# the replacement guide words its own refusals (drive-replace-guide.js outWhySaid, rg.out_*); "failed" shows the
# pool tool's own last line, which is what went wrong
WORDED_ELSEWHERE |= {
    f"drive_out_{k}"
    for k in ("ambiguous", "elsewhere", "failed", "no_member", "no_status", "not_out", "not_there", "read_only")
}

# an app's own name (mkt-q): app-address.js addressError words its refusals (appaddr.*)
WORDED_ELSEWHERE |= {f"app_name_{k}" for k in ("bad", "reserved", "taken", "no_web", "kiboto", "missing")}


def _messages() -> set[str]:
    text = (ROOT / "frontend" / "src" / "error-text.js").read_text(encoding="utf-8")
    block = text[text.index("const MESSAGES = {") : text.index("\n};", text.index("const MESSAGES = {"))]
    return set(re.findall(r"^\s+(\w+): \(\) =>", block, re.M))


# slugs built at run time (f"list_{e.key}"): the prefix, and the file and exception class whose first argument is the rest
# (OS10-UI-17b: Video family-list refusals had no words)
FAMILIES = {
    "list_": ("backend/services/video_lists.py", "ListError"),
    "drive_out_": ("backend/hardware/pal/drive_out.py", "_refuse"),  # drvcv-i: taking a drive out of use
    "app_name_": ("backend/services/app_names.py", "AddressError"),  # mkt-q: an app's own name
}


def _family(prefix: str) -> set[str]:
    rel, cls = FAMILIES[prefix]
    keys = set()
    for node in ast.walk(ast.parse((ROOT / rel).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == cls and node.args:
            if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                keys.add(prefix + node.args[0].value)
    return keys


def _fstring_prefix(node: ast.AST) -> str | None:
    """The fixed start of an f-string slug (f"list_{key}" -> "list_"), else None."""
    if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
        return str(node.values[0].value)
    return None


def _sent_without_words() -> dict[str, str]:
    """slug -> one place that sends it with no sentence of its own."""
    found: dict[str, str] = {}
    for path in (ROOT / "backend").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name not in ("ApiError", "ShownServerError", "error_response"):
                continue
            kw = {k.arg: k.value for k in node.keywords}
            slug = node.args[2] if len(node.args) > 2 and name != "ShownServerError" else kw.get("error")
            described = "text" in kw or (name == "ApiError" and len(node.args) > 3)
            where = f"{path.relative_to(ROOT)}:{node.lineno}"
            if isinstance(slug, ast.Constant) and isinstance(slug.value, str) and not described:
                found.setdefault(slug.value, where)
            prefix = _fstring_prefix(slug) if slug is not None else None
            if prefix is not None and not described:
                assert prefix in FAMILIES, f"{where}: a slug built at run time; name its family in FAMILIES"
                for key in _family(prefix):
                    found.setdefault(key, where)
    return found


def test_every_error_slug_has_words():
    words = _messages() | WORDED_ELSEWHERE
    sent = _sent_without_words()
    assert {"weak_password", "too_many_uploads", "watch_role", "list_full"} <= set(sent)  # the scan sees them
    missing = {slug: where for slug, where in sent.items() if slug not in words}
    missing |= {slug: "backend/errors.py ERROR_SLUGS" for slug in ERROR_SLUGS.values() if slug not in words}
    assert not missing, f"error slugs with no words in frontend/src/error-text.js MESSAGES: {missing}"
