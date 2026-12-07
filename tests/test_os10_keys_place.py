"""OS10-STORAGE-9: when the drive keys' shared place (STORAGE-12) does not mount at a start, every
encrypted pool stays locked as if its auto-unlock were off. That is now said: the boot unit fails,
Kiboto adds one event and sends one notification, the pools page says why, and no key is stored
while the place is away (a key stored then would be hidden again at the next start that mounts it)."""

import json

import pytest

from backend.hardware.pal import pool_encryption, pool_registry
from backend.hardware.pal.base import PlatformCapabilities, PlatformType, StoragePool
from backend.services import pools_at_boot, shared_keys


@pytest.fixture(autouse=True)
def _no_boot_id(monkeypatch):
    monkeypatch.setattr(shared_keys, "_boot_id", lambda: "boot-1")


def _boot(monkeypatch, tmp_path, missing):
    monkeypatch.setattr("backend.config.DATA_DIR", str(tmp_path))
    monkeypatch.setattr(pool_registry, "bring_back_all", lambda run: {"tank": ""})
    monkeypatch.setattr(pool_encryption, "unlock_all_at_boot", lambda: {"tank": pool_encryption.AUTO_UNLOCK_OFF})
    monkeypatch.setattr(pools_at_boot, "adopt_zfs_marks", lambda: None)
    monkeypatch.setattr("backend.services.web_user.let_into_pools", lambda: None)
    monkeypatch.setattr("backend.services.web_user.ensure_sandbox_users", lambda pools_up=True, **_kw: "ok")
    monkeypatch.setattr("backend.services.secure_boot.settle", lambda run, **_kw: None)
    monkeypatch.setattr(shared_keys, "move", lambda *a, **_kw: {"status": "done"})
    monkeypatch.setattr(shared_keys, "mount_missing", lambda *a, **_kw: missing)


def _note(tmp_path):
    return json.loads((tmp_path / "storage" / shared_keys.REFUSED_NOTE).read_text())


def test_the_boot_unit_fails_and_notes_a_keys_place_that_did_not_mount(monkeypatch, tmp_path, capsys):
    _boot(monkeypatch, tmp_path, missing=True)
    assert pools_at_boot.main() == 1
    assert "NOT mounted" in capsys.readouterr().out
    assert _note(tmp_path)["place_missing"] is True and _note(tmp_path)["refused"] == {}
    _boot(monkeypatch, tmp_path, missing=False)  # the next start mounts it: the note says nothing more
    assert pools_at_boot.main() == 0
    assert "place_missing" not in _note(tmp_path)


def test_kiboto_says_it_once_with_one_notification(monkeypatch, tmp_path):
    events, sent = [], []
    monkeypatch.setattr("backend.state.add_event", lambda *a, **kw: events.append(a))
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda *a, **kw: sent.append(kw))
    shared_keys.note_refused(str(tmp_path), {}, 10.0, place_missing=True)
    assert shared_keys.report_refused(str(tmp_path)) == []  # no pool's key was refused: none was there
    assert len(events) == 1 and events[0][0] == "error" and "did not mount" in events[0][2]
    assert events[0][3]["title_key"] == "ev.pool_not_opened_keys.title"
    assert len(sent) == 1 and sent[0]["dedup_key"] == "stored-keys-place-boot-1::keys"
    shared_keys.note_refused(str(tmp_path), {}, 40.0, place_missing=True)  # Kiboto restarted alone
    shared_keys.report_refused(str(tmp_path))
    assert len(events) == 1 and len(sent) == 1
    monkeypatch.setattr(shared_keys, "_boot_id", lambda: "boot-2")
    shared_keys.note_refused(str(tmp_path), {"tank": "x"}, 90.0, place_missing=True)
    assert shared_keys.report_refused(str(tmp_path)) == ["tank"]
    assert len(events) == 3 and len(sent) == 3  # the place, and the pool


def test_a_failing_channel_never_stops_the_start(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr("backend.state.add_event", lambda *a, **kw: None)

    def broken(*a, **kw):
        raise RuntimeError("the mail server is away")

    monkeypatch.setattr("backend.services.notifications.send_notification", broken)
    shared_keys.note_refused(str(tmp_path), {}, 2.0, place_missing=True)
    assert shared_keys.report_refused(str(tmp_path)) == []
    assert "stored keys' place" in caplog.text


# --- the pools page and the API ---------------------------------------------------------------
class _Adapter:
    def get_platform_type(self):
        return PlatformType.GENERIC_LINUX

    def get_capabilities(self):
        return PlatformCapabilities(platform=PlatformType.GENERIC_LINUX, is_observer_mode=False, can_create_pools=True)

    def is_storage_busy(self):
        return False

    def list_pools(self):
        return [
            StoragePool(id="vault", name="vault", pool_type="zfs_pool", fs_type="zfs", encrypted=True, locked=True),
            StoragePool(id="media", name="media", pool_type="single", fs_type="btrfs"),
        ]


@pytest.fixture
def api(client, auth_headers, monkeypatch):
    from backend.api import storage as st

    monkeypatch.setattr(st, "get_storage_platform", lambda: _Adapter())
    monkeypatch.setattr(st, "_check_admin_password", lambda p, pw: None)
    monkeypatch.setattr(pool_encryption, "unlock_pool", lambda pid, **kw: {"status": "unlocked", "pool_id": pid})
    monkeypatch.setattr(pool_encryption, "set_auto_unlock", lambda pid, **kw: {"pool_id": pid, **kw})
    return client, auth_headers


def test_the_pools_page_says_why_auto_unlock_is_off(api, monkeypatch):
    client, headers = api
    rows = {p["id"]: p for p in client.get("/api/storage/pools", headers=headers).json()["pools"]}
    assert "keys_unseen" not in rows["vault"]
    monkeypatch.setattr(shared_keys, "mount_missing", lambda *a, **_kw: True)
    rows = {p["id"]: p for p in client.get("/api/storage/pools", headers=headers).json()["pools"]}
    assert rows["vault"]["keys_unseen"] is True and "keys_unseen" not in rows["media"]


def test_no_key_is_stored_while_the_keys_place_is_away(api, monkeypatch):
    client, headers = api
    monkeypatch.setattr(shared_keys, "mount_missing", lambda *a, **_kw: True)
    key = "AAAA-BBBB-CCCC-DDDD-EEEE-FFFF"
    r = client.post("/api/storage/pools/vault/unlock", json={"recovery_key": key, "remember": True}, headers=headers)
    assert r.status_code == 409 and "Restart the machine" in r.json()["detail"]
    r = client.post("/api/storage/pools/vault/unlock", json={"recovery_key": key}, headers=headers)
    assert r.status_code == 200  # unlocked by hand, nothing stored
    body = {"enabled": True, "current_password": "pw", "recovery_key": key}
    assert client.put("/api/storage/pools/vault/auto-unlock", json=body, headers=headers).status_code == 409
    body["enabled"] = False  # turning it off stores nothing
    assert client.put("/api/storage/pools/vault/auto-unlock", json=body, headers=headers).status_code == 200
    monkeypatch.setattr(shared_keys, "mount_missing", lambda *a, **_kw: False)
    body["enabled"] = True
    assert client.put("/api/storage/pools/vault/auto-unlock", json=body, headers=headers).status_code == 200
