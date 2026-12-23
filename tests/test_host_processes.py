"""Unit tests for top CPU & memory process inspector (/proc)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_processes


def _make_proc(
    root: Path, pid: int, name: str, state: str, utime: int, stime: int, threads: int, rss_kb: int, cmd: str
) -> None:
    pdir = root / str(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    # 22 fields after (name): state + 10 fields + utime(11) + stime(12) + 4 fields + threads(17) + 3 fields + rss(21)
    rest = [state] + ["0"] * 10 + [str(utime), str(stime)] + ["0"] * 4 + [str(threads)] + ["0"] * 3 + ["10"]
    (pdir / "stat").write_text(f"{pid} ({name}) " + " ".join(rest) + "\n", encoding="utf-8")
    (pdir / "status").write_text(f"Name:\t{name}\nVmRSS:\t{rss_kb} kB\n", encoding="utf-8")
    (pdir / "cmdline").write_bytes(cmd.encode("utf-8"))


def test_collect_sorts_by_memory_and_cpu(tmp_path: Path):
    _make_proc(tmp_path, 101, "python3", "R", 500, 100, 4, 512000, "python3\x00-m\x00uvicorn")
    _make_proc(tmp_path, 202, "ffmpeg", "S", 8000, 2000, 8, 128000, "ffmpeg\x00-i\x00video.mp4")
    _make_proc(tmp_path, 303, "defunct", "Z", 0, 0, 1, 0, "")
    (tmp_path / "self").mkdir()

    by_mem = host_processes.collect(str(tmp_path), sort_by="memory", limit=10)
    assert by_mem["available"] is True
    assert by_mem["total_processes"] == 3
    assert by_mem["running_count"] == 1
    assert by_mem["zombie_count"] == 1
    assert by_mem["processes"][0]["pid"] == 101
    assert by_mem["processes"][0]["rss_bytes"] == 512000 * 1024
    assert by_mem["processes"][0]["command"] == "python3 -m uvicorn"

    by_cpu = host_processes.collect(str(tmp_path), sort_by="cpu", limit=10)
    assert by_cpu["processes"][0]["pid"] == 202
    assert by_cpu["processes"][0]["cpu_seconds"] > by_cpu["processes"][1]["cpu_seconds"]


def test_collect_handles_missing_root(tmp_path: Path):
    res = host_processes.collect(str(tmp_path / "missing"))
    assert res["available"] is False
    assert res["processes"] == []


def test_api_machine_processes_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_processes,
        "collect",
        lambda _root, sort_by, limit: {
            "available": True,
            "total_processes": 1,
            "running_count": 1,
            "zombie_count": 0,
            "sort_by": sort_by,
            "processes": [
                {
                    "pid": 1,
                    "name": "systemd",
                    "command": "/sbin/init",
                    "state": "sleeping",
                    "threads": 1,
                    "rss_bytes": 12_000_000,
                    "cpu_seconds": 14.5,
                }
            ],
        },
    )
    r = client.get("/api/system/machine/processes?sort_by=cpu&limit=20", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["sort_by"] == "cpu"
    assert body["processes"][0]["name"] == "systemd"


def test_parse_edge_cases(tmp_path: Path):
    assert host_processes._parse_stat_line("") is None
    assert host_processes._parse_stat_line("no-parens") is None
    assert host_processes._parse_stat_line("1 (x) S 0") is None
    bad_nums = "1 (x) " + " ".join(["S"] + ["0"] * 10 + ["bad", "0"] + ["0"] * 4 + ["1"] + ["0"] * 3 + ["1"])
    assert host_processes._parse_stat_line(bad_nums) is None
    assert host_processes._parse_vmrss_bytes("VmRSS: notanint kB") is None
    assert host_processes._parse_vmrss_bytes("Name: init") is None
    assert host_processes._clean_cmdline("\x00\x00", "fallback") == "fallback"
    assert host_processes._read_proc_file(str(tmp_path), "../../etc/passwd") == ""

    # Process without status file falls back to rss_pages
    pdir = tmp_path / "404"
    pdir.mkdir()
    rest = ["S"] + ["0"] * 10 + ["10", "5"] + ["0"] * 4 + ["1"] + ["0"] * 3 + ["100"]
    (pdir / "stat").write_text("404 (worker) " + " ".join(rest) + "\n", encoding="utf-8")
    res = host_processes.collect(str(tmp_path))
    assert res["processes"][0]["rss_bytes"] >= 100 * 512


def test_live_cpu_percent_delta_pruning_and_extras(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cid = "a1b2c3d4e5f6" + "0" * 52
    p1 = tmp_path / "1001"
    p1.mkdir()
    # rest: state(0), ppid(1), 9 zeros(2..10), utime(11), stime(12), 4 zeros(13..16), threads(17), 0(18), starttime(19), 0(20), rss(21)
    rest1 = ["R", "1"] + ["0"] * 9 + ["100", "20"] + ["0"] * 4 + ["2", "0", "5555", "0", "10"]
    (p1 / "stat").write_text("1001 (jellyfin) " + " ".join(rest1) + "\n", encoding="utf-8")
    (p1 / "status").write_text(
        "Name:\tjellyfin\nUid:\t1000 1000 1000 1000\nVmRSS:\t204800 kB\nVmSwap:\t4096 kB\n", encoding="utf-8"
    )
    (p1 / "cmdline").write_bytes(b"jellyfin\x00--datadir=/config")
    (p1 / "cgroup").write_text(f"0::/system.slice/docker-{cid}.scope\n", encoding="utf-8")

    p2 = tmp_path / "1002"
    p2.mkdir()
    rest2 = ["S", "1"] + ["0"] * 9 + ["9000", "0"] + ["0"] * 4 + ["1", "0", "6666", "0", "10"]
    (p2 / "stat").write_text("1002 (idle-old) " + " ".join(rest2) + "\n", encoding="utf-8")
    (p2 / "status").write_text("Name:\tidle-old\nUid:\t0\nVmRSS:\t10240 kB\nVmSwap:\t0 kB\n", encoding="utf-8")
    (p2 / "cmdline").write_bytes(b"idle-old")

    host_processes._PREV_TICKS.clear()
    clock = [100.0]
    monkeypatch.setattr(host_processes.time, "monotonic", lambda: clock[0])

    # Cold sample: cpu_percent is None, sorts by cumulative cpu_seconds
    cold = host_processes.collect(str(tmp_path), sort_by="cpu", limit=10)
    assert cold["processes"][0]["pid"] == 1002
    assert cold["processes"][0]["cpu_percent"] is None
    j_cold = next(p for p in cold["processes"] if p["pid"] == 1001)
    assert j_cold["ppid"] == 1
    assert j_cold["vm_swap_bytes"] == 4096 * 1024
    assert j_cold["uid"] == 1000
    assert j_cold["container_id"] == "a1b2c3d4e5f6"

    # Too soon (< 0.2s): cpu_percent stays None
    clock[0] = 100.1
    soon = host_processes.collect(str(tmp_path), sort_by="cpu", limit=10)
    assert all(p["cpu_percent"] is None for p in soon["processes"])

    # Warm sample (+1.0s): pid 1001 gained 50 ticks (~50% on 100Hz), pid 1002 gained 0
    rest1_warm = ["R", "1"] + ["0"] * 9 + ["150", "20"] + ["0"] * 4 + ["2", "0", "5555", "0", "10"]
    (p1 / "stat").write_text("1001 (jellyfin) " + " ".join(rest1_warm) + "\n", encoding="utf-8")
    clock[0] = 101.0
    warm = host_processes.collect(str(tmp_path), sort_by="cpu", limit=10)
    assert warm["processes"][0]["pid"] == 1001
    assert warm["processes"][0]["cpu_percent"] is not None
    assert warm["processes"][0]["cpu_percent"] > 0.0
    assert warm["processes"][1]["cpu_percent"] == 0.0

    # Exited pid 1002 gets pruned from _PREV_TICKS
    for f in p2.iterdir():
        f.unlink()
    p2.rmdir()
    clock[0] = 102.0
    host_processes.collect(str(tmp_path), sort_by="memory", limit=10)
    assert (1002, 6666) not in host_processes._PREV_TICKS
    assert (1001, 5555) in host_processes._PREV_TICKS
    assert host_processes._parse_container_id("0::/user.slice/user-1000.slice") is None


def test_live_cpu_percent_clamped_to_ncpus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    p = tmp_path / "2001"
    p.mkdir()
    rest1 = ["R", "1"] + ["0"] * 9 + ["100", "0"] + ["0"] * 4 + ["4", "0", "7777", "0", "10"]
    (p / "stat").write_text("2001 (burst) " + " ".join(rest1) + "\n", encoding="utf-8")
    (p / "status").write_text("Name:\tburst\nUid:\t0\nVmRSS:\t1024 kB\n", encoding="utf-8")

    host_processes._PREV_TICKS.clear()
    clock = [50.0]
    monkeypatch.setattr(host_processes.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(host_processes.os, "cpu_count", lambda: 2)

    host_processes.collect(str(tmp_path), sort_by="cpu", limit=10)
    # Huge tick jump (+10000 ticks over 1.0s => 10000% unclamped, must clamp to 2 * 100 = 200.0%)
    rest2 = ["R", "1"] + ["0"] * 9 + ["10100", "0"] + ["0"] * 4 + ["4", "0", "7777", "0", "10"]
    (p / "stat").write_text("2001 (burst) " + " ".join(rest2) + "\n", encoding="utf-8")
    clock[0] = 51.0
    warm = host_processes.collect(str(tmp_path), sort_by="cpu", limit=10)
    assert warm["processes"][0]["cpu_percent"] == 200.0


def test_collect_extracts_qemu_vm_name_and_api_uses_host_proc(
    tmp_path: Path, client, auth_headers, monkeypatch: pytest.MonkeyPatch
):
    import backend.config as cfg

    proc = tmp_path / "host_proc"
    pdir = proc / "4242"
    pdir.mkdir(parents=True)
    (pdir / "stat").write_text(
        "4242 (qemu-system-x86) S 1 1 1 0 -1 0 0 0 0 0 100 50 0 0 20 0 4 0 1000 10000 500 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0\n",
        encoding="utf-8",
    )
    (pdir / "status").write_text("Name:\tqemu-system-x86\nVmRSS:\t262144 kB\nUid:\t0\t0\t0\t0\n", encoding="utf-8")
    (pdir / "cmdline").write_bytes(
        b"/usr/bin/qemu-system-x86_64\x00-name\x00guest=deb-lab,debug-threads=on\x00-m\x004096\x00"
    )
    (pdir / "cgroup").write_text("0::/\n", encoding="utf-8")

    monkeypatch.setattr(cfg, "HOST_PROC", str(proc))
    r = client.get("/api/system/machine/processes?sort_by=memory&limit=10", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True
    assert body["processes"][0]["vm_name"] == "deb-lab"
