"""No real releases, firmware, VMs, guests, host devices or system services."""

import hashlib
import io
import json
import subprocess
import urllib.request
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from scripts import public_iso_check as iso
from scripts import signed_update_drill as drill
from scripts import signed_update_guest as guest

OLD, NEW = "v2.1.6", "v2.1.7"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(iso.os, "geteuid", lambda: 1000)
    verify = Mock()
    monkeypatch.setattr(iso.subprocess, "run", verify)
    monkeypatch.setattr(iso.subprocess, "Popen", Mock(side_effect=AssertionError("real VM")))
    (tmp_path / "lab.raw").write_bytes(b"base")
    for tag in (OLD, NEW):
        folder = tmp_path / tag
        folder.mkdir()
        sums = []
        for asset in ("install.iso", "native-amd64.tar.zst"):
            name = f"kiboto-{tag}-{asset}"
            (folder / name).write_bytes(name.encode())
            sums.append(f"{hashlib.sha256(name.encode()).hexdigest()}  {name}\n")
        (folder / "SHA256SUMS").write_text("".join(sums))
        (folder / "SHA256SUMS.sigstore.json").write_text("fixture")
    return verify


def test_local_public_iso_requires_verification_and_enrolled_firmware(tmp_path, monkeypatch, lab):
    start = MagicMock()
    monkeypatch.setattr(iso.subprocess, "Popen", start)
    wait = Mock()
    monkeypatch.setattr(iso, "wait_for_installer", wait)
    copy = iso.shutil.copyfile

    def firmware(src, dst):
        if src.name.endswith(".fd"):
            assert src.name == "OVMF_VARS_4M.ms.fd"
            dst.write_bytes(b"private vars")
        else:
            copy(src, dst)

    monkeypatch.setattr(iso.shutil, "copyfile", firmware)
    iso.check_secure(NEW, tmp_path / NEW, tmp_path / "result")
    verify = lab.call_args.args[0]
    assert "--offline" in verify and verify[verify.index("--certificate-identity") + 1].endswith(f"/tags/{NEW}")
    command = start.call_args.args[0]
    assert "tcg" in command and command[command.index("-nic") + 1] == "none"
    assert "q35,smm=on" in command and "driver=cfi.pflash01,property=secure,value=on" in command
    assert any("OVMF_CODE_4M.secboot.fd" in arg and "readonly=on" in arg for arg in command)
    assert any("media=cdrom" in arg and "readonly=on" in arg for arg in command)
    assert not {"-kernel", "-initrd", "-append"}.intersection(command)
    assert wait.call_args.kwargs["secure"]
    assert json.loads((tmp_path / "result/result.json").read_text())["passed"]


@pytest.mark.parametrize("state", ["enabled", "disabled", "missing"])
def test_installer_keyboard_alone_does_not_prove_secure_boot(tmp_path, monkeypatch, state):
    monitor = Mock()
    monitor.readline = io.BytesIO(b'{"QMP":{}}\n' + b'{"return":{}}\n' * 100).readline
    read = Mock(side_effect=["Configure the keyboard Keymap to use"] + [f"secureboot: Secure boot {state}"] * 15)
    monkeypatch.setattr(iso.subprocess, "check_output", read)
    monkeypatch.setattr(iso.time, "sleep", lambda _: None)
    if state == "enabled":
        iso.wait_for_installer(monitor, tmp_path, secure=True)
    else:
        with pytest.raises(RuntimeError if state == "disabled" else TimeoutError):
            iso.wait_for_installer(monitor, tmp_path, secure=True)
    assert read.call_count >= 2


def trial(folder, target=NEW, disposable=True):
    drill.drill(OLD, target, folder, folder / "lab.raw", folder / "result", disposable=disposable)


