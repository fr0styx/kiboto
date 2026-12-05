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


def _messages() -> set[str]:
    text = (ROOT / "frontend" / "src" / "error-text.js").read_text(encoding="utf-8")
    block = text[text.index("const MESSAGES = {") : text.index("\n};", text.index("const MESSAGES = {"))]
    return set(re.findall(r"^\s+(\w+): \(\) =>", block, re.M))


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
            if isinstance(slug, ast.Constant) and isinstance(slug.value, str) and not described:
                found.setdefault(slug.value, f"{path.relative_to(ROOT)}:{node.lineno}")
    return found


def test_every_error_slug_has_words():
    words = _messages() | WORDED_ELSEWHERE
    sent = _sent_without_words()
    assert {"weak_password", "too_many_uploads", "watch_role"} <= set(sent)  # the scan sees them
    missing = {slug: where for slug, where in sent.items() if slug not in words}
    missing |= {slug: "backend/errors.py ERROR_SLUGS" for slug in ERROR_SLUGS.values() if slug not in words}
    assert not missing, f"error slugs with no words in frontend/src/error-text.js MESSAGES: {missing}"
