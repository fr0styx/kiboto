"""SSE live-stats delta encoder (v1 & v2), broadcaster routing, and streaming gzip."""

import asyncio
import copy
import json
import threading
import zlib

from backend.api import stats as stats_api
from backend.api import system as system_api
from backend.auth import AuthenticatedPrincipal
from backend.services import stats_collector as sc
from backend.services.broadcaster import StatsBroadcaster
from backend.services.stats_delta import KEYFRAME_SECS, NESTED_DIFF_KEYS, StatsDeltaEncoder


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _container(cid, **kw):
    c = {
        "id": cid,
        "name": f"app-{cid}",
        "state": "running",
        "image": "nginx:latest",
        "ports": [{"host": 8080, "container": 80}],
        "status": "Up 3 hours",
        "cpu_pct": 1.0,
        "mem_used": 100,
        "mem_limit": 1000,
        "mem_pct": 10.0,
        "net_rx": 5,
        "net_tx": 7,
    }
    c.update(kw)
    return c


def _disk(dev, **kw):
    d = {
        "name": dev,
        "dev": dev,
        "temp": 36,
        "role": "data",
        "health": "ok",
        "risk": "low",
        "risk_advice": "",
        "standby": False,
        "active": False,
        "is_nvme": dev.startswith("nvme"),
        "is_parity": False,
        "parity_label": "",
        "usb": False,
        "virtual": False,
    }
    d.update(kw)
    return d


def _tick(**over):
    data = {
        "cpu": {"util": 5, "temp": 40},
        "mem": {"pct": 30},
        "npu": {"present": False},
        "events": [{"ts": 1, "msg": "boot"}],
        "docker": [_container("a"), _container("b")],
    }
    data.update(over)
    return data


def _merge(state, msg, *, v2: bool = False):
    """Mirror of frontend state.setStats merge, used to prove round-trips."""
    msg = dict(msg)
    fresh = msg.pop("events_new", None)
    if fresh is not None:
        ids = {e["id"] for e in fresh}
        merged = fresh + [e for e in state.get("events", []) if e["id"] not in ids]
        merged.sort(key=lambda e: (e.get("last_ts") or e["ts"], e["id"]), reverse=True)
        msg["events"] = merged[:100]
    tel = msg.pop("docker_tel", None)
    if tel and isinstance(state.get("docker"), list):
        next_docker = []
        for c in state["docker"]:
            if c["id"] in tel:
                patch = tel[c["id"]]
                nc = {**c, **patch}
                if isinstance(c.get("cpu_history"), list) and isinstance(patch.get("cpu_pct"), (int, float)):
                    nc["cpu_history"] = [*c["cpu_history"], patch["cpu_pct"]][-30:]
                if isinstance(c.get("mem_history"), list) and isinstance(patch.get("mem_pct"), (int, float)):
                    nc["mem_history"] = [*c["mem_history"], patch["mem_pct"]][-30:]
                next_docker.append(nc)
            else:
                next_docker.append(c)
        msg["docker"] = next_docker
    dtel = msg.pop("disks_tel", None)
    if dtel and isinstance(state.get("disks"), list):
        msg["disks"] = [{**d, **dtel[d["dev"]]} if d.get("dev") in dtel else d for d in state["disks"]]
    if v2:
        for k in NESTED_DIFF_KEYS:
            if isinstance(msg.get(k), dict) and isinstance(state.get(k), dict):
                merged_nested = {**state[k], **msg[k]}
                if k == "net" and isinstance(msg[k].get("interfaces_tel"), dict):
                    itel = merged_nested.pop("interfaces_tel")
                    base_if = msg[k].get("interfaces", state[k].get("interfaces"))
                    if isinstance(base_if, list):
                        merged_nested["interfaces"] = [
                            {**it, **itel[it.get("name") or it.get("iface")]}
                            if isinstance(it, dict) and (it.get("name") or it.get("iface")) in itel
                            else it
                            for it in base_if
                        ]
                    elif isinstance(base_if, dict):
                        merged_nested["interfaces"] = {
                            iname: ({**info, **itel[iname]} if iname in itel and isinstance(info, dict) else info)
                            for iname, info in base_if.items()
                        }
                msg[k] = merged_nested
    return {**state, **msg}


def test_keyframe_secs_raised():
    assert KEYFRAME_SECS == 3600.0


def test_first_tick_is_full():
    enc = StatsDeltaEncoder(clock=FakeClock())
    data = _tick()
    assert enc.encode(data) == data


def test_unchanged_keys_are_omitted_v1():
    enc = StatsDeltaEncoder(clock=FakeClock(), version=1)
    enc.encode(_tick())
    out = enc.encode(_tick(cpu={"util": 9, "temp": 40}))
    assert out == {"cpu": {"util": 9, "temp": 40}}


def test_unchanged_keys_and_subkeys_are_omitted_v2():
    enc = StatsDeltaEncoder(clock=FakeClock(), version=2)
    enc.encode(
        _tick(cpu={"util": 5, "temp": 40, "model": "Core", "cores": 14, "governor": "schedutil", "critical": 85})
    )
    out = enc.encode(
        _tick(cpu={"util": 9, "temp": 40, "model": "Core", "cores": 14, "governor": "schedutil", "critical": 85})
    )
    assert out == {"cpu": {"util": 9}}


def test_identical_tick_sends_empty_message():
    for version in (1, 2):
        enc = StatsDeltaEncoder(clock=FakeClock(), version=version)
        enc.encode(_tick())
        assert enc.encode(_tick()) == {}


