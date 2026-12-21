"""Administrator scripts on Kiboto OS: executed through the host door as a transient systemd unit
(User=kiboto, Group=users, UMask=0002), with ProtectSystem=strict + ReadWritePaths + InaccessiblePaths
when limited to a single folder."""

import io
import json
import os
import signal
import subprocess
import threading
import time
import types
from pathlib import Path

import pytest

from backend import door, runtime
from backend.services import host_door
from backend.services import user_scripts as us
from backend.services import user_scripts_door as usd


@pytest.fixture
def box(tmp_path, monkeypatch):
    share = tmp_path / "share"
    share.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    work = tmp_path / "door-scripts"
    monkeypatch.setattr(us, "DATA_DIR", str(data))
    monkeypatch.setattr(us, "STATE_FILE", str(data / "user_scripts.json"))
    monkeypatch.setattr(us, "RUNS_FILE", str(data / "user_scripts_runs.json"))
    monkeypatch.setattr(us, "ALLOWED_BROWSE_ROOTS", [str(share)])
    monkeypatch.setattr(usd, "SCRIPT_WORK_DIR", str(work))
    us.reset_for_tests()

    import pwd

    me = types.SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
    monkeypatch.setattr(pwd, "getpwnam", lambda name: me)
    yield types.SimpleNamespace(tmp=tmp_path, share=share, data=data, work=work)
    for sid in list(us.running()):
        us.stop(sid)
    us.reset_for_tests()


def _fake_proc(output: bytes = b"ok\n", rc: int = 0, wait_fn=None):
    class FakeProc:
        def __init__(self):
            self.stdout = io.BytesIO(output)
            self.killed = False

        def wait(self, timeout=None):
            if wait_fn is not None:
                return wait_fn(self, timeout)
            return rc

        def kill(self):
            self.killed = True

    return FakeProc()


def test_unit_name_and_systemd_quoting():
    assert usd.unit("abc123_def-9") == "kiboto-script-abc123_def-9"
    for bad in ("", "../etc", "a b", "a;rm", "-bad", "x" * 33):
        with pytest.raises(ValueError):
            usd.unit(bad)
    assert usd._systemd_quote('/mnt/storage/My "Files"\\100%') == '"/mnt/storage/My \\"Files\\"\\\\100%"'
    for bad_path in ("/a\nb", "/a\rb", "/a\x00b"):
        with pytest.raises(ValueError):
            usd._systemd_quote(bad_path)


def test_unit_command_unrestricted_and_limited(box):
    unrestricted = {
        "id": "a1b2c3d4e5f6",
        "name": "Night tidy",
        "body": "echo hi\n",
        "limit_folder": "",
        "timeout_min": 10,
    }
    cmd = usd.unit_command(unrestricted, "/var/lib/kiboto-door/scripts/x/script", "kiboto", str(box.data))
    assert cmd[:6] == ["systemd-run", "--wait", "--pipe", "--quiet", "--collect", "--unit"]
    assert "kiboto-script-a1b2c3d4e5f6" in cmd
    assert "User=kiboto" in cmd and "Group=users" in cmd and "SupplementaryGroups=kiboto" in cmd
    assert "UMask=0002" in cmd and "NoNewPrivileges=yes" in cmd and "RuntimeMaxSec=660" in cmd
    assert "ProtectSystem=strict" not in cmd and "PrivateDevices=yes" not in cmd
    assert f'InaccessiblePaths="{os.path.realpath(box.data)}"' in cmd
    assert 'InaccessiblePaths=-"/run/kiboto-door"' in cmd
    assert "InaccessiblePaths=-/var/run/docker.sock" in cmd and "InaccessiblePaths=-/run/docker.sock" in cmd
    assert "--working-directory" in cmd and cmd[cmd.index("--working-directory") + 1] == "/"
    assert "--setenv=KIBOTO_SCRIPT=Night tidy" in cmd
    assert os.path.basename(cmd[-2]) in ("bash", "sh") and cmd[-1] == "/var/lib/kiboto-door/scripts/x/script"

    folder = box.share / "sp 100% dir"
    folder.mkdir()
    limited = {
        "id": "f6e5d4c3b2a1",
        "name": "Clean folder",
        "body": "#!/usr/bin/env python3\nprint(1)\n",
        "limit_folder": str(folder),
        "timeout_min": 5,
    }
    lcmd = usd.unit_command(
        limited,
        "/var/lib/kiboto-door/scripts/y/script",
        "kiboto",
        str(box.data),
        door_sock="/run/kiboto-door/door.sock",
    )
    assert "ProtectSystem=strict" in lcmd and "PrivateTmp=yes" in lcmd and "PrivateDevices=yes" in lcmd
    assert f'ReadWritePaths="{folder}"' in lcmd
    assert f'InaccessiblePaths="{os.path.realpath(box.data)}"' in lcmd
    assert 'InaccessiblePaths=-"/run/kiboto-door"' in lcmd
    assert "InaccessiblePaths=-/var/run/docker.sock" in lcmd and "InaccessiblePaths=-/run/docker.sock" in lcmd
    assert lcmd[lcmd.index("--working-directory") + 1] == str(folder)
    assert lcmd[-1] == "/var/lib/kiboto-door/scripts/y/script"  # shebang runs directly