@pytest.mark.parametrize("problem", ["same", "older", "root", "no opt in", "symlink", "signature", "corrupt"])
def test_never_launch_invalid_drill(tmp_path, lab, monkeypatch, problem):
    if problem == "root":
        monkeypatch.setattr(iso.os, "geteuid", lambda: 0)
    if problem == "symlink":
        disk = tmp_path / "lab.raw"
        disk.unlink()
        disk.symlink_to(tmp_path / NEW / "SHA256SUMS")
    if problem == "signature":
        lab.side_effect = subprocess.CalledProcessError(1, "cosign")
    if problem == "corrupt":
        (tmp_path / NEW / f"kiboto-{NEW}-native-amd64.tar.zst").write_text("changed")
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        trial(tmp_path, {"same": OLD, "older": "v2.1.5"}.get(problem, NEW), problem != "no opt in")
    if problem in ("signature", "corrupt"):
        assert not json.loads((tmp_path / "result/result.json").read_text())["passed"]


@pytest.mark.parametrize("failure", [True, False])
def test_signed_cuts_require_each_checkpoint_and_reuse_only_the_copy(tmp_path, lab, monkeypatch, failure):
    boots = []

    def boot(work, request, expected):
        disk = work / "guest.raw"
        assert disk.read_bytes() == b"base" + b"x" * len(boots)
        disk.write_bytes(disk.read_bytes() + b"x")
        for role in ("source", "target"):
            asset = request[role]
            raw = (work / asset["name"]).read_bytes()
            assert len(raw) % 512 == 0 and hashlib.sha256(raw[: asset["size"]]).hexdigest() == asset["sha256"]
        boots.append((request["phase"], expected))
        if failure and request["phase"] == "back":
            raise TimeoutError

    monkeypatch.setattr(drill, "run_vm", boot)
    if failure:
        with pytest.raises(TimeoutError):
            trial(tmp_path)
    else:
        trial(tmp_path)
    assert boots == list(drill.STEPS[:2] if failure else drill.STEPS)
    assert (tmp_path / "lab.raw").read_bytes() == b"base"
    assert json.loads((tmp_path / "result/result.json").read_text())["passed"] is not failure
    for call, tag in zip(lab.call_args_list, (OLD, NEW), strict=True):
        assert "--offline" in call.args[0] and any(arg.endswith(f"/tags/{tag}") for arg in call.args[0])


def test_wrong_checkpoint_kills_only_the_spawned_vm(tmp_path, lab, monkeypatch):
    start = MagicMock()
    monkeypatch.setattr(drill.subprocess, "Popen", start)
    client = MagicMock()
    client.makefile.return_value = io.BytesIO(b"ready\nwrong phase\n")
    monkeypatch.setattr(drill.socket, "socketpair", lambda: (client, MagicMock()))
    with pytest.raises(RuntimeError, match="confirm"):
        trial(tmp_path)
    cmd = start.call_args.args[0]
    assert "tcg" in cmd and cmd[cmd.index("-nic") + 1] == "none"
    assert all("/dev/" not in arg and "unsafe" not in arg for arg in cmd)
    assert sum("readonly=on" in arg for arg in cmd) == 2
    start.return_value.__enter__.return_value.kill.assert_called_once()


def test_guest_refuses_to_run_without_its_private_channel(tmp_path, monkeypatch):
    monkeypatch.setattr(guest, "PORT", tmp_path / "missing")
    with pytest.raises(RuntimeError, match="guest service"):
        guest.main()


