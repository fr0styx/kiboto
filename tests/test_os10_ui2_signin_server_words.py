"""OS10-UI-2: every sentence the routes before sign-in send by key (said() / SaidText) is in the sign-in part of
each language (frontend/scripts/build-en-boot.mjs SIGNIN_SERVER_KEYS), so a German kid outside their sign-in hours
or a person accepting an invite reads it in their language, not in English."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# the routes a person reaches before signing in, and the password rules they use
SOURCES = [
    "backend/api/auth.py",
    "backend/api/invites.py",
    "backend/api/passkeys.py",
    "backend/password_policy.py",
    "backend/leaked_passwords.py",
]


def _strings(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return _strings(node.body) + _strings(node.orelse)
    return []


def said_keys(source: str) -> set[str]:
    """srv.<key> of every said("key") and SaidText/SaidError(sentence, "key") in the source."""
    keys: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        pos = {"said": 0, "SaidText": 1, "SaidError": 1}.get(name or "")
        if pos is not None and len(node.args) > pos:
            keys.update(f"srv.{k}" for k in _strings(node.args[pos]))
    return keys


def listed_keys() -> set[str]:
    text = (ROOT / "frontend/scripts/build-en-boot.mjs").read_text(encoding="utf-8")
    block = re.search(r"SIGNIN_SERVER_KEYS = \[(.*?)\]", text, re.S)
    assert block, "SIGNIN_SERVER_KEYS is missing from build-en-boot.mjs"
    return set(re.findall(r"'([\w.]+)'", block.group(1)))


def test_said_keys_reads_both_forms():
    src = 'said("a" if x else "b", n=1)\nSaidText(f"x {n}", "c", n=n)\nerrors.SaidError("y", "d")\nsaid(k)\n'
    assert said_keys(src) == {"srv.a", "srv.b", "srv.c", "srv.d"}


def test_every_pre_sign_in_sentence_is_in_the_sign_in_part():
    found: set[str] = set()
    for rel in SOURCES:
        found |= said_keys((ROOT / rel).read_text(encoding="utf-8"))
    assert {"srv.outside_hours_daily", "srv.pw_too_short", "srv.pw_leaked"} <= found
    assert found - listed_keys() == set(), "add these to SIGNIN_SERVER_KEYS in frontend/scripts/build-en-boot.mjs"


def test_the_sign_in_parts_hold_them():
    listed = listed_keys()
    for lang in ("de", "fr", "es", "zh"):
        part = (ROOT / f"frontend/src/locales/signin-{lang}.js").read_text(encoding="utf-8")
        missing = [k for k in listed if f'"{k}"' not in part]
        assert missing == [], f"signin-{lang}.js lacks {missing}: run node frontend/scripts/build-en-boot.mjs"
