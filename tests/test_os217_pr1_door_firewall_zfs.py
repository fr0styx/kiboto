"""Unit tests for PR 1: host_door fan/concurrency/validation hardening, docker_proxy SO_PEERCRED
and bind umask, firewall IPv6 mesh VPN home-only isolation, encrypted ZFS rename, and net cleanup."""

from __future__ import annotations

import asyncio
import json
import os
import pwd
import socket
import sqlite3
import stat
import struct
import subprocess
import threading
import types
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend import config, door
from backend import docker_proxy as dp
from backend.hardware import fan_board, fans
from backend.hardware.net import managed
from backend.hardware.pal import pool_encryption
from backend.hardware.pal.base import StoragePool
from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter
from backend.services import firewall, host_door


@pytest.fixture
def door_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    log = tmp_path / "door-audit.log"
    monkeypatch.setattr(host_door, "AUDIT", str(log))
    return log


# ---------------------------------------------------------------------------
# 1. host_door root-side fan safety
# ---------------------------------------------------------------------------


def test_fan_file_generic_board_refuses_unmapped_and_allows_mapped_and_handback(
    tmp_path: Path, door_audit: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hw_dir = tmp_path / "class" / "hwmon" / "hwmon2"
    hw_dir.mkdir(parents=True)
    (hw_dir / "name").write_text("nct6775\n", encoding="utf-8")

    monkeypatch.setattr(config, "HOST_SYS", str(tmp_path))
    monkeypatch.setattr(fan_board, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(fan_board, "FAN_STATE_FILE", str(tmp_path / "fan_settings.json"))
    monkeypatch.setattr(fans, "is_zettlab_appliance", lambda: False)
    written: list[tuple[str, int]] = []
    monkeypatch.setattr(fans, "_write_sysfs", lambda p, v: written.append((p, v)) or True)

    def send(name: str, val: int) -> dict[str, Any]:
        return host_door.handle({"op": "fans.sysfs", "args": {"path": str(hw_dir / name), "value": val}}, 0)

    # Generic board with control off: every channel refused
    assert send("pwm1", 100)["ok"] is False
    assert send("pwm2", 100)["ok"] is False
    assert send("pwm2_enable", 1)["ok"] is False
    assert send("pwm3_enable", 2)["ok"] is False
    assert written == []

    # Enable generic board control for pwm2 only
    fan_board.save(True, {"pwm2": "drives", "pwm3": "board"})
    assert send("pwm2", 120)["ok"] is True
    assert send("pwm2_enable", 1)["ok"] is True
    assert send("pwm1", 120)["ok"] is False
    assert send("pwm3", 120)["ok"] is False
    assert send("pwm3_enable", 1)["ok"] is False

    # Even if web-writable fan_settings maps pwm3 to "drives", pwm3 floor & enable >= 1 stay unconditional
    fan_board.save(True, {"pwm2": "drives", "pwm3": "drives"})
    assert send("pwm3", 0)["ok"] is False
    assert send("pwm3", config.FAN_MIN_PWM - 1)["ok"] is False
    assert send("pwm3_enable", 0)["ok"] is False
    assert send("pwm3", config.FAN_MIN_PWM)["ok"] is True

    # Auto-mode BIOS hand-back (enable=5): exact saved enable allowed; mismatched enable or speed refused
    fan_board.save(True, {"pwm2": "drives"})
    (hw_dir / "pwm2_enable").write_text("5\n", encoding="utf-8")
    (hw_dir / "pwm2").write_text("110\n", encoding="utf-8")
    fan_board.remember(str(hw_dir), "pwm2")
    fan_board.save(False, {"pwm2": "drives"})
    assert send("pwm2_enable", 5)["ok"] is True
    assert send("pwm2_enable", 1)["ok"] is False
    assert send("pwm2_enable", 2)["ok"] is False
    assert send("pwm2", 110)["ok"] is False

    # Fixed-speed BIOS hand-back (enable=1, pwm=80): both exact pwm and enable=1 allowed; wrong speed refused
    (hw_dir / "pwm1_enable").write_text("1\n", encoding="utf-8")
    (hw_dir / "pwm1").write_text("80\n", encoding="utf-8")
    fan_board.remember(str(hw_dir), "pwm1")
    assert send("pwm1", 80)["ok"] is True
    assert send("pwm1_enable", 1)["ok"] is True
    assert send("pwm1", 40)["ok"] is False
    assert send("pwm1_enable", 2)["ok"] is False

    # Spoofed fan_modes.json entry for pwm3 with pwm=0 must still never bypass pwm3 floor
    (hw_dir / "pwm3_enable").write_text("1\n", encoding="utf-8")
    (hw_dir / "pwm3").write_text("0\n", encoding="utf-8")
    fan_board.remember(str(hw_dir), "pwm3")
    assert send("pwm3", 0)["ok"] is False

    # Corrupt non-dict modes file fails closed
    Path(fan_board.modes_file()).write_text("[]", encoding="utf-8")
    assert send("pwm2_enable", 5)["ok"] is False


def test_fan_file_known_board_enforces_pwm3_floor_and_allows_cpu_control(
    tmp_path: Path, door_audit: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config, "HOST_SYS", str(tmp_path))
    monkeypatch.setattr(fans, "known_board", lambda _hw: True)
    written: list[tuple[str, int]] = []
    monkeypatch.setattr(fans, "_write_sysfs", lambda p, v: written.append((p, v)) or True)

    def send(name: str, val: int) -> dict[str, Any]:
        path = str(tmp_path / "class" / "hwmon" / "hwmon1" / name)
        return host_door.handle({"op": "fans.sysfs", "args": {"path": path, "value": val}}, 0)

    # Disk fans allowed (including 0 RPM standby)
    assert send("pwm1", 0)["ok"] is True
    assert send("pwm2", 120)["ok"] is True
    # CPU fan firmware auto restoration (pwm3_enable=2), manual opt-in (pwm3_enable=1), and safe PWM allowed
    assert send("pwm3_enable", 2)["ok"] is True
    assert send("pwm3_enable", 1)["ok"] is True
    assert send("pwm3", config.FAN_MIN_PWM)["ok"] is True
    assert send("pwm3", 120)["ok"] is True
    # CPU fan disable (pwm3_enable=0) and sub-floor / zero PWM refused
    assert send("pwm3_enable", 0)["ok"] is False
    assert send("pwm3", 0)["ok"] is False
    assert send("pwm3", config.FAN_MIN_PWM - 1)["ok"] is False
    assert len(written) == 6


def test_fan_register_enforces_channel3_inviolability(door_audit: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, int]] = []

    class _FakeMmio:
        def write_pwm(self, ch: int, val: int) -> bool:
            calls.append((ch, val))
            return True

    monkeypatch.setattr(fans, "get_mmio_fan_controller", lambda: _FakeMmio())

    def send(ch: int, val: int) -> dict[str, Any]:
        return host_door.handle({"op": "fans.ec_pwm", "args": {"channel": ch, "pwm_val": val}}, 0)

    # Channel 1 & 2 allow 0 (standby) and active speeds
    assert send(1, 0)["ok"] is True
    assert send(2, 120)["ok"] is True
    # Channel 3 allows 0 (EC firmware auto) and >= FAN_MIN_PWM
    assert send(3, 0)["ok"] is True
    assert send(3, config.FAN_MIN_PWM)["ok"] is True
    assert send(3, 140)["ok"] is True
    # Channel 3 refuses stall zone 1..FAN_MIN_PWM-1
    r1 = send(3, 1)
    assert r1["ok"] is False and "CPU fan" in r1["error"]
    r2 = send(3, config.FAN_MIN_PWM - 1)
    assert r2["ok"] is False
    # Invalid bounds refused
    assert send(0, 100)["ok"] is False
    assert send(4, 100)["ok"] is False
    assert send(1, -1)["ok"] is False
    assert send(1, 256)["ok"] is False
    assert calls == [(1, 0), (2, 120), (3, 0), (3, config.FAN_MIN_PWM), (3, 140)]


# ---------------------------------------------------------------------------
# 2. host_door concurrency, exception handling, and recursive _checked()
# ---------------------------------------------------------------------------


def test_audit_rotation_thread_safe_under_concurrency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log = tmp_path / "door-audit.log"
    monkeypatch.setattr(host_door, "AUDIT", str(log))
    monkeypatch.setattr(host_door, "AUDIT_MAX_BYTES", 200)
    errors: list[BaseException] = []
    barrier = threading.Barrier(16)

    def worker(idx: int) -> None:
        try:
            barrier.wait()
            for n in range(10):
                host_door._audit(idx, f"op.{idx}.{n}", "done", "ok")
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert errors == []
    assert log.exists()
    # Every line across active and rotated logs must be valid JSON
    total_lines = 0
    for name in ("door-audit.log", "door-audit.log.1", "door-audit.log.2"):
        p = tmp_path / name
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                assert "op" in row and row["outcome"] == "done"
                total_lines += 1
    assert total_lines > 0


def test_handle_catches_subprocess_sqlite_and_unexpected_errors(
    door_audit: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    op_name = "test.pr1_boom"

    def _run_with(exc: BaseException) -> dict[str, Any]:
        op = host_door.Operation(lambda: (_ for _ in ()).throw(exc), {}, at_once=1)
        monkeypatch.setitem(host_door.OPERATIONS, op_name, op)
        reply = host_door.handle({"op": op_name, "args": {}}, 0)
        # Gate must be released after every failure
        assert op.gate is not None and op.gate.acquire(blocking=False) is True
        op.gate.release()
        return reply

    r_sub = _run_with(subprocess.CalledProcessError(2, ["zfs", "list"]))
    assert r_sub["ok"] is False and r_sub["kind"] == "runtime"

    r_to = _run_with(subprocess.TimeoutExpired(["zfs", "list"], 5))
    assert r_to["ok"] is False and r_to["kind"] == "runtime"

    r_sql = _run_with(sqlite3.OperationalError("database is locked"))
    assert r_sql["ok"] is False and r_sql["kind"] == "runtime" and "database is locked" in r_sql["error"]

    r_unexp = _run_with(ZeroDivisionError("secret internal detail"))
    assert r_unexp == {"ok": False, "error": "internal door error", "kind": "runtime", "text": None}

    rows = [json.loads(ln) for ln in door_audit.read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["outcome"] == "failed" and rows[-1]["why"] == "ZeroDivisionError"


def test_serve_one_returns_json_on_unexpected_exception(door_audit: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    op = host_door.Operation(lambda: 1 / 0, {})
    monkeypatch.setitem(host_door.OPERATIONS, "test.pr1_div0", op)
    monkeypatch.setattr(host_door, "peer_uid", lambda _c: 0)

    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        t = threading.Thread(target=host_door._serve_one, args=(a, {0}))
        t.start()
        b.sendall(b'{"op": "test.pr1_div0", "args": {}}\n')
        raw = b.recv(4096)
        t.join(timeout=5)
    finally:
        b.close()

    reply = json.loads(raw.decode("utf-8"))
    assert reply == {"ok": False, "error": "internal door error", "kind": "runtime", "text": None}


def test_checked_validates_nested_lists_and_maps_and_allows_tier_batch() -> None:
    # Valid nested structures pass, including a 3,000-item tier.move batch
    host_door._checked({"op": "firewall.apply", "args": {"st": {"enabled": True, "outside": {"web": True}}}})
    host_door._checked({"op": "host.set_ntp_servers", "args": {"servers": ["0.pool.ntp.org", "1.pool.ntp.org"]}})
    host_door._checked(
        {
            "op": "tier.move",
            "args": {
                "fast": "/mnt/fast",
                "slow": "/mnt/slow",
                "keep_free": 10,
                "files": [f"f{i}" for i in range(3000)],
            },
        }
    )

    # Null byte inside list element
    with pytest.raises(ValueError, match="null byte"):
        host_door._checked({"op": "host.set_ntp_servers", "args": {"servers": ["ok", "bad\x00host"]}})

    # Null byte inside nested dict value
    with pytest.raises(ValueError, match="null byte"):
        host_door._checked({"op": "firewall.apply", "args": {"st": {"a": {"b": ["x\x00y"]}}}})

    # Null byte or non-string dict key
    with pytest.raises(ValueError, match="invalid key"):
        host_door._checked({"op": "firewall.apply", "args": {"st": {"bad\x00key": 1}}})
    with pytest.raises(ValueError, match="invalid key"):
        host_door._checked({"op": "firewall.apply", "args": {"st": {1: "v"}}})

    # Excessive nesting (> MAX_NESTING_DEPTH)
    deep: Any = "leaf"
    for _ in range(host_door.MAX_NESTING_DEPTH + 2):
        deep = [deep]
    with pytest.raises(ValueError, match="nested too deeply"):
        host_door._checked({"op": "host.set_ntp_servers", "args": {"servers": deep}})

    # Oversized list and dict (> MAX_COLLECTION_ITEMS = 4096)
    with pytest.raises(ValueError, match="too many items"):
        host_door._checked(
            {"op": "host.set_ntp_servers", "args": {"servers": ["x"] * (host_door.MAX_COLLECTION_ITEMS + 1)}}
        )
    with pytest.raises(ValueError, match="too many items"):
        host_door._checked(
            {
                "op": "firewall.apply",
                "args": {"st": {str(i): i for i in range(host_door.MAX_COLLECTION_ITEMS + 1)}},
            }
        )


# ---------------------------------------------------------------------------
# 3. docker_proxy & host_door SO_PEERCRED, socket bind umask, parent dir, pre-bind
# ---------------------------------------------------------------------------


def test_host_door_listen_protects_parent_dir_and_restores_umask(tmp_path: Path) -> None:
    run_dir = tmp_path / "door-run"
    sock_path = run_dir / "door.sock"
    before = os.umask(0o022)
    os.umask(before)
    srv = host_door.listen(str(sock_path))
    try:
        after = os.umask(0o022)
        os.umask(after)
        assert after == before
        assert stat.S_IMODE(os.lstat(run_dir).st_mode) == 0o750
        assert stat.S_IMODE(os.lstat(sock_path).st_mode) == 0o660
    finally:
        srv.close()

    # Shared /tmp, sticky directories, and symlinks must never have their permissions modified
    tmp_mode_before = stat.S_IMODE(os.lstat("/tmp").st_mode)
    host_door._ensure_socket_dir("/tmp")
    host_door._ensure_socket_dir("")
    assert stat.S_IMODE(os.lstat("/tmp").st_mode) == tmp_mode_before

    sticky = tmp_path / "sticky"
    sticky.mkdir()
    os.chmod(sticky, 0o1755)
    host_door._ensure_socket_dir(str(sticky))
    dp._ensure_socket_dir(str(sticky))
    assert stat.S_IMODE(os.lstat(sticky).st_mode) == 0o1755

    target = tmp_path / "target-dir"
    target.mkdir()
    os.chmod(target, 0o755)
    link_dir = tmp_path / "link-dir"
    link_dir.symlink_to(target)
    host_door._ensure_socket_dir(str(link_dir))
    dp._ensure_socket_dir(str(link_dir))
    assert stat.S_IMODE(os.lstat(target).st_mode) == 0o755


def test_host_door_main_prebinds_socket_before_spawning_threads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    sock_path = tmp_path / "prebind-run" / "door.sock"

    class _FakeSocket:
        def __enter__(self) -> _FakeSocket:
            return self

        def __exit__(self, *_a: Any) -> None:
            return None

    fake_sock = _FakeSocket()

    def _fake_listen(path: str = str(sock_path)) -> Any:
        events.append("listen")
        return fake_sock

    def _fake_serve(path: str = str(sock_path), rounds: int | None = None, *, server: Any = None) -> None:
        events.append("serve")
        assert server is fake_sock

    class _FakeThread:
        def __init__(self, target: Any, name: str, daemon: bool = True) -> None:
            self.name = name

        def start(self) -> None:
            events.append(f"thread:{self.name}")

    from backend.services import web_user

    monkeypatch.delenv(door.IN_DOOR, raising=False)
    monkeypatch.setattr(web_user, "ensure_ptrace_scope", lambda **_kw: True)
    monkeypatch.setattr(web_user, "ensure_elevation_marker", lambda: False)
    for fn in (
        "data_files_to_web_user",
        "roots_own_at_start",
        "_admin_verifiers_at_start",
        "_places_at_start",
        "_worm_at_start",
        "settle_at_start",
        "watch_move_at_start",
        "reset_at_start",
        "samba_private_at_start",
        "samba_logs_at_start",
        "people_accounts_at_start",
    ):
        monkeypatch.setattr(host_door, fn, lambda: None)
    monkeypatch.setattr(host_door, "listen", _fake_listen)
    monkeypatch.setattr(host_door, "serve", _fake_serve)
    monkeypatch.setattr(host_door, "_REAL_SERVE", _fake_serve)
    monkeypatch.setattr(host_door.threading, "Thread", _FakeThread)

    assert host_door.main() == 0
    assert events[0] == "listen"
    assert events[-1] == "serve"
    assert any(e.startswith("thread:") for e in events[1:-1])


def test_peer_uid_unpacks_unsigned_high_uids(monkeypatch: pytest.MonkeyPatch) -> None:
    high_uid = 0x80000001  # > 2^31 - 1: negative if unpacked as signed 'i'
    packed = struct.pack("iII", 4242, high_uid, 100)

    class _FakeSock:
        def getsockopt(self, _lvl: int, _opt: int, size: int) -> bytes:
            assert size == struct.calcsize("iII")
            return packed

    monkeypatch.setattr(socket, "SO_PEERCRED", getattr(socket, "SO_PEERCRED", 17), raising=False)
    assert host_door.peer_uid(_FakeSock()) == high_uid  # type: ignore[arg-type]
    assert dp.peer_uid(_FakeSock()) == high_uid  # type: ignore[arg-type]


def test_docker_proxy_allowed_uids_and_peer_uid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pwd, "getpwnam", lambda _name: types.SimpleNamespace(pw_uid=987))
    uids = dp.allowed_uids()
    assert 0 in uids and os.geteuid() in uids and 987 in uids

    def _missing(_name: str) -> Any:
        raise KeyError("kiboto")

    monkeypatch.setattr(pwd, "getpwnam", _missing)
    uids2 = dp.allowed_uids()
    assert 0 in uids2 and os.geteuid() in uids2 and 987 not in uids2

    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        assert dp.peer_uid(a) == os.geteuid()
    finally:
        a.close()
        b.close()

    monkeypatch.delattr(socket, "SO_PEERCRED", raising=False)
    a2, b2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        assert dp.peer_uid(a2) is None
    finally:
        a2.close()
        b2.close()


def test_docker_proxy_serve_enforces_peercred_parent_dir_and_umask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    up = str(tmp_path / "up.sock")
    dp_dir = tmp_path / "dp-run"
    listen_sock = str(dp_dir / "proxy.sock")
    upstream_hits: list[bytes] = []

    dp._ensure_socket_dir("")
    dp._ensure_socket_dir("/tmp")

    async def fake_upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        data = await reader.readuntil(b"\r\n\r\n")
        upstream_hits.append(data)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n[]")
        await writer.drain()
        writer.close()

    async def scenario() -> tuple[int, int, int, str, int]:
        before_umask = os.umask(0o022)
        os.umask(before_umask)
        upstream = await asyncio.start_unix_server(fake_upstream, path=up)
        proxy = await dp.serve(listen_sock, up)
        try:
            after_umask = os.umask(0o022)
            os.umask(after_umask)
            assert after_umask == before_umask
            dir_mode = stat.S_IMODE(os.lstat(dp_dir).st_mode)
            mode = stat.S_IMODE(os.lstat(listen_sock).st_mode)

            # 1. Allowed peer (current euid) succeeds
            async with httpx.AsyncClient(
                transport=httpx.AsyncHTTPTransport(uds=listen_sock), base_url="http://docker"
            ) as client:
                ok_resp = await client.get("/containers/json")

            # 2. Unauthorized peer UID refused with 403 and never reaches upstream
            monkeypatch.setattr(dp, "allowed_uids", lambda: {0})
            monkeypatch.setattr(dp, "peer_uid", lambda _s: 65534)
            async with httpx.AsyncClient(
                transport=httpx.AsyncHTTPTransport(uds=listen_sock), base_url="http://docker"
            ) as client:
                bad_resp = await client.get("/containers/json")

            return dir_mode, mode, ok_resp.status_code, bad_resp.text, bad_resp.status_code
        finally:
            proxy.close()
            upstream.close()

    dir_mode, mode, ok_code, bad_body, bad_code = asyncio.run(scenario())
    assert dir_mode == 0o750
    assert mode == 0o660
    assert ok_code == 200
    assert bad_code == 403 and "peer uid not allowed" in bad_body
    assert len(upstream_hits) == 1


# ---------------------------------------------------------------------------
# 4. Firewall IPv6 mesh VPN home-only isolation
# ---------------------------------------------------------------------------


def test_firewall_home_only_blocks_mesh_ipv4_and_ipv6_in_forward_and_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    apps_file = tmp_path / "firewall_apps_home.json"
    apps_file.write_text(json.dumps({"ports": [5432, 8096]}), encoding="utf-8")
    monkeypatch.setattr(firewall, "APPS_HOME_FILE", str(apps_file))
    monkeypatch.setattr(firewall, "home", lambda _onlink, _st: (firewall.LAN4, firewall.LAN6))

    rules = firewall.ruleset({"enabled": True, "outside": {}}, onlink=())

    # Forward chain drops DNATed mesh traffic for BOTH IPv4 and IPv6 (no `ip saddr` filter)
    expected_fwd = (
        '    ct status dnat iifname { "tailscale*", "wt*" } meta l4proto { tcp, udp } '
        "ct original proto-dst { 5432, 8096 } drop  # apps set to home only"
    )
    assert expected_fwd in rules
    assert rules.index(expected_fwd) < rules.index(
        f'    ct status dnat iifname {{ "tailscale*", "wt*" }} ip saddr {firewall.MESH_V4} accept'
    )
    assert rules.index(expected_fwd) < rules.index("ct status dnat ip6 saddr !=")

    # Input chain also blocks mesh peers (IPv4 & IPv6 docker-proxy on [::]) BEFORE ip6 saddr v6 accept
    expected_in = (
        '    iifname { "tailscale*", "wt*" } meta l4proto { tcp, udp } '
        "th dport { 5432, 8096 } drop  # apps set to home only"
    )
    assert expected_in in rules
    assert rules.index(expected_in) < rules.index(
        f'    iifname {{ "tailscale*", "wt*" }} ip saddr {firewall.MESH_V4} accept  # mesh VPN peers'
    )
    assert rules.index(expected_in) < rules.index("ip6 saddr { fc00::/7, fe80::/10 } accept  # the home network")

    # When outside.apps is True, home-only rules are omitted
    open_rules = firewall.ruleset({"enabled": True, "outside": {"apps": True}}, onlink=())
    assert "# apps set to home only" not in open_rules

    # When no home-only ports exist, helper returns []
    apps_file.write_text(json.dumps({"ports": []}), encoding="utf-8")
    assert firewall._home_only_input() == []
    assert firewall._home_only_rule() == []


# ---------------------------------------------------------------------------
# 5. Encrypted ZFS pool rename auto-unlock / locked metadata / move_key resilience
# ---------------------------------------------------------------------------


def _zfs_adapter(tmp_path: Path, pool_name: str, runner: Any) -> GenericLinuxStorageAdapter:
    adapter = GenericLinuxStorageAdapter(pool_path=str(tmp_path))
    pool = StoragePool(
        id=pool_name,
        name=pool_name,
        pool_type="zfs_pool",
        fs_type="zfs",
        mountpoint=str(tmp_path / pool_name),
    )
    adapter.list_pools = lambda: [pool]  # type: ignore[method-assign]
    adapter._run_cmd = runner  # type: ignore[method-assign]
    return adapter


def test_rename_encrypted_zfs_pool_with_saved_key_auto_unlocks_and_mounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[list[str], str | None]] = []

    def runner(cmd: list[str], feed: str | None = None) -> tuple[int, str, str]:
        calls.append((cmd, feed))
        if cmd[:2] == ["zfs", "get"]:
            return (0, "aes-256-gcm\nunavailable", "")
        if cmd[:2] == ["zfs", "list"]:
            return (0, "newvault\tno\ton\nnewvault/media\tno\ton\n", "")
        return (0, "", "")

    adapter = _zfs_adapter(tmp_path, "oldvault", runner)
    moved: list[tuple[str, str]] = []
    monkeypatch.setattr(pool_encryption, "move_key", lambda old, new: moved.append((old, new)) or True)
    monkeypatch.setattr(pool_encryption, "has_saved_key", lambda name: name == "newvault")
    monkeypatch.setattr(pool_encryption, "unseal_key", lambda name, do=None: "AAAA-BBBB-CCCC-DDDD-EEEE-FFFF")
    monkeypatch.setattr(pool_encryption, "_box_after_unlock", lambda *a, **kw: True)

    res = adapter._rename_pool_here("oldvault", "newvault")
    assert moved == [("oldvault", "newvault")]
    assert res["status"] == "renamed"
    assert res["encrypted"] is True
    assert res["locked"] is False
    assert res["auto_unlocked"] is True
    assert any(c[:2] == ["zfs", "load-key"] and f == "AAAA-BBBB-CCCC-DDDD-EEEE-FFFF\n" for c, f in calls)
    assert any(c == ["zfs", "mount", "-o", "nosuid,nodev", "newvault"] for c, _ in calls)
    assert any(c == ["zfs", "mount", "-o", "nosuid,nodev", "newvault/media"] for c, _ in calls)


def test_rename_encrypted_zfs_pool_without_saved_key_reports_locked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def runner(cmd: list[str], feed: str | None = None) -> tuple[int, str, str]:
        if cmd[:2] == ["zfs", "get"]:
            return (0, "aes-256-gcm\nunavailable", "")
        return (0, "", "")

    adapter = _zfs_adapter(tmp_path, "oldvault", runner)
    monkeypatch.setattr(pool_encryption, "move_key", lambda _old, _new: False)
    monkeypatch.setattr(pool_encryption, "has_saved_key", lambda _name: False)

    res = adapter._rename_pool_here("oldvault", "newvault")
    assert res["status"] == "renamed"
    assert res["encrypted"] is True
    assert res["locked"] is True
    assert res["auto_unlocked"] is False
    assert "locked" in res["message"].lower()


def test_rename_encrypted_zfs_pool_move_key_failure_does_not_abort_and_marks_locked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def runner(cmd: list[str], feed: str | None = None) -> tuple[int, str, str]:
        if cmd[:2] == ["zfs", "get"]:
            return (0, "aes-256-gcm\nunavailable", "")
        return (0, "", "")

    adapter = _zfs_adapter(tmp_path, "oldvault", runner)

    def _move_fail(_old: str, _new: str) -> bool:
        raise RuntimeError("TPM PCR7 unseal failed")

    monkeypatch.setattr(pool_encryption, "move_key", _move_fail)
    monkeypatch.setattr(pool_encryption, "has_saved_key", lambda _name: False)

    res = adapter._rename_pool_here("oldvault", "newvault")
    assert res["status"] == "renamed"
    assert "TPM PCR7 unseal failed" in res["key_move_error"]
    assert res["encrypted"] is True
    assert res["locked"] is True


def test_rename_pool_passes_resolved_old_and_new_names_to_worm_locks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.hardware.pal import generic_linux

    adapter = GenericLinuxStorageAdapter(pool_path=str(tmp_path))
    seen: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        adapter,
        "_rename_pool_here",
        lambda pool_id, new_name: {
            "status": "renamed",
            "old_name": "resolved_old",
            "new_name": "resolved_new",
            "mountpoint": str(tmp_path / "resolved_new"),
        },
    )
    monkeypatch.setattr(door, "inside", lambda: False)
    monkeypatch.setattr(
        generic_linux.worm_locks,
        "web_rename_pool",
        lambda old_n, new_n, folder: seen.append((old_n, new_n, folder)),
    )

    res = adapter.rename_pool("alias_id", "  resolved_new  ")
    assert res["status"] == "renamed"
    assert seen == [("resolved_old", "resolved_new", str(tmp_path / "resolved_new"))]


def test_rename_encrypted_zfs_pool_auto_unlock_failure_sets_locked_and_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def runner(cmd: list[str], feed: str | None = None) -> tuple[int, str, str]:
        if cmd[:2] == ["zfs", "get"]:
            return (0, "aes-256-gcm\nunavailable", "")
        return (0, "", "")

    adapter = _zfs_adapter(tmp_path, "oldvault", runner)
    monkeypatch.setattr(pool_encryption, "move_key", lambda _old, _new: True)
    monkeypatch.setattr(pool_encryption, "has_saved_key", lambda _name: True)

    def _boom(*_a: Any, **_kw: Any) -> dict[str, Any]:
        raise pool_encryption.KeyRefused("stored key refused")

    monkeypatch.setattr(pool_encryption, "unlock_pool_here", _boom)

    res = adapter._rename_pool_here("oldvault", "newvault")
    assert res["encrypted"] is True
    assert res["locked"] is True
    assert res["auto_unlocked"] is False
    assert "stored key refused" in res["unlock_error"]


def test_rename_encrypted_zfs_pool_already_unlocked_or_status_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Already available -> locked=False without unlocking
    def runner_avail(cmd: list[str], feed: str | None = None) -> tuple[int, str, str]:
        if cmd[:2] == ["zfs", "get"]:
            return (0, "aes-256-gcm\navailable", "")
        return (0, "", "")

    adapter = _zfs_adapter(tmp_path, "oldvault", runner_avail)
    monkeypatch.setattr(pool_encryption, "move_key", lambda _old, _new: False)
    res = adapter._rename_pool_here("oldvault", "newvault")
    assert res["encrypted"] is True and res["locked"] is False

    # zfs get fails -> rename still succeeds without crashing
    def runner_err(cmd: list[str], feed: str | None = None) -> tuple[int, str, str]:
        if cmd[:2] == ["zfs", "get"]:
            return (1, "", "dataset not found")
        return (0, "", "")

    adapter2 = _zfs_adapter(tmp_path, "oldvault2", runner_err)
    res2 = adapter2._rename_pool_here("oldvault2", "newvault2")
    assert res2["status"] == "renamed" and "locked" not in res2


# ---------------------------------------------------------------------------
# 6. managed.py duplicate _IFACE cleanup
# ---------------------------------------------------------------------------


def test_managed_iface_regex_matches_valid_and_rejects_colon_or_invalid() -> None:
    assert managed._IFACE.fullmatch("eth0")
    assert managed._IFACE.fullmatch("enp3s0f0")
    assert managed._IFACE.fullmatch("bond0.10")
    assert managed._IFACE.fullmatch("eth0:1") is None
    assert managed._IFACE.fullmatch("") is None
    assert managed._IFACE.fullmatch("a" * 16) is None