@pytest.mark.parametrize(
    "problem",
    ["", "sentinel", "release", "result", "service", "stale", "unreachable", "archive", "old_web", "no_version"],
)
def test_recovery_checks_the_release_and_its_data_together(tmp_path, monkeypatch, problem):
    for name, path in {
        "CURRENT": tmp_path / "current",
        "DATA": tmp_path,
        "SWITCH": tmp_path / "switching.json",
        "GUARD": tmp_path / "restoring.json",
        "PROBE": tmp_path / "probe",
    }.items():
        monkeypatch.setattr(guest, name, path)
    for name in ("backend/__init__.py", "backend/services/native_update.py", "backend/services/data_snapshot.py"):
        file = guest.CURRENT / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"release code")
    nu = Mock()
    nu._health_status.return_value = "ok"
    web = {"status": "ok"}
    if problem != "no_version":
        web["version"] = (OLD if problem == "old_web" else NEW)[1:]
    monkeypatch.setattr(urllib.request, "urlopen", Mock(return_value=io.BytesIO(json.dumps(web).encode())))
    from backend import door

    # door_runs reports success without a socket when the web-user setting is absent.
    nu.door_runs.return_value = (True, "")
    monkeypatch.setattr(door, "wait_open", Mock(return_value=problem != "service"))
    monkeypatch.setattr(door, "version", Mock(return_value="candidate:abc123"))
    reply = Mock(return_value="old:abc123" if problem == "stale" else "candidate:abc123")
    if problem == "unreachable":
        reply.side_effect = OSError("socket gone")
    monkeypatch.setattr(door, "call", reply)
    nu.version_of.return_value = (2, 1, 7) if problem != "release" else (2, 1, 6)
    result = "updated" if problem == "result" else "not_reverted"
    (tmp_path / "update_result.json").write_text(json.dumps({"result": result}))
    guest.PROBE.write_text(OLD if problem == "sentinel" else NEW)
    archive = tmp_path / "archive"
    archive.touch()
    monkeypatch.setattr(guest, "bundle", Mock(return_value=archive))
    monkeypatch.setattr(
        guest.subprocess, "check_output", Mock(return_value=b"bad" if problem == "archive" else b"release code")
    )
    if problem:
        with pytest.raises(RuntimeError):
            guest.settled(nu, {"tag": NEW}, "not_reverted", NEW)
    else:
        guest.settled(nu, {"tag": NEW}, "not_reverted", NEW)
        assert not archive.exists()
        reply.assert_called_once_with("door.version", timeout=5, sock=None)


@pytest.mark.parametrize("guard", ["blocked", "missing", "ignored", "running", "extra_trigger"])
def test_guest_acknowledges_the_revert_cut_only_while_startup_is_blocked(tmp_path, monkeypatch, guard):
    from backend import services

    nu = Mock()
    monkeypatch.setattr(services, "native_update", nu, raising=False)
    monkeypatch.setattr(guest, "PREFIX", tmp_path)
    monkeypatch.setattr(guest, "CURRENT", tmp_path / NEW)
    monkeypatch.setattr(guest, "SWITCH", tmp_path / "switching.json")
    monkeypatch.setattr(guest, "GUARD", tmp_path / "restoring.json")
    monkeypatch.setattr(guest, "PROBE", tmp_path / "probe")
    monkeypatch.setattr(guest, "settled", Mock())
    monkeypatch.setattr(guest, "mark", Mock())
    monkeypatch.setattr(guest.os, "sync", Mock())
    monkeypatch.setattr(guest.signal, "pause", Mock(side_effect=TimeoutError("paused")))
    monkeypatch.setattr(guest.os, "environ", {})
    (tmp_path / "previous").write_text(OLD)
    guest.SWITCH.write_text(
        json.dumps({"kind": "back", "to": OLD, "from": str(guest.CURRENT), "restore": "copy", "data_changed": True})
    )
    guest.PROBE.write_text(OLD)
    if guard != "missing":
        guest.GUARD.touch()
    conditions = [["ConditionPathExists", True, True, str(path), 0] for path in (guest.SWITCH, guest.GUARD)]
    if guard == "ignored":
        conditions.clear()
    if guard == "extra_trigger":
        conditions.append(["ConditionPathExists", True, False, "/", 1])

    def query(command, **kwargs):
        if command[0] == "busctl":
            return json.dumps({"type": "a(sbbsi)", "data": conditions})
        assert command[0] == "systemctl" and "show" in command
        return "active" if guard == "running" else "inactive"

    monkeypatch.setattr(guest.subprocess, "check_output", query)
    blocked = guard == "blocked"
    nu.CHECKED_RELEASE = "KIBOTO_BACK_TO"
    nu._newest_way_back.return_value = {"from_release": OLD, "path": "snapshot"}
    nu.back.side_effect = lambda *args: nu.point_at(OLD, str(tmp_path))
    port = io.BytesIO()
    with pytest.raises(TimeoutError if blocked else RuntimeError):
        guest.run(port, {"phase": "back", "source": {"tag": OLD}, "target": {"tag": NEW}})
    assert port.getvalue() == (b"cut during revert before switch\n" if blocked else b"")