def test_container_telemetry_goes_in_compact_delta():
    enc = StatsDeltaEncoder(clock=FakeClock())
    enc.encode(_tick())
    out = enc.encode(_tick(docker=[_container("a", cpu_pct=4.5, mem_used=150), _container("b")]))
    assert "docker" not in out
    assert out["docker_tel"] == {"a": {"cpu_pct": 4.5, "mem_used": 150}}


def test_docker_history_changes_do_not_bust_delta():
    """6-second cpu_history/mem_history appends must emit docker_tel, never the full docker list."""
    for version in (1, 2):
        enc = StatsDeltaEncoder(clock=FakeClock(), version=version)
        c1 = _container("a", cpu_pct=1.0, mem_pct=10.0, cpu_history=[1.0], mem_history=[10.0])
        c2 = _container("b", cpu_pct=2.0, mem_pct=20.0, cpu_history=[2.0], mem_history=[20.0])
        enc.encode(_tick(docker=[c1, c2]))

        c1_next = _container("a", cpu_pct=3.5, mem_pct=11.0, cpu_history=[1.0, 3.5], mem_history=[10.0, 11.0])
        out = enc.encode(_tick(docker=[c1_next, c2]))
        assert "docker" not in out
        assert out == {"docker_tel": {"a": {"cpu_pct": 3.5, "mem_pct": 11.0}}}

        # Even if only history rolled over with the same cpu_pct/mem_pct, nothing is sent
        c1_same = _container(
            "a", cpu_pct=3.5, mem_pct=11.0, cpu_history=[1.0, 3.5, 3.5], mem_history=[10.0, 11.0, 11.0]
        )
        assert enc.encode(_tick(docker=[c1_same, c2])) == {}


def test_status_text_drift_is_telemetry_not_structure():
    enc = StatsDeltaEncoder(clock=FakeClock())
    enc.encode(_tick())
    out = enc.encode(_tick(docker=[_container("a", status="Up 4 hours"), _container("b")]))
    assert out == {"docker_tel": {"a": {"status": "Up 4 hours"}}}


def test_structural_changes_send_full_list():
    cases = [
        [_container("a", state="exited"), _container("b")],
        [_container("a")],
        [_container("b"), _container("a")],
        [_container("a"), _container("b"), _container("c")],
        [_container("a", ports=[]), _container("b")],
        [_container("a", name="renamed"), _container("b")],
    ]
    for docker in cases:
        enc = StatsDeltaEncoder(clock=FakeClock())
        enc.encode(_tick())
        out = enc.encode(_tick(docker=docker))
        assert out.get("docker") == docker
        assert "docker_tel" not in out


def test_disks_tel_compact_delta_and_structural_fallback():
    enc = StatsDeltaEncoder(clock=FakeClock(), version=2)
    disks = [_disk("sda", temp=35, active=False), _disk("sdb", temp=34, active=False)]
    first = enc.encode(_tick(disks=disks))
    assert first["disks"] == disks

    # Identical tick -> empty
    assert enc.encode(_tick(disks=disks)) == {}

    # Active + temp flip -> compact disks_tel
    moved = [_disk("sda", temp=37, active=True), _disk("sdb", temp=34, active=False)]
    out = enc.encode(_tick(disks=moved))
    assert "disks" not in out
    assert out == {"disks_tel": {"sda": {"temp": 37, "active": True}}}

    # Entering standby (temp -> None)
    slept = [_disk("sda", temp=None, active=False, standby=True, health="standby"), _disk("sdb", temp=34, active=False)]
    out = enc.encode(_tick(disks=slept))
    assert "disks" not in out
    assert out == {"disks_tel": {"sda": {"temp": None, "active": False, "standby": True, "health": "standby"}}}

    # Structural change (new drive added or risk changed) -> full disks
    added = [*slept, _disk("nvme0n1", temp=42)]
    out = enc.encode(_tick(disks=added))
    assert out.get("disks") == added and "disks_tel" not in out

    # Unkeyed disks (no `dev`) fall back to full list
    unkeyed_enc = StatsDeltaEncoder(clock=FakeClock(), version=2)
    unkeyed_enc.encode(_tick(disks=[{"serial": "A"}]))
    assert unkeyed_enc.encode(_tick(disks=[{"serial": "A"}])) == {}
    assert unkeyed_enc.encode(_tick(disks=[{"serial": "B"}])) == {"disks": [{"serial": "B"}]}


