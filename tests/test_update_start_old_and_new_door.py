"""The update hand-off speaks to the root service of 2.1.4 and to that of 2.1.3 (release check, 9 Dec)."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HAND_OFF = (ROOT / "scripts" / "update_start.py").read_text()

FAKE_DOOR = """
import json, os
class DoorError(RuntimeError):
    pass
def call(op, timeout=None, **kw):
    takes = json.loads(os.environ["KB_FAKE_TAKES"])
    if sorted(kw) != sorted(takes):
        raise DoorError(f"{op} takes {', '.join(sorted(takes))}")
    with open(os.environ["KB_FAKE_LOG"], "a") as f:
        f.write(json.dumps({"op": op, **kw}) + "\\n")
    return "rel"
"""


def _run(tmp_path, takes, argv=("img:1",)):
    pkg = tmp_path / "backend"
    pkg.mkdir(exist_ok=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "door.py").write_text(FAKE_DOOR)
    log = tmp_path / "log"
    log.write_text("")
    script = tmp_path / "hand_off.py"
    script.write_text(HAND_OFF)
    env = {"PYTHONPATH": str(tmp_path), "KB_FAKE_TAKES": __import__("json").dumps(takes), "KB_FAKE_LOG": str(log)}
    got = subprocess.run([sys.executable, str(script), *argv], env=env, capture_output=True, text=True)
    return got, [__import__("json").loads(line) for line in log.read_text().splitlines()]


def test_a_new_root_service_gets_the_password_fields(tmp_path):
    got, calls = _run(tmp_path, ["image", "password", "user_id", "version"], ("img:1", "2.1.4"))
    assert got.returncode == 0, got.stderr
    assert calls == [{"op": "update.start", "image": "img:1", "version": "2.1.4", "user_id": "", "password": ""}]


def test_an_older_root_service_gets_the_old_form(tmp_path):
    got, calls = _run(tmp_path, ["image", "version"])
    assert got.returncode == 0, got.stderr
    assert calls == [{"op": "update.start", "image": "img:1", "version": ""}]


def test_any_other_refusal_is_not_retried(tmp_path):
    got, calls = _run(tmp_path, ["image", "password", "user_id", "version", "extra"])
    assert got.returncode != 0 and "update.start takes" in got.stderr
    assert calls == []


def test_the_installer_carries_the_same_hand_off():
    install = (ROOT / "packaging" / "install.sh").read_text()
    m = re.search(r"\./venv/bin/python -c '([^']*)' \"\$image\"", install)
    assert m, "install.sh no longer hands the update over with python -c"
    assert m.group(1) == HAND_OFF.rstrip("\n")


def test_the_os_check_uses_the_hand_off_for_every_update():
    check = (ROOT / "scripts" / "os_install_check.sh").read_text()
    assert 'door.call("update.start"' not in check and 'door.call(\\"update.start\\"' not in check
    assert check.count("  update_start \\") == 2


def test_the_os_check_reverts_with_the_fields_this_root_service_takes():
    """Revert runs on this build, whose update.back also takes user_id and password (OS10-DOOR-7):
    sent without them the root service refused and the tag's install check failed."""
    from backend.services import host_door

    check = (ROOT / "scripts" / "os_install_check.sh").read_text()
    call = re.search(r'door\.call\("update\.back", ([^)]*)\)', check)
    assert call, "the check no longer reverts through the root service"
    sent = {a.split("=")[0].strip() for a in call.group(1).split(",")} - {"timeout"}
    assert sent == set(host_door.OPERATIONS["update.back"].args)
