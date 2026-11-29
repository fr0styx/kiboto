"""Tests for ZFS pool properties (autotrim, autoexpand, compression, atime, recordsize) and SSD TRIM."""

import pytest

TRIM_STATUS_TRIMMING = """  pool: tank
 state: ONLINE
config:
\tNAME        STATE
\ttank        ONLINE
\t  nvme0n1   ONLINE  (trimming, 42.5% complete)
"""

TRIM_STATUS_UNSUPPORTED = """  pool: tank
 state: ONLINE
config:
\tNAME        STATE
\ttank        ONLINE
\t  sda       ONLINE  (trim unsupported)
"""


def test_zfs_properties_get_set_and_trim(monkeypatch):
    from backend.hardware.pal import zfs_properties as zp

    state = {
        "autotrim": "off",
        "autoexpand": "off",
        "readonly": "off",
        "compression": "zstd",
        "atime": "off",
        "recordsize": "128K",
        "trim_status": "  nvme0n1 ONLINE (untrimmed)\n",
    }
    ran: list[list[str]] = []

    def fake_run(cmd):
        ran.append(cmd)
        if cmd[:4] == ["zpool", "get", "-H", "-o"]:
            if cmd[-1] == "missing":
                return (1, "", "cannot open 'missing': no such pool")
            return (0, f"{state['autotrim']}\n{state['autoexpand']}\n{state['readonly']}\n", "")
        if cmd[:4] == ["zfs", "get", "-H", "-o"]:
            return (0, f"{state['compression']}\n{state['atime']}\n{state['recordsize']}\n", "")
        if cmd[:3] == ["zpool", "status", "-t"]:
            return (0, state["trim_status"], "")
        if cmd[:2] == ["zpool", "set"] or cmd[:2] == ["zfs", "set"]:
            k, v = cmd[2].split("=", 1)
            state[k] = v
            return (0, "", "")
        if cmd[:2] == ["zpool", "trim"]:
            state["trim_status"] = TRIM_STATUS_TRIMMING if "-c" not in cmd else "  nvme0n1 ONLINE (trimmed)\n"
            return (0, "", "")
        return (1, "", "unexpected")

    # Initial read & trim status parsing
    cur = zp.get_properties_here("tank", do=fake_run)
    assert cur["autotrim"] == "off" and cur["recordsize"] == "128K" and cur["trim_state"] == "untrimmed"
    assert zp.parse_trim_status(TRIM_STATUS_TRIMMING) == {
        "trim_state": "trimming",
        "trim_running": True,
        "trim_percent": 42.5,
        "trim_supported": True,
    }
    assert zp.parse_trim_status(TRIM_STATUS_UNSUPPORTED)["trim_supported"] is False
    assert zp.parse_trim_status("")["trim_state"] == "unknown"

    # Update properties
    upd = zp.set_properties_here(
        "tank", autotrim="on", autoexpand="on", compression="lz4", atime="on", recordsize="1M", do=fake_run
    )
    assert (
        upd["autotrim"] == "on"
        and upd["autoexpand"] == "on"
        and upd["compression"] == "lz4"
        and upd["recordsize"] == "1M"
    )

    # Start & cancel TRIM
    tr = zp.trim_pool_here("tank", action="start", do=fake_run)
    assert tr["status"] == "started" and tr["trim_running"] is True and tr["trim_percent"] == 42.5
    tc = zp.trim_pool_here("tank", action="cancel", do=fake_run)
    assert tc["status"] == "cancelled" and tc["trim_state"] == "trimmed"

    # Validation & errors
    with pytest.raises(LookupError):
        zp.get_properties_here("missing", do=fake_run)
    with pytest.raises(ValueError, match="at least one"):
        zp.set_properties_here("tank", do=fake_run)
    with pytest.raises(ValueError, match="Invalid value for autotrim"):
        zp.set_properties_here("tank", autotrim="maybe", do=fake_run)
    with pytest.raises(ValueError, match="Invalid value for recordsize"):
        zp.set_properties_here("tank", recordsize="99M", do=fake_run)
    with pytest.raises(ValueError, match="start.*cancel"):
        zp.trim_pool_here("tank", action="wipe", do=fake_run)

    # Read-only refusal
    state["readonly"] = "on"
    with pytest.raises(ValueError, match="Allow changes"):
        zp.set_properties_here("tank", autotrim="off", do=fake_run)
    with pytest.raises(ValueError, match="Allow changes"):
        zp.trim_pool_here("tank", action="start", do=fake_run)