def test_v2_wire_sanitization_and_nested_key_removal():
    enc = StatsDeltaEncoder(clock=FakeClock(), version=2)
    base = {
        "system": {"hostname": "nas", "uptime_str": "2d 0h", "uptime_sec": 172800.0, "kernel": "6.12"},
        "net": {
            "rx": "0 B/s",
            "tx": "0 B/s",
            "rx_rate": 0.0,
            "tx_rate": 0.0,
            "rx_bytes_sec": 0.0,
            "tx_bytes_sec": 0.0,
            "iface": "combined",
        },
        "docker_state": {"available": True, "answering": True, "as_of": 1000, "stale": False},
        "gpu": {"present": True, "model": "Arc", "util_pct": 10, "inference_active": True},
    }
    first = enc.encode(copy.deepcopy(base))
    assert first == base

    # Pure uptime_sec + docker_state.as_of churn emits nothing and never mutates input
    tick2 = copy.deepcopy(base)
    tick2["system"]["uptime_sec"] = 172802.0
    tick2["docker_state"]["as_of"] = 1006
    assert enc.encode(tick2) == {}
    assert tick2["system"]["uptime_sec"] == 172802.0
    assert tick2["docker_state"]["as_of"] == 1006

    # Net rate change strips rx_bytes_sec/tx_bytes_sec from delta while keeping rx_rate/rx
    tick3 = copy.deepcopy(tick2)
    tick3["net"]["rx"] = "1.0 MB/s"
    tick3["net"]["rx_rate"] = 1048576.0
    tick3["net"]["rx_bytes_sec"] = 1048576.0
    out3 = enc.encode(tick3)
    assert out3 == {"net": {"rx": "1.0 MB/s", "rx_rate": 1048576.0}}
    assert tick3["net"]["rx_bytes_sec"] == 1048576.0  # input untouched for lcd_pil.py

    # docker_state real state change includes latest as_of
    tick4 = copy.deepcopy(tick3)
    tick4["docker_state"]["answering"] = False
    tick4["docker_state"]["stale"] = True
    tick4["docker_state"]["as_of"] = 1012
    assert enc.encode(tick4) == {"docker_state": {"answering": False, "stale": True, "as_of": 1012}}

    # Removed nested sub-key (gpu.inference_active going away) emits explicit None once
    tick5 = copy.deepcopy(tick4)
    del tick5["gpu"]["inference_active"]
    assert enc.encode(tick5) == {"gpu": {"inference_active": None}}
    assert enc.encode(tick5) == {}

    # Non-dict replacing nested dict works cleanly
    tick6 = copy.deepcopy(tick5)
    tick6["gpu"] = None
    assert enc.encode(tick6) == {"gpu": None}


def test_keyframe_resends_everything():
    clock = FakeClock()
    enc = StatsDeltaEncoder(keyframe_secs=300, clock=clock)
    enc.encode(_tick())
    assert enc.encode(_tick()) == {}
    clock.t += 300
    assert enc.encode(_tick()) == _tick()
    assert enc.encode(_tick()) == {}


def test_merged_deltas_reproduce_every_tick():
    for version in (1, 2):
        enc = StatsDeltaEncoder(clock=FakeClock(), version=version)
        ticks = [
            _tick(disks=[_disk("sda"), _disk("sdb")]),
            _tick(cpu={"util": 7, "temp": 41}, disks=[_disk("sda", active=True, temp=38), _disk("sdb")]),
            _tick(
                cpu={"util": 7, "temp": 41},
                disks=[_disk("sda", active=True, temp=38), _disk("sdb")],
                docker=[_container("a", cpu_pct=3.0), _container("b", net_rx=99)],
            ),
            _tick(
                cpu={"util": 7, "temp": 41},
                disks=[_disk("sda", active=True, temp=38), _disk("sdb")],
                docker=[_container("a", cpu_pct=3.0, state="exited"), _container("b", net_rx=99)],
            ),
            _tick(
                cpu={"util": 7, "temp": 41},
                disks=[_disk("sda", active=True, temp=38), _disk("sdb")],
                docker=[_container("a", cpu_pct=3.0, state="exited"), _container("b", net_rx=99)],
                events=[{"ts": 2, "msg": "x"}, {"ts": 1, "msg": "boot"}],
            ),
            _tick(
                cpu={"util": 7, "temp": 41},
                disks=[_disk("sda", active=False, temp=37), _disk("sdb"), _disk("nvme0n1")],
                docker=[_container("a", cpu_pct=3.0, state="exited"), _container("b", net_rx=120, status="Up 4h")],
                events=[{"ts": 2, "msg": "x"}, {"ts": 1, "msg": "boot"}],
            ),
        ]
        state = {}
        for data in ticks:
            state = _merge(state, enc.encode(copy.deepcopy(data)), v2=(version == 2))
            assert state == data


def test_v2_delta_slashes_wire_bytes_over_90_percent():
    enc = StatsDeltaEncoder(clock=FakeClock(), version=2)
    docker = [_container(f"c{i}", cpu_history=[1.0] * 30, mem_history=[10.0] * 30) for i in range(26)]
    disks = [_disk(f"sd{chr(97 + i)}", temp=35) for i in range(8)]
    base = {
        "name": "nas",
        "status": "8 OK",
        "ip": "192.0.2.10",
        "cpu": {
            "util": 5.0,
            "temp": 42,
            "model": "Example Multi-Core CPU @ 2.50GHz",
            "cores": 14,
            "governor": "schedutil",
            "load_avg": [0.2, 0.3, 0.4],
            "critical": 85,
        },
        "mem": {"used_gb": 12.1, "total_gb": 64.0, "pct": 18.9, "available_gb": 51.9},
        "net": {
            "rx": "0 B/s",
            "tx": "0 B/s",
            "rx_rate": 0.0,
            "tx_rate": 0.0,
            "rx_bytes_sec": 0.0,
            "tx_bytes_sec": 0.0,
            "iface": "combined",
            "link_speed_mbps": 2500,
        },
        "system": {"hostname": "nas", "uptime_str": "12d 4h", "uptime_sec": 1051200.0, "kernel": "6.12"},
        "docker_state": {"available": True, "answering": True, "as_of": 1000, "stale": False},
        "fan_control": {"profile": "balanced", "pwm1": 80, "pwm2": 80, "pwm3": 90, "driver_mode": "hwmon"},
        "gpu": {
            "present": True,
            "vendor": "Intel",
            "model": "Arc iGPU",
            "codecs": ["h264", "hevc", "av1"],
            "ready": True,
        },
        "npu": {"present": True, "vendor": "Intel", "model": "NPU", "frameworks": ["openvino"], "ready": True},
        "ups": {"connected": True, "status": "OL", "battery_charge": 100, "power_watts": 45.0},
        "disks": disks,
        "docker": docker,
        "events": [{"id": i, "ts": 1000 + i, "msg": f"event {i}"} for i in range(40)],
    }
    enc.encode(copy.deepcopy(base))

    moved = copy.deepcopy(base)
    moved["cpu"]["util"] = 6.4
    moved["system"]["uptime_sec"] = 1051202.0
    moved["docker_state"]["as_of"] = 1006
    moved["disks"][0]["active"] = True
    moved["docker"][0]["cpu_pct"] = 4.2
    moved["docker"][0]["cpu_history"] = [*moved["docker"][0]["cpu_history"][1:], 4.2]
    moved["docker"][1]["mem_pct"] = 12.4
    moved["docker"][1]["mem_history"] = [*moved["docker"][1]["mem_history"][1:], 12.4]

    full_bytes = len(json.dumps(moved))
    delta_bytes = len(json.dumps(enc.encode(moved)))
    assert delta_bytes < full_bytes * 0.10


