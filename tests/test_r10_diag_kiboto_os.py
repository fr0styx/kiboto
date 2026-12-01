"""D6: the diagnostics file says what is the machine's own on Kiboto OS."""

import io
import json
import zipfile

from backend import runtime
from backend.services import diag_more


def _zip(monkeypatch, managed):
    monkeypatch.setattr(runtime, "managed_host", lambda: managed)
    for name in ("app_health", "jobs_and_checks", "connectivity"):
        monkeypatch.setattr(diag_more, name, lambda: {})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        diag_more.write_into(zf)
    return zipfile.ZipFile(io.BytesIO(buf.getvalue()))


def test_kiboto_os_gets_its_own_part_and_a_failing_reader_says_why(monkeypatch):
    monkeypatch.setattr(diag_more, "_door_state", lambda: {"answers": False})
    monkeypatch.setattr(diag_more, "_packages", lambda: (_ for _ in ()).throw(OSError("dpkg-query missing")))
    monkeypatch.setattr(diag_more, "_firewall_state", lambda: {"enabled": True})
    monkeypatch.setattr(diag_more, "_boot_copies", lambda: {"root_fs": "btrfs"})
    monkeypatch.setattr(diag_more, "_secure_boot", lambda: {"status": "on"})
    monkeypatch.setattr(diag_more, "_network_trial", lambda: {"trial": None})
    monkeypatch.setattr(diag_more, "_drive_sleep", lambda: {"minutes": 0})
    zf = _zip(monkeypatch, True)
    part = json.loads(zf.read("kiboto_os.json"))
    assert part["root_service"]["answers"] is False and part["firewall"]["enabled"] is True
    assert part["packages"] == {"error": "OSError: dpkg-query missing"}  # the rest is still written
    assert "kiboto_os.json" in zf.read("README.txt").decode()


def test_elsewhere_no_such_part(monkeypatch):
    assert "kiboto_os.json" not in _zip(monkeypatch, False).namelist()