def test_zfs_properties_host_door_and_api_routes(client, auth_headers, monkeypatch):
    from backend.hardware.pal import zfs_properties as zp
    from backend.hardware.pal.base import PlatformCapabilities, PlatformType
    from backend.services import host_door

    assert "storage.zfs_props_set" in host_door.OPERATIONS
    assert "storage.zfs_trim" in host_door.OPERATIONS
    monkeypatch.setattr(
        zp,
        "trim_pool_here",
        lambda pool_id, action="start": {"status": "started", "pool_id": pool_id, "trim_running": True},
    )
    assert host_door.OPERATIONS["storage.zfs_trim"].run(pool_id="tank", action="start")["status"] == "started"
    with pytest.raises(ValueError):
        host_door.OPERATIONS["storage.zfs_trim"].run(pool_id="-bad", action="start")

    class FakeAdapter:
        def __init__(self, observer=False):
            self._obs = observer

        def get_platform_type(self):
            return PlatformType.UNRAID if self._obs else PlatformType.GENERIC_LINUX

        def get_capabilities(self):
            return PlatformCapabilities(
                platform=self.get_platform_type(),
                is_observer_mode=self._obs,
                can_create_pools=not self._obs,
            )

    sample = {
        "pool_id": "tank",
        "read_only": False,
        "autotrim": "on",
        "autoexpand": "off",
        "compression": "zstd",
        "atime": "off",
        "recordsize": "128K",
        "trim_state": "untrimmed",
        "trim_running": False,
        "trim_percent": None,
        "trim_supported": True,
    }
    monkeypatch.setattr(zp, "get_properties", lambda pid: dict(sample))
    monkeypatch.setattr(zp, "set_properties", lambda pid, **kw: {**sample, **{k: v for k, v in kw.items() if v}})
    monkeypatch.setattr(
        zp, "trim_pool", lambda pid, action="start": {"status": "started", **sample, "trim_running": True}
    )

    # Managed host
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: FakeAdapter(observer=False))
    r_get = client.get("/api/storage/pools/tank/zfs-properties", headers=auth_headers)
    assert r_get.status_code == 200 and r_get.json()["editable"] is True

    r_put = client.put("/api/storage/pools/tank/zfs-properties", json={"recordsize": "1M"}, headers=auth_headers)
    assert r_put.status_code == 200 and r_put.json()["recordsize"] == "1M"

    r_trim = client.post("/api/storage/pools/tank/trim", json={"action": "start"}, headers=auth_headers)
    assert r_trim.status_code == 200 and r_trim.json()["trim_running"] is True

    # Error paths (404, 400, 409)
    monkeypatch.setattr(zp, "get_properties", lambda pid: (_ for _ in ()).throw(LookupError("no pool")))
    assert client.get("/api/storage/pools/tank/zfs-properties", headers=auth_headers).status_code == 404
    monkeypatch.setattr(zp, "set_properties", lambda *a, **k: (_ for _ in ()).throw(ValueError("bad val")))
    assert (
        client.put("/api/storage/pools/tank/zfs-properties", json={"autotrim": "bad"}, headers=auth_headers).status_code
        == 400
    )
    monkeypatch.setattr(zp, "set_properties", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("zfs err")))
    assert (
        client.put("/api/storage/pools/tank/zfs-properties", json={"autotrim": "on"}, headers=auth_headers).status_code
        == 409
    )
    monkeypatch.setattr(zp, "trim_pool", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("unsupported")))
    assert (
        client.post("/api/storage/pools/tank/trim", json={"action": "start"}, headers=auth_headers).status_code == 409
    )

    # Observer host: GET works with editable=False, PUT & TRIM refused with 403
    monkeypatch.setattr(zp, "get_properties", lambda pid: dict(sample))
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: FakeAdapter(observer=True))
    r_obs = client.get("/api/storage/pools/tank/zfs-properties", headers=auth_headers)
    assert r_obs.status_code == 200 and r_obs.json()["editable"] is False
    assert (
        client.put("/api/storage/pools/tank/zfs-properties", json={"autotrim": "on"}, headers=auth_headers).status_code
        == 403
    )
    assert (
        client.post("/api/storage/pools/tank/trim", json={"action": "start"}, headers=auth_headers).status_code == 403
    )