def test_full_queue_resyncs_with_snapshot_instead_of_dropping():
    async def run():
        b = StatsBroadcaster()
        b.broadcast({"cpu": 1, "mem": 2}, full_data={"cpu": 1, "mem": 2})
        q = await b.subscribe()
        assert json.loads(q.get_nowait()[len("data: ") :]) == {"cpu": 1, "mem": 2}
        for i in range(q.maxsize):
            q.put_nowait(f'data: {{"cpu": {i}}}\n\n')
        b._latest_full_data = {"cpu": 9, "mem": 3}
        b._deliver('data: {"cpu": 9}\n\n')
        assert q.qsize() == 1
        assert json.loads(q.get_nowait()[len("data: ") :]) == {"cpu": 9, "mem": 3}

    asyncio.run(run())


def test_broadcaster_skips_empty_delta_and_routes_v1_v2():
    async def run():
        b = StatsBroadcaster()
        b.set_loop(asyncio.get_running_loop())
        initial = {"cpu": {"util": 1, "temp": 40}, "name": "nas"}
        q1 = await b.subscribe(initial, version=1)
        q2 = await b.subscribe(initial, version=2)
        assert b.get_subscriber_count() == 2
        assert b.get_subscriber_count(1) == 1
        assert b.get_subscriber_count(2) == 1
        assert b.has_subscribers(1) and b.has_subscribers(2)
        q1.get_nowait()
        q2.get_nowait()

        # Empty delta updates snapshot without delivering any frame
        updated_full = {"cpu": {"util": 1, "temp": 40}, "name": "nas", "uptime": "1m"}
        b.broadcast({}, full_data=updated_full)
        await asyncio.sleep(0)
        assert q1.empty() and q2.empty()
        assert b._latest_full_data == updated_full

        # Versioned broadcast routes v1 to q1 and v2 to q2
        b.broadcast_versioned(
            v1_data={"cpu": {"util": 5, "temp": 40}},
            v2_data={"cpu": {"util": 5}},
            full_data={"cpu": {"util": 5, "temp": 40}, "name": "nas"},
        )
        await asyncio.sleep(0)
        assert json.loads(q1.get_nowait()[6:]) == {"cpu": {"util": 5, "temp": 40}}
        assert json.loads(q2.get_nowait()[6:]) == {"cpu": {"util": 5}}

        # Unversioned broadcast (e.g. POST /api/layout) reaches both v1 and v2
        b.broadcast({"layout": {"version": 42}}, full_data=updated_full)
        await asyncio.sleep(0)
        assert json.loads(q1.get_nowait()[6:]) == {"layout": {"version": 42}}
        assert json.loads(q2.get_nowait()[6:]) == {"layout": {"version": 42}}

        await b.unsubscribe(q1)
        await b.unsubscribe(q2)
        assert not b.has_subscribers()

    asyncio.run(run())


def test_stats_collector_publish_skips_empty_delta_and_updates_snapshot(monkeypatch):
    b = StatsBroadcaster()
    sent = []

    async def run():
        b.set_loop(asyncio.get_running_loop())
        q = await b.subscribe({"cpu": {"util": 5, "temp": 40}}, version=2)
        q.get_nowait()

        monkeypatch.setattr(sc, "broadcaster", b)
        monkeypatch.setattr(sc, "_delta_encoder", StatsDeltaEncoder(version=1))
        monkeypatch.setattr(sc, "_delta_encoder_v2", StatsDeltaEncoder(version=2))
        monkeypatch.setattr(sc, "evaluate_system_alerts", lambda u, ups: None)
        monkeypatch.setattr(sc, "log_metrics", lambda *a, **k: None)
        monkeypatch.setattr("backend.services.ups_watchdog.check_ups_power_watchdog", lambda ups, now: None)
        monkeypatch.setattr(
            sc, "docker_state", lambda: {"available": True, "answering": True, "as_of": 100, "stale": False}
        )

        tick = {
            "unraid": {},
            "ups": {},
            "cpu": {"util": 5, "temp": 40},
            "mem": {"pct": 10},
            "system": {"hostname": "nas", "uptime_str": "1d", "uptime_sec": 86400.0},
            "name": "nas",
        }
        sc._publish(copy.deepcopy(tick), [], [], {}, 1000.0)
        await asyncio.sleep(0)
        sent.append(json.loads(q.get_nowait()[6:]))

        # Second tick only changes uptime_sec -> empty v2 delta -> nothing pushed, snapshot updated!
        tick2 = copy.deepcopy(tick)
        tick2["system"]["uptime_sec"] = 86402.0
        sc._publish(tick2, [], [], {}, 1002.0)
        await asyncio.sleep(0)
        assert q.empty()
        assert b._latest_full_data["system"]["uptime_sec"] == 86402.0

        await b.unsubscribe(q)

    asyncio.run(run())
    assert len(sent) == 1