def test_read_state_no_link_checks_symlink_owner_size_and_json(box):
    state = box.data / "user_scripts.json"
    state.write_text(json.dumps({"enabled": True, "scripts": []}), encoding="utf-8")
    assert usd.read_state_no_link(str(state), os.getuid(), 4096) == {"enabled": True, "scripts": []}

    link = box.data / "link.json"
    link.symlink_to(state)
    with pytest.raises(OSError):
        usd.read_state_no_link(str(link), os.getuid(), 4096)

    with pytest.raises(ValueError, match="regular file"):
        usd.read_state_no_link(str(state), os.getuid() + 1, 4096)

    with pytest.raises(ValueError, match="regular file"):
        usd.read_state_no_link(str(state), os.getuid(), 4)

    bad_json = box.data / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    with pytest.raises(ValueError, match="could not be read"):
        usd.read_state_no_link(str(bad_json), os.getuid(), 4096)

    list_json = box.data / "list.json"
    list_json.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="valid object"):
        usd.read_state_no_link(str(list_json), os.getuid(), 4096)


def test_run_in_door_validates_state_runs_and_cleans_up(box):
    saved = us.save({"name": "Tidy", "body": "#!/bin/sh\necho hi\n", "limit_folder": str(box.share)})
    # saved before 2.1.6 while the one switch for all scripts was off: the door reads it as held too
    Path(us.STATE_FILE).write_text(json.dumps({"enabled": False, "scripts": [saved]}), encoding="utf-8")
    with pytest.raises(ValueError, match="waits for the password"):
        us.run_in_door(saved["id"])

    us.set_paused(saved["id"], False)  # the page asked for the password first
    with pytest.raises(LookupError):
        us.run_in_door("missing12345")

    seen = {}

    def popen(cmd, **kw):
        seen["cmd"] = cmd
        seen["script_path"] = cmd[-1]
        seen["script_text"] = Path(cmd[-1]).read_text(encoding="utf-8")
        return _fake_proc(b"hello from unit\n", rc=0)

    res = us.run_in_door(saved["id"], popen=popen)
    assert res == {
        "exit_code": 0,
        "timed_out": False,
        "limit_failed": False,
        "output": "hello from unit\n",
        "output_bytes": len(b"hello from unit\n"),
    }
    assert seen["script_text"] == "#!/bin/sh\necho hi\n"
    assert not os.path.exists(seen["script_path"])  # per-run script directory cleaned up
    assert list(box.work.iterdir()) == []


def test_run_in_door_timeout_stop_and_namespace_failure(box):
    saved = us.save({"name": "Slow", "body": "sleep 60", "limit_folder": str(box.share), "timeout_min": 1})
    stopped = []

    def wait_timeout_then_zero(proc, timeout):
        if timeout == 60:
            raise subprocess.TimeoutExpired("systemd-run", timeout)
        return 0

    res = us.run_in_door(
        saved["id"],
        popen=lambda cmd, **kw: _fake_proc(b"partial\n", wait_fn=wait_timeout_then_zero),
        run=lambda cmd, timeout=0: stopped.append(cmd) or (0, ""),
    )
    assert res["timed_out"] is True and res["exit_code"] == -signal.SIGTERM and res["output"] == "partial\n"
    assert stopped == [["systemctl", "stop", f"kiboto-script-{saved['id']}"]]

    # If systemd-run still hangs after systemctl stop, proc.kill() is called
    killed_proc = None

    def wait_hangs_twice(proc, timeout):
        nonlocal killed_proc
        killed_proc = proc
        if timeout is not None:
            raise subprocess.TimeoutExpired("systemd-run", timeout)
        return -9

    res2 = us.run_in_door(
        saved["id"],
        popen=lambda cmd, **kw: _fake_proc(b"", wait_fn=wait_hangs_twice),
        run=lambda cmd, timeout=0: (0, ""),
    )
    assert (
        res2["timed_out"] is True and killed_proc is not None and killed_proc.killed is True and res2["exit_code"] == -9
    )

    # systemd EXIT_NAMESPACE (226) on a limited script becomes limit_failed=True and LIMIT_FAILED
    res3 = us.run_in_door(
        saved["id"],
        popen=lambda cmd, **kw: _fake_proc(b"namespace err\n", rc=usd.SYSTEMD_NAMESPACE_EXIT),
    )
    assert res3["limit_failed"] is True and res3["exit_code"] == us.LIMIT_FAILED

    # stop_in_door runs systemctl stop
    calls = []
    assert us.stop_in_door(saved["id"], run=lambda cmd, timeout=0: calls.append(cmd) or (0, "")) is True
    assert calls == [["systemctl", "stop", f"kiboto-script-{saved['id']}"]]