@pytest.mark.parametrize("has_key_check", [False, True])
def test_upgrade_from_216_reaches_the_switch_with_the_source_api(tmp_path, monkeypatch, has_key_check):
    from backend import services
    from backend.services import native_bundle

    # The published 2.1.6 helper has a package check and a space check, but no data_key_first.
    api = [
        "_update_lock",
        "_run",
        "_one_at_a_time",
        "_room_for_an_update",
        "prepare",
        "_hand_over",
        "point_at",
        "apply",
    ]
    if has_key_check:
        api.append("data_key_first")
    nu = Mock(spec=api)
    monkeypatch.setattr(services, "native_update", nu, raising=False)
    monkeypatch.setattr(guest, "PREFIX", tmp_path)
    monkeypatch.setattr(guest, "CURRENT", tmp_path / "current")
    monkeypatch.setattr(guest, "SWITCH", tmp_path / "switching.json")
    monkeypatch.setattr(guest, "DATA", tmp_path / "data")
    monkeypatch.setattr(guest, "PROBE", tmp_path / "probe")
    monkeypatch.setattr(guest, "settled", Mock())
    monkeypatch.setattr(guest, "mark", Mock())
    monkeypatch.setattr(guest, "bundle", Mock(return_value=tmp_path / "signed.tar.zst"))
    monkeypatch.setattr(guest.os, "sync", Mock())
    monkeypatch.setattr(guest.signal, "pause", Mock(side_effect=TimeoutError("paused")))
    source = OLD if not has_key_check else NEW
    target = {"tag": "v2.1.8", "sha256": "a" * 64}
    previous, candidate = tmp_path / source, tmp_path / target["tag"]
    previous.mkdir()
    candidate.mkdir()
    guest.CURRENT.symlink_to(previous)
    nu._update_lock.return_value = nullcontext(17)
    nu.prepare.return_value = str(candidate)

    def point_at(rel, prefix):
        guest.CURRENT.unlink()
        guest.CURRENT.symlink_to(rel)

    def apply(rel, data, port):
        guest.SWITCH.write_text(json.dumps({"kind": "update", "to": rel, "from": str(previous), "restore": "copy"}))
        nu.point_at(rel, str(tmp_path))

    nu.point_at.side_effect = point_at
    nu.apply.side_effect = apply
    port = io.BytesIO()
    with pytest.raises(TimeoutError, match="paused"):
        guest.run(port, {"phase": "update", "source": {"tag": source}, "target": target})
    nu._one_at_a_time.assert_called_once_with(nu._run)
    if has_key_check:
        nu.data_key_first.assert_called_once_with(str(guest.DATA))
    nu._room_for_an_update.assert_called_once_with(str(tmp_path))
    asset = native_bundle.Fetched(str(tmp_path / "signed.tar.zst"), target["sha256"], target["tag"])
    nu.prepare.assert_called_once_with("", "2.1.8", bundle=asset, older_ok=False)
    nu._hand_over.assert_called_once_with(17)
    nu.apply.assert_called_once_with(str(candidate), str(guest.DATA), 8082)
    assert guest.CURRENT.resolve() == candidate
    assert port.getvalue() == b"cut after update switch\n"