def test_post_layout_broadcasts_only_layout_delta(client, auth_headers, monkeypatch):
    calls = []
    monkeypatch.setattr(
        system_api.Z_STATE, "cached_stats", {"name": "nas", "cpu": {"util": 5}, "docker": [{"id": "c1"}]}
    )
    monkeypatch.setattr(
        system_api.broadcaster,
        "broadcast",
        lambda data, full_data=None: calls.append((data, full_data)),
    )
    payload = {
        "order": ["metric-cpu"],
        "vis": {"metric-cpu": True},
        "sizes": {"metric-cpu": "full"},
        "clock_format": "24",
    }
    res = client.post("/api/layout", json=payload, headers=auth_headers)
    assert res.status_code == 200
    assert len(calls) == 1
    delta, full_data = calls[0]
    assert list(delta.keys()) == ["layout"]
    assert delta["layout"]["order"] == ["metric-cpu"]
    assert full_data is not None and full_data["name"] == "nas" and full_data["layout"] == delta["layout"]


def test_stats_stream_streaming_gzip_decompresses_frame_by_frame(client, auth_headers, monkeypatch):
    b = StatsBroadcaster()
    initial = {
        "name": "nas",
        "status": "2 OK",
        "cpu": {"util": 5, "temp": 40, "model": "Test CPU", "cores": 8},
        "disks": [_disk("sda"), _disk("sdb")],
    }
    monkeypatch.setattr(stats_api, "broadcaster", b)
    monkeypatch.setattr(stats_api.Z_STATE, "cached_stats", dict(initial))
    monkeypatch.setattr(stats_api.Z_STATE, "shutting_down", False)

    # Pre-queue a second delta frame + shutdown sentinel right after subscribe
    orig_subscribe = b.subscribe

    async def subscribe_with_frames(initial_data=None, version=1):
        q = await orig_subscribe(initial_data, version=version)
        await q.put('data: {"cpu":{"util":12},"disks_tel":{"sda":{"active":true}}}\n\n')
        await q.put(None)
        return q

    monkeypatch.setattr(b, "subscribe", subscribe_with_frames)

    with client.stream(
        "GET",
        "/api/stats/stream?v=2",
        headers={**auth_headers, "Accept-Encoding": "gzip"},
    ) as resp:
        assert resp.status_code == 200
        assert resp.headers.get("content-encoding") == "gzip"
        assert "Accept-Encoding" in resp.headers.get("vary", "")
        assert resp.headers.get("x-accel-buffering") == "no"

        decomp = zlib.decompressobj(wbits=31)
        raw_chunks = [c for c in resp.iter_raw() if c]
        assert raw_chunks[0][:2] == b"\x1f\x8b"  # valid gzip magic header

        frames = []
        buf = b""
        for chunk in raw_chunks:
            buf += decomp.decompress(chunk)
            while b"\n\n" in buf:
                frame, buf = buf.split(b"\n\n", 1)
                frames.append(frame.decode("utf-8"))
        tail = decomp.flush()
        if tail:
            buf += tail
        assert buf == b""

    assert len(frames) == 2
    assert frames[0].startswith("data: ") and json.loads(frames[0][6:]) == initial
    assert frames[1] == 'data: {"cpu":{"util":12},"disks_tel":{"sda":{"active":true}}}'


def test_stats_stream_raw_and_identity_bypass_gzip(client, auth_headers, monkeypatch):
    b = StatsBroadcaster()
    initial = {"name": "nas", "cpu": {"util": 3}}
    monkeypatch.setattr(stats_api, "broadcaster", b)
    monkeypatch.setattr(stats_api.Z_STATE, "cached_stats", dict(initial))
    monkeypatch.setattr(stats_api.Z_STATE, "shutting_down", False)

    orig_subscribe = b.subscribe

    async def subscribe_one(initial_data=None, version=1):
        q = await orig_subscribe(initial_data, version=version)
        await q.put(None)
        return q

    monkeypatch.setattr(b, "subscribe", subscribe_one)

    with client.stream(
        "GET",
        "/api/stats/stream?v=2&raw=1",
        headers={**auth_headers, "Accept-Encoding": "gzip"},
    ) as resp:
        assert resp.status_code == 200
        assert "content-encoding" not in resp.headers
        raw = b"".join(resp.iter_raw()).decode("utf-8")
        assert json.loads(raw[6:]) == initial

    with client.stream(
        "GET",
        "/api/stats/stream?v=2",
        headers={**auth_headers, "Accept-Encoding": "identity"},
    ) as resp:
        assert resp.status_code == 200
        assert "content-encoding" not in resp.headers
        raw = b"".join(resp.iter_raw()).decode("utf-8")
        assert json.loads(raw[6:]) == initial

    for enc_header in ("gzip;q=0", "gzip;q=bad", "br, gzip;q=0.0"):
        with client.stream(
            "GET",
            "/api/stats/stream?v=2",
            headers={**auth_headers, "Accept-Encoding": enc_header},
        ) as resp:
            assert resp.status_code == 200
            assert "content-encoding" not in resp.headers


def _event(n, **over):
    return {
        "id": n,
        "ts": 1000 + n,
        "level": "info",
        "title": f"Entry {n}",
        "message": "something happened " * 3,
        **over,
    }


