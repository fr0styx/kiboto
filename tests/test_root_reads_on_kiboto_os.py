"""Kiboto OS: what only root may read (the pools that could be imported, the kernel's log) is read
in the host door; the web process got "permission denied" and showed nothing."""

import subprocess

from backend import door
from backend.hardware import kernel_telemetry
from backend.hardware.pal import generic_linux as gl
from backend.services import host_door


def test_pools_to_import_are_listed_through_the_door(monkeypatch):
    asked = []
    monkeypatch.setattr(gl, "_through_door", lambda op, here, **kw: asked.append(op) or [{"pool_id": "old"}])
    adapter = gl.GenericLinuxStorageAdapter.__new__(gl.GenericLinuxStorageAdapter)
    assert adapter.discover_external_pools() == [{"pool_id": "old"}] and asked == ["storage.discover_pools"]
    assert "storage.discover_pools" in host_door.OPERATIONS


def test_the_kernels_log_comes_through_the_door(monkeypatch):
    asked = []

    def via(op, here, **kw):
        asked.append((op, kw))
        return {"available": True, "alerts": [], "recent_lines": ["x"]}

    monkeypatch.setattr(door, "via", via)
    assert kernel_telemetry.get_categorized_dmesg(50)["recent_lines"] == ["x"]
    assert asked == [("diagnostics.dmesg", {"max_lines": 50})]


def test_a_door_that_refuses_says_the_log_is_not_there(monkeypatch):
    def refuses(op, here, **kw):
        raise RuntimeError("refused")

    monkeypatch.setattr(door, "via", refuses)
    got = kernel_telemetry.get_categorized_dmesg()
    assert got["available"] is False and got["recent_lines"] == []


def test_the_door_keeps_the_length_in_bounds(monkeypatch):
    seen = []
    monkeypatch.setattr(kernel_telemetry, "dmesg_here", lambda n: seen.append(n) or {"available": True})
    host_door._dmesg(10**9)
    host_door._dmesg(0)
    assert seen == [1000, 1]


def test_only_the_kernels_own_lines_come_without_audit_records_and_secrets(monkeypatch):
    said = {
        "-k": "[Sat Dec 12 03:10:12 2026] I/O error, dev sda, sector 5\n"
        "[Sat Dec 12 03:10:13 2026] audit: type=1123 audit(1767000000.1:7): msg='COMMAND=/usr/bin/zebra'\n"
        "[Sat Dec 12 03:10:14 2026] cifs: mount failed, password=Hunter2-is-long\n",
        "-r": "<6>[    1.000000] Linux version 6.12\n<30>[    2.000000] systemd[1]: zebra\n more zebra\n"
        "<4>[    3.000000] ata1.00: failed command\n goes on\n<5>[    4.000000] audit: type=1400 zebra\n",
    }
    asked = []

    def run(cmd, **_kw):
        asked.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, said[cmd[1]], "")

    monkeypatch.setattr(kernel_telemetry.subprocess, "run", run)
    got = kernel_telemetry.dmesg_here()
    assert [line[27:47] for line in got["recent_lines"]] == ["I/O error, dev sda, ", "cifs: mount failed, "]
    assert "Hunter2" not in str(got) and "zebra" not in str(got) and len(asked) == 1
    said["-k"] = ""  # nothing serious, or a dmesg that knows neither -k nor -T: all levels, sorted out here
    got = kernel_telemetry.dmesg_here()
    assert got["recent_lines"] == [
        "[    1.000000] Linux version 6.12",
        "[    3.000000] ata1.00: failed command",
        " goes on",
    ]


def test_what_hides_secrets_leaves_the_kernels_words_about_drives_alone():
    """Drive health and the list of damaged files read these lines word by word."""
    from tests.test_drive_health_rebuild import TestSignals
    from tests.test_mkt_b_damaged_files import KERNEL

    for lines in (KERNEL, TestSignals.LINES):
        assert kernel_telemetry.kernels_own("\n".join(lines)) == [line for line in lines if line.strip()]


def test_dmesg_and_machine_key_errors_return_static_strings(monkeypatch):
    from backend import machine_key

    def raise_err(exc):
        def _run(*a, **kw):
            raise exc

        return _run

    for exc, expected in (
        (subprocess.TimeoutExpired(["dmesg"], 2.0), "dmesg timed out"),
        (FileNotFoundError("/secret/internal/dmesg"), "dmesg not found"),
        (PermissionError("/secret/internal/kmsg"), "dmesg permission denied"),
    ):
        monkeypatch.setattr(kernel_telemetry.subprocess, "run", raise_err(exc))
        got = kernel_telemetry.dmesg_here()
        assert got["available"] is False and got["error"] == expected
        assert "/secret/internal" not in got["error"]

    monkeypatch.setattr(door, "via", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("internal stack /etc/secret")))
    got = kernel_telemetry.get_categorized_dmesg()
    assert got["available"] is False and got["error"] == "dmesg unavailable"

    for exc, expected in (
        (subprocess.TimeoutExpired(["btrfs"], 60), "command timed out"),
        (FileNotFoundError("/secret/bin/btrfs"), "command not found"),
        (PermissionError("/secret/bin/btrfs"), "permission denied"),
        (OSError("raw kernel detail /dev/secret"), "command failed"),
    ):
        monkeypatch.setattr(machine_key.subprocess, "run", raise_err(exc))
        code, out, err = machine_key.run(["btrfs"])
        assert (code, out, err) == (127, "", expected)
