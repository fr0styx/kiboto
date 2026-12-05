"""OS9-UI-23f: every kind of entry the security log can hold reads as a sentence in Activity
(frontend/src/components/history-signins.js), never as its raw name."""

import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
WRITERS = {"log_security_event", "_audit", "_log"}  # _audit/_log: the modules' own wrappers of it
# kinds written by name families: history-signins.js has one sentence for each family
FAMILIES = ("confirm.", "storage.", "iscsi.", "tiering.", "scripts.", "ha.", "videos.", "auth.passkey.")


def _wraps_security_log(tree: ast.Module, name: str) -> bool:
    if name == "log_security_event":
        return True
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return "log_security_event" in ast.unparse(node)
    return False


def _kinds() -> set[str]:
    kinds = set()
    for path in (ROOT / "backend").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and node.args):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name not in WRITERS or not _wraps_security_log(tree, name):
                continue
            first = node.args[0]
            values = [first] if isinstance(first, ast.Constant) else []
            if isinstance(first, ast.IfExp):
                values = [first.body, first.orelse]
            kinds |= {v.value for v in values if isinstance(v, ast.Constant) and isinstance(v.value, str)}
    return kinds


def test_every_security_log_kind_has_words():
    words = (ROOT / "frontend" / "src" / "components" / "history-signins.js").read_text(encoding="utf-8")
    known = set(re.findall(r"^\s*'([a-z0-9_.]+)': \[", words, re.M))
    kinds = _kinds()
    assert {"auth.login.success", "storage.pool_grow", "family_portal.on", "redfish.enabled"} <= kinds
    missing = sorted(k for k in kinds if k not in known and not k.startswith(FAMILIES))
    assert not missing, f"no words in history-signins.js for {missing}"