def test_only_new_and_changed_log_entries_are_sent():
    """SET-13: one new entry sent the whole list of up to 100 again."""
    clock = FakeClock()
    enc = StatsDeltaEncoder(clock=clock)
    events = [_event(n) for n in range(100, 0, -1)]
    state = enc.encode(_tick(events=events))
    assert len(state["events"]) == 100
    clock.t += 2
    assert "events" not in enc.encode(_tick(events=events)) and "events_new" not in enc.encode(_tick(events=events))

    # a new entry pushes the oldest out
    events = [_event(101), *events[:99]]
    msg = enc.encode(_tick(events=events))
    assert "events" not in msg and msg["events_new"] == [_event(101)]
    assert len(json.dumps(msg)) < len(json.dumps(events)) / 20  # the stream is not larger: far smaller
    state = _merge(state, msg, v2=True)
    assert state["events"] == events

    # a repeat is counted on its entry, which becomes the newest
    again = _event(50, count=2, last_ts=5000)
    events = [again, *[e for e in events if e["id"] != 50]]
    msg = enc.encode(_tick(events=events))
    assert msg["events_new"] == [again]
    state = _merge(state, msg, v2=True)
    assert state["events"] == events

    # the log was cleared: the list itself is sent
    msg = enc.encode(_tick(events=[]))
    assert msg["events"] == [] and "events_new" not in msg
    state = _merge(state, msg, v2=True)
    msg = enc.encode(_tick(events=[_event(102)]))
    assert msg["events_new"] == [_event(102)]
    assert _merge(state, msg, v2=True)["events"] == [_event(102)]

    # a keyframe carries the whole list, so a client can never drift for long
    clock.t += KEYFRAME_SECS + 1
    assert enc.encode(_tick(events=[_event(102)]))["events"] == [_event(102)]


def test_entries_without_an_id_are_sent_whole_as_before():
    enc = StatsDeltaEncoder(clock=FakeClock())
    enc.encode(_tick())
    assert "events" not in enc.encode(_tick())
    msg = enc.encode(_tick(events=[{"ts": 2, "msg": "again"}, {"ts": 1, "msg": "boot"}]))
    assert msg["events"][0]["msg"] == "again" and "events_new" not in msg


def test_nested_dict_to_none_oscillation_v2():
    """Transitioning a NESTED_DIFF_KEYS field dict -> None -> dict -> None must not drop the second None."""
    enc = StatsDeltaEncoder(clock=FakeClock(), version=2)
    ups_online = {"status": "OL", "battery": 100}

    t1 = _tick(ups=ups_online)
    state = enc.encode(t1)
    assert state["ups"] == ups_online

    # dict -> None
    m2 = enc.encode(_tick(ups=None))
    assert "ups" in m2 and m2["ups"] is None
    state = _merge(state, m2, v2=True)
    assert state["ups"] is None

    # None -> dict
    m3 = enc.encode(_tick(ups=ups_online))
    assert m3["ups"] == ups_online
    state = _merge(state, m3, v2=True)
    assert state["ups"] == ups_online

    # dict -> None again (previously dropped because _last["ups"] still held "null")
    m4 = enc.encode(_tick(ups=None))
    assert "ups" in m4 and m4["ups"] is None
    state = _merge(state, m4, v2=True)
    assert state["ups"] is None


def test_disks_unkeyed_to_keyed_oscillation_v2():
    """Transitioning disks unkeyed -> keyed -> same unkeyed must not drop the second unkeyed list."""
    enc = StatsDeltaEncoder(clock=FakeClock(), version=2)
    unkeyed = [{"name": "mystery-disk", "temp": 35}]
    keyed = [_disk("sda", temp=36)]

    # Start unkeyed
    state = enc.encode(_tick(disks=unkeyed))
    assert state["disks"] == unkeyed

    # Switch to keyed
    m2 = enc.encode(_tick(disks=keyed))
    assert m2["disks"] == keyed
    state = _merge(state, m2, v2=True)
    assert state["disks"] == keyed

    # Switch back to the exact same unkeyed list (previously dropped because _last["disks"] stayed stale)
    m3 = enc.encode(_tick(disks=unkeyed))
    assert m3["disks"] == unkeyed
    state = _merge(state, m3, v2=True)
    assert state["disks"] == unkeyed


def test_broadcaster_subscriber_checks_thread_safe():
    """Concurrent background subscriber checks never raise RuntimeError during subscribe/unsubscribe."""
    b = StatsBroadcaster()
    errors: list[BaseException] = []
    stop = threading.Event()

    def reader() -> None:
        try:
            while not stop.is_set():
                total = b.get_subscriber_count()
                c1 = b.get_subscriber_count(1)
                c2 = b.get_subscriber_count(2)
                assert total >= 0 and c1 >= 0 and c2 >= 0
                assert isinstance(b.has_subscribers(), bool)
                assert isinstance(b.has_subscribers(1), bool)
                assert isinstance(b.has_subscribers(2), bool)
        except BaseException as exc:  # pragma: no cover - regression guard
            errors.append(exc)

    async def churn() -> None:
        t = threading.Thread(target=reader, daemon=True)
        t.start()
        try:
            for i in range(250):
                q1 = await b.subscribe({"cpu": {"util": i}}, version=1)
                q2 = await b.subscribe({"cpu": {"util": i}}, version=2)
                b._deliver(f"data: {i}\n\n", version=2)
                await b.unsubscribe(q1)
                await b.unsubscribe(q2)
        finally:
            stop.set()
            t.join(timeout=5)
            assert not t.is_alive()

        # Also verify dead-queue pruning and shutdown stay consistent under the lock
        class BrokenQueue:
            def full(self) -> bool:
                return False

            def put_nowait(self, _item) -> None:
                raise RuntimeError("closed")

        q_ok = await b.subscribe({"cpu": {"util": 1}}, version=2)
        with b._lock:
            b._subscribers.add(BrokenQueue())  # type: ignore[arg-type]
        b._deliver("data: ok\n\n", version=1)
        assert b.get_subscriber_count() == 1
        assert b.get_subscriber_count(2) == 1
        b.shutdown()
        assert not b.has_subscribers()
        assert await q_ok.get() is not None
        assert await q_ok.get() is None

    asyncio.run(churn())
    assert errors == []