def test_web_process_uses_door_when_without_root(box, monkeypatch, caplog):
    monkeypatch.setattr(runtime, "without_root", lambda: True)
    monkeypatch.setattr(door, "available", lambda sock=None: True)
    monkeypatch.setattr(usd.shutil, "which", lambda name: "/usr/bin/systemd-run" if name == "systemd-run" else None)
    assert usd.use_door() is True
    assert us.limit_available(now=time.time() + 1000) is True

    saved = us.save({"name": "DoorJob", "body": "echo hi", "limit_folder": str(box.share)})

    door_calls = []
    started_ev = threading.Event()
    release_ev = threading.Event()

    def fake_call(op, **kw):
        door_calls.append((op, kw))
        if op == "scripts.run":
            started_ev.set()
            release_ev.wait(5)
            return {"exit_code": 0, "timed_out": False, "limit_failed": False, "output": "ran\n", "output_bytes": 4}
        if op == "scripts.stop":
            release_ev.set()
            return True
        raise AssertionError(op)

    monkeypatch.setattr(door, "call", fake_call)
    us.start(saved["id"], "by_hand", "ana")
    assert started_ev.wait(5)
    assert us.stop(saved["id"]) is True
    end = time.time() + 5
    while saved["id"] in us.running() and time.time() < end:
        time.sleep(0.02)
    run = us.last_run(saved["id"])
    assert run is not None and run["stopped"] is True and run["ok"] is False and run["exit_code"] == -signal.SIGTERM
    assert [op for op, _ in door_calls] == ["scripts.run", "scripts.stop"]

    # Door error on run is recorded cleanly
    monkeypatch.setattr(door, "call", lambda op, **kw: (_ for _ in ()).throw(door.DoorError("door down", "runtime")))
    us.start(saved["id"], "by_hand", "ana")
    end = time.time() + 5
    while saved["id"] in us.running() and time.time() < end:
        time.sleep(0.02)
    err_run = us.last_run(saved["id"])
    assert err_run is not None and err_run["ok"] is False and "door down" in err_run["output"]

    # Non-dict door reply is also handled cleanly
    monkeypatch.setattr(door, "call", lambda op, **kw: "unexpected")
    us.start(saved["id"], "by_hand", "ana")
    end = time.time() + 5
    while saved["id"] in us.running() and time.time() < end:
        time.sleep(0.02)
    bad_run = us.last_run(saved["id"])
    assert bad_run is not None and bad_run["ok"] is False and "no script result" in bad_run["output"]

    # DoorRun.stop logs warning when door fails instead of crashing
    monkeypatch.setattr(door, "call", lambda op, **kw: (_ for _ in ()).throw(OSError("gone")))
    usd.DoorRun(saved["id"]).stop()
    assert "could not be stopped via the door" in caplog.text


def test_host_door_registers_script_operations(monkeypatch):
    assert host_door.OPERATIONS["scripts.run"].args == {"script_id": (str,)}
    assert host_door.OPERATIONS["scripts.stop"].args == {"script_id": (str,)}
    assert door.LONG["scripts.run"] >= us.MAX_TIMEOUT_MIN * 60
    monkeypatch.setattr(us, "run_in_door", lambda sid: {"exit_code": 0, "id": sid})
    monkeypatch.setattr(us, "stop_in_door", lambda sid: sid == "abc123")
    assert host_door.OPERATIONS["scripts.run"].run(script_id="abc123") == {"exit_code": 0, "id": "abc123"}
    assert host_door.OPERATIONS["scripts.stop"].run(script_id="abc123") is True
