"""A2: the machine's own settings go with the settings copy and are offered back, never applied by
themselves, after a restore on another machine; the network goes back as a trial."""

import json

import pytest

from backend import runtime
from backend.hardware.net import managed
from backend.services import machine_settings as ms

STATIC = "[Match]\nName=enp1s0\n\n[Network]\nAddress=192.168.50.10/24\nGateway=192.168.50.1\n"
VLAN_NETDEV = "[NetDev]\nName=enp1s0.20\nKind=vlan\n\n[VLAN]\nId=20\n"


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(ms, "DATA_DIR", str(tmp_path))
    mid = tmp_path / "machine-id"
    mid.write_text("aaaa\n")
    monkeypatch.setattr(ms, "MACHINE_ID", str(mid))
    monkeypatch.setattr(ms.machine_id, "__defaults__", (str(mid),))
    now = {"network": {}, "ntp": [], "arc_max": 0, "power_profile": "balanced"}
    monkeypatch.setattr(ms, "gather", lambda: {"machine": ms.machine_id(), "at": 1.0, **now})
    monkeypatch.setattr(managed, "is_a_port", lambda name: name in ("enp1s0",))
    events = []
    monkeypatch.setattr("backend.state.add_event", lambda *a, **k: events.append(a))
    return tmp_path, mid, now, events


def _write(path, data):
    path.write_text(json.dumps(data))


def test_this_machines_own_record_is_never_an_offer(machine):
    tmp, _, _, events = machine
    ms.record()
    ms.record()
    assert json.loads((tmp / "machine_settings.json").read_text())["machine"] == "aaaa"
    assert not (tmp / "machine_settings_offer.json").exists() and events == []


def test_a_record_from_another_machine_becomes_an_offer_and_is_told(machine):
    tmp, _, _, events = machine
    _write(
        tmp / "machine_settings.json",
        {
            "machine": "bbbb",
            "at": 5.0,
            "network": {
                "05-kiboto-enp1s0.network": STATIC,
                "05-kiboto-eth9.network": "[Match]\nName=eth9\n\n[Network]\nDHCP=yes\n",
            },
            "ntp": ["time.example.org"],
            "arc_max": 4 * 1024**3,
            "power_profile": "balanced",
        },
    )
    ms.record()
    assert (tmp / "machine_settings_offer.json").exists() and len(events) == 1
    assert json.loads((tmp / "machine_settings.json").read_text())["machine"] == "aaaa"
    found = ms.offer()
    kinds = {i["kind"]: i for i in found["items"]}
    assert set(kinds) == {"network", "ntp", "arc_max"}  # the power profile is the same here
    assert kinds["network"]["files"] == ["05-kiboto-enp1s0.network"] and kinds["network"]["missing"] == ["eth9"]


def test_putting_back_tries_the_network_and_sets_the_rest(machine, monkeypatch):
    from backend import door
    from backend.hardware.pal import zfs_arc
    from backend.services import host_ntp

    tmp, _, now, _ = machine
    _write(
        tmp / "machine_settings_offer.json",
        {"machine": "bbbb", "network": {"05-kiboto-enp1s0.network": STATIC}, "ntp": ["time.example.org"], "arc_max": 0},
    )
    seen = []
    monkeypatch.setattr(host_ntp, "set_servers", lambda servers: seen.append(("ntp", servers)))
    monkeypatch.setattr(zfs_arc, "set_arc_max", lambda n: seen.append(("arc", n)))
    monkeypatch.setattr(door, "via", lambda op, here, **a: seen.append((op, a)) or {"canary_id": "k"})
    out = ms.apply(["network", "ntp", "arc_max"])
    assert out == {"applied": ["ntp", "network"], "trial": {"canary_id": "k"}}  # arc_max 0: nothing to offer
    assert seen[0] == ("ntp", ["time.example.org"])
    assert seen[1] == ("network.try_files", {"files": {"05-kiboto-enp1s0.network": STATIC}})
    # the trial went back: still offered; once this machine has it, the offer is gone
    assert ms.offer() is not None
    now["network"] = {"05-kiboto-enp1s0.network": STATIC}
    now["ntp"] = ["time.example.org"]
    assert ms.offer() is None and not (tmp / "machine_settings_offer.json").exists()