def test_disks_tel_includes_throughput_and_status_fields():
    enc = StatsDeltaEncoder(clock=FakeClock(), version=2)
    base_disks = [
        _disk("sda", read_bytes_sec=0.0, write_bytes_sec=0.0, read_kbps=0.0, write_kbps=0.0, status="active"),
        _disk("sdb", read_bytes_sec=0.0, write_bytes_sec=0.0, read_kbps=0.0, write_kbps=0.0, status="standby"),
    ]
    state = enc.encode(_tick(disks=base_disks))

    moved_disks = [
        _disk(
            "sda", read_bytes_sec=1048576.0, write_bytes_sec=524288.0, read_kbps=1024.0, write_kbps=512.0, status="busy"
        ),
        _disk("sdb", read_bytes_sec=0.0, write_bytes_sec=0.0, read_kbps=0.0, write_kbps=0.0, status="standby"),
    ]
    delta = enc.encode(_tick(disks=moved_disks))
    assert "disks" not in delta
    assert delta == {
        "disks_tel": {
            "sda": {
                "read_bytes_sec": 1048576.0,
                "write_bytes_sec": 524288.0,
                "read_kbps": 1024.0,
                "write_kbps": 512.0,
                "status": "busy",
            }
        }
    }
    state = _merge(state, delta, v2=True)
    assert state["disks"] == moved_disks


def test_net_interfaces_dict_emits_compact_interfaces_tel_v2():
    def _net(eth0_rx=100.0, eth0_tx=50.0, eth0_state="up", extra=None):
        ifaces = {
            "eth0": {
                "rx": f"{int(eth0_rx)} B/s",
                "tx": f"{int(eth0_tx)} B/s",
                "rx_bytes": int(eth0_rx * 10),
                "tx_bytes": int(eth0_tx * 10),
                "rx_rate": eth0_rx,
                "tx_rate": eth0_tx,
                "is_physical": True,
                "is_bond": False,
                "is_bridge": False,
                "operstate": eth0_state,
                "link_speed_mbps": 2500,
            },
            "br0": {
                "rx": "0 B/s",
                "tx": "0 B/s",
                "rx_bytes": 5000,
                "tx_bytes": 4000,
                "rx_rate": 0.0,
                "tx_rate": 0.0,
                "is_physical": False,
                "is_bond": False,
                "is_bridge": True,
                "operstate": "up",
                "link_speed_mbps": 2500,
            },
        }
        if extra:
            ifaces.update(extra)
        return {
            "rx": f"{int(eth0_rx)} B/s",
            "tx": f"{int(eth0_tx)} B/s",
            "rx_bytes": int(eth0_rx * 10),
            "tx_bytes": int(eth0_tx * 10),
            "rx_rate": eth0_rx,
            "tx_rate": eth0_tx,
            "rx_bytes_sec": eth0_rx,
            "tx_bytes_sec": eth0_tx,
            "iface": "combined",
            "link_speed_mbps": 2500,
            "interfaces": ifaces,
        }

    enc_v2 = StatsDeltaEncoder(clock=FakeClock(), version=2)
    enc_v1 = StatsDeltaEncoder(clock=FakeClock(), version=1)

    first = _tick(net=_net())
    state_v2 = enc_v2.encode(copy.deepcopy(first))
    enc_v1.encode(copy.deepcopy(first))

    # Only live counters on eth0 change: v2 emits compact interfaces_tel, v1 emits full net
    second = _tick(net=_net(eth0_rx=250.0, eth0_tx=50.0))
    delta_v2 = enc_v2.encode(copy.deepcopy(second))
    delta_v1 = enc_v1.encode(copy.deepcopy(second))

    assert "interfaces" not in delta_v2["net"]
    assert delta_v2["net"]["interfaces_tel"] == {"eth0": {"rx": "250 B/s", "rx_bytes": 2500, "rx_rate": 250.0}}
    assert "interfaces" in delta_v1["net"] and "interfaces_tel" not in delta_v1["net"]

    state_v2 = _merge(state_v2, delta_v2, v2=True)
    assert state_v2["net"]["interfaces"] == second["net"]["interfaces"]

    # Identical tick sends no net key at all
    assert enc_v2.encode(copy.deepcopy(second)) == {}

    # Structural change (operstate changes) sends full interfaces
    third = _tick(net=_net(eth0_rx=250.0, eth0_tx=50.0, eth0_state="down"))
    delta_struct = enc_v2.encode(copy.deepcopy(third))
    assert "interfaces" in delta_struct["net"] and "interfaces_tel" not in delta_struct["net"]
    state_v2 = _merge(state_v2, delta_struct, v2=True)
    assert state_v2["net"]["interfaces"] == third["net"]["interfaces"]


def test_net_interfaces_list_emits_compact_interfaces_tel_and_handles_removal_v2():
    def _list_net(rx0=100.0, mac0="aa:bb:cc:dd:ee:01", include_ifaces=True):
        net = {"rx": f"{int(rx0)} B/s", "tx": "0 B/s", "rx_rate": rx0, "tx_rate": 0.0}
        if include_ifaces:
            net["interfaces"] = [
                {
                    "name": "eth0",
                    "mac": mac0,
                    "ip": "192.168.1.10",
                    "speed": 2500,
                    "duplex": "full",
                    "state": "up",
                    "mtu": 1500,
                    "rx_bytes_sec": rx0,
                    "tx_bytes_sec": 0.0,
                    "rx_bytes": int(rx0 * 5),
                    "tx_bytes": 0,
                    "rx": f"{int(rx0)} B/s",
                    "tx": "0 B/s",
                },
                {
                    "iface": "eth1",
                    "mac": "aa:bb:cc:dd:ee:02",
                    "ip": "192.168.1.11",
                    "speed": 1000,
                    "duplex": "full",
                    "state": "up",
                    "mtu": 1500,
                    "rx_bytes_sec": 0.0,
                    "tx_bytes_sec": 0.0,
                    "rx_bytes": 10,
                    "tx_bytes": 20,
                    "rx": "0 B/s",
                    "tx": "0 B/s",
                },
            ]
        return net

    enc = StatsDeltaEncoder(clock=FakeClock(), version=2)
    t1 = _tick(net=_list_net(rx0=100.0))
    state = enc.encode(copy.deepcopy(t1))

    t2 = _tick(net=_list_net(rx0=400.0))
    d2 = enc.encode(copy.deepcopy(t2))
    assert "interfaces" not in d2["net"]
    assert d2["net"]["interfaces_tel"] == {"eth0": {"rx": "400 B/s", "rx_bytes": 2000, "rx_bytes_sec": 400.0}}
    state = _merge(state, d2, v2=True)
    assert state["net"]["interfaces"] == t2["net"]["interfaces"]

    # Metadata change (mac) sends full list
    t3 = _tick(net=_list_net(rx0=400.0, mac0="aa:bb:cc:dd:ee:99"))
    d3 = enc.encode(copy.deepcopy(t3))
    assert "interfaces" in d3["net"] and "interfaces_tel" not in d3["net"]
    state = _merge(state, d3, v2=True)
    assert state["net"]["interfaces"] == t3["net"]["interfaces"]

    # Removing interfaces emits None
    t4 = _tick(net=_list_net(rx0=400.0, include_ifaces=False))
    d4 = enc.encode(copy.deepcopy(t4))
    assert d4["net"] == {"interfaces": None}


def test_net_none_dict_oscillation_and_interfaces_dict_list_transition_v2():
    enc = StatsDeltaEncoder(clock=FakeClock(), version=2)
    net_dict = {
        "rx": "10 B/s",
        "tx": "5 B/s",
        "rx_rate": 10.0,
        "tx_rate": 5.0,
        "interfaces": {
            "eth0": {"rx": "10 B/s", "rx_bytes": 100, "operstate": "up"},
        },
    }
    net_list = {
        "rx": "20 B/s",
        "tx": "5 B/s",
        "rx_rate": 20.0,
        "tx_rate": 5.0,
        "interfaces": [
            {"name": "eth0", "rx": "20 B/s", "rx_bytes": 200, "operstate": "up"},
        ],
    }

    # First tick None -> dict -> None must NOT drop the second None
    assert enc.encode(_tick(net=None))["net"] is None
    d1 = enc.encode(_tick(net=copy.deepcopy(net_dict)))
    assert d1["net"] == net_dict
    d2 = enc.encode(_tick(net=None))
    assert d2 == {"net": None}

    # Back to dict, then switch interfaces dict -> list -> dict cleanly
    state = _merge({"net": None}, enc.encode(_tick(net=copy.deepcopy(net_dict))), v2=True)
    assert state["net"] == net_dict

    d_list = enc.encode(_tick(net=copy.deepcopy(net_list)))
    assert isinstance(d_list["net"]["interfaces"], list) and "interfaces_tel" not in d_list["net"]
    state = _merge(state, d_list, v2=True)
    assert state["net"] == net_list

    # Counter-only change while list-shaped uses interfaces_tel
    net_list_2 = copy.deepcopy(net_list)
    net_list_2["interfaces"][0]["rx_bytes"] = 300
    d_list_tel = enc.encode(_tick(net=net_list_2))
    assert "interfaces" not in d_list_tel["net"]
    assert d_list_tel["net"]["interfaces_tel"] == {"eth0": {"rx_bytes": 300}}
    state = _merge(state, d_list_tel, v2=True)
    assert state["net"]["interfaces"] == net_list_2["interfaces"]

    # Switch back list -> dict sends full dict interfaces
    d_dict_back = enc.encode(_tick(net=copy.deepcopy(net_dict)))
    assert isinstance(d_dict_back["net"]["interfaces"], dict) and "interfaces_tel" not in d_dict_back["net"]
    state = _merge(state, d_dict_back, v2=True)
    assert state["net"]["interfaces"] == net_dict["interfaces"]


def test_disks_tel_emits_none_when_field_disappears():
    enc = StatsDeltaEncoder(clock=FakeClock(), version=2)
    d_active = _disk("sda", temp=38, active=True, read_bytes_sec=4096.0, status="active")
    state = enc.encode(_tick(disks=[d_active]))

    # Drive enters standby and omits read_bytes_sec & status from its telemetry dict
    d_standby = _disk("sda", temp=None, active=False, standby=True)
    delta = enc.encode(_tick(disks=[d_standby]))
    assert "disks" not in delta
    assert delta["disks_tel"]["sda"]["read_bytes_sec"] is None
    assert delta["disks_tel"]["sda"]["status"] is None
    assert delta["disks_tel"]["sda"]["temp"] is None
    assert delta["disks_tel"]["sda"]["standby"] is True
    state = _merge(state, delta, v2=True)
    assert state["disks"][0]["read_bytes_sec"] is None
    assert state["disks"][0]["status"] is None