def test_only_missing_ports_left_is_nothing_to_offer(machine):
    tmp, _, _, _ = machine
    _write(
        tmp / "machine_settings_offer.json",
        {"machine": "bbbb", "network": {"05-kiboto-eth9.network": "[Match]\nName=eth9\n"}},
    )
    assert ms.offer() is None and not (tmp / "machine_settings_offer.json").exists()


def test_nothing_is_offered_off_kiboto_os_or_without_an_offer(machine, monkeypatch):
    assert ms.offer() is None
    with pytest.raises(ValueError):
        ms.apply(["ntp"])
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert ms.record() is None


def test_own_files_leave_out_the_name_pins(tmp_path, monkeypatch):
    for name, text in {
        "05-kiboto-enp1s0.network": STATIC,
        "05-kiboto-enp1s0.20.netdev": VLAN_NETDEV,
        "10-kiboto-enp1s0.link": "[Match]\nMACAddress=aa:bb\n",
        "99-other.network": "x",
    }.items():
        (tmp_path / name).write_text(text)
    monkeypatch.setattr(managed, "DIR", str(tmp_path))
    assert sorted(managed.own_files(str(tmp_path))) == ["05-kiboto-enp1s0.20.netdev", "05-kiboto-enp1s0.network"]


def test_the_files_trial_takes_only_kibotos_files_for_ports_here(monkeypatch):
    monkeypatch.setattr(managed, "networkd_runs", lambda do=None: True)
    monkeypatch.setattr(managed, "is_a_port", lambda name: name == "enp1s0")
    monkeypatch.setattr(managed, "is_wireless", lambda name: False)
    begun = {}
    monkeypatch.setattr(
        managed,
        "_begin",
        lambda files, ifaces, timeout, plain, do, later: (
            begun.update(f=files, i=ifaces, t=timeout) or {"canary_id": "k"}
        ),
    )
    files = {
        "05-kiboto-enp1s0.20.netdev": VLAN_NETDEV,
        "05-kiboto-enp1s0.20.network": "[Match]\nName=enp1s0.20\n",
        "05-kiboto-enp1s0.network": STATIC,
    }
    assert managed.start_files_trial(files, timeout=9999)["canary_id"] == "k"
    assert begun["i"] == ["enp1s0.20", "enp1s0"] and begun["t"] == managed.LONGEST
    assert all(p.startswith(managed.DIR + "/05-kiboto-") for p in begun["f"])
    for bad in (
        {"../../etc/passwd": "x"},
        {"10-kiboto-enp1s0.link": "x"},
        {"05-kiboto-eth9.network": STATIC},  # no such port here
        {"05-kiboto-eth7.network": "[Match]\nName=eth7\n"},  # its own Name= is not a link it makes
        {"05-kiboto-enp1s0.network": "a\0b"},
        {},
    ):
        with pytest.raises(ValueError):
            managed.start_files_trial(bad)


def test_the_door_knows_the_files_trial():
    from backend.services import host_door

    assert set(host_door.OPERATIONS["network.try_files"].args) == {"files"}


def test_the_routes(monkeypatch, client, auth_headers):
    monkeypatch.setattr(ms, "offer", lambda: {"from": 1, "items": [{"kind": "ntp", "value": ["a"]}]})
    monkeypatch.setattr(ms, "apply", lambda kinds: {"applied": kinds, "trial": None})
    monkeypatch.setattr(ms, "dismiss", lambda: None)
    h = auth_headers
    url = "/api/system/machine/restored-settings"
    assert client.get(url, headers=h).json()["offer"]["items"][0]["kind"] == "ntp"
    assert client.post(url, json={"kinds": ["ntp"]}, headers=h).json()["applied"] == ["ntp"]
    assert client.post(url, json={"kinds": ["rm -rf"]}, headers=h).status_code == 422
    assert client.delete(url, headers=h).json() == {"offer": None}
