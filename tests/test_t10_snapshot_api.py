"""A snapshot that was not made, taken or deleted is an error answer (409) with the reason in
"detail", never a 200 carrying {"status": "error"} or {"ok": false}."""

from __future__ import annotations

import types

from backend.api import snapshots as snapshots_api
from backend.services import snapshot_service

REFUSED = "homes.sam is a folder, not a ZFS dataset of its own; it can't be snapshotted alone."


class Storage:
    def __init__(self, made, deleted=None):
        self.made, self.deleted, self.asked = made, deleted or {"status": "deleted"}, []

    def get_capabilities(self):
        return types.SimpleNamespace(is_observer_mode=False)

    def create_snapshot(self, **kw):
        self.asked.append(kw)
        return self.made

    def delete_snapshot(self, **kw):
        self.asked.append(kw)
        return self.deleted


def _storage(monkeypatch, storage):
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda *a, **k: storage)
    return storage


def test_a_snapshot_the_storage_refused_is_a_409_with_the_reason(client, auth_headers, monkeypatch):
    _storage(monkeypatch, Storage({"status": "error", "code": 1, "output": REFUSED}))
    body = {"subvolume": "homes.sam", "snapshot_name": "s1", "readonly": True}
    r = client.post("/api/storage/pools/default/snapshots", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == REFUSED
    _storage(monkeypatch, Storage({"status": "error", "code": 127, "output": ""}))
    r = client.post("/api/storage/pools/default/snapshots", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == "The snapshot could not be made."


def test_a_snapshot_made_is_still_answered_as_before(client, auth_headers, monkeypatch):
    _storage(monkeypatch, Storage({"status": "created", "code": 0, "snapshot": "/mnt/x/@snapshots/s1"}))
    body = {"subvolume": "photos", "snapshot_name": "s1", "readonly": True}
    r = client.post("/api/storage/pools/default/snapshots", json=body, headers=auth_headers)
    assert r.status_code == 200 and r.json()["status"] == "created" and r.json()["code"] == 0


def test_a_break_glass_delete_that_did_not_delete_is_a_409(client, auth_headers, monkeypatch):
    missing = {"status": "error", "message": "Snapshot s1 not found at /mnt/x", "code": 1}
    storage = _storage(monkeypatch, Storage({}, deleted=missing))
    body = {"snapshot_name": "s1", "reason": "The lock was set by mistake on a test copy"}
    r = client.post("/api/storage/pools/default/snapshots/break-glass-delete", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == "Snapshot s1 not found at /mnt/x"
    assert storage.asked[-1]["break_glass"] is True
    storage.deleted = {"status": "error"}
    r = client.post("/api/storage/pools/default/snapshots/break-glass-delete", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == "The snapshot could not be deleted."
    storage.deleted = {"status": "deleted", "snapshot": "s1"}
    r = client.post("/api/storage/pools/default/snapshots/break-glass-delete", json=body, headers=auth_headers)
    assert r.status_code == 200 and r.json()["status"] == "deleted"


def test_snapshot_now_that_was_not_taken_is_a_409_with_the_reason(client, auth_headers, monkeypatch):
    answer = {"share": "homes", "name": "", "ok": False, "taken": [], "detail": f"sam: {REFUSED}"}
    monkeypatch.setattr(snapshot_service, "take", lambda share, *a, **_kw: answer)
    r = client.post("/api/snapshots/schedules/homes/run", headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == f"sam: {REFUSED}"
    monkeypatch.setattr(snapshot_service, "take", lambda share, *a, **_kw: {"share": share, "ok": False})
    r = client.post("/api/snapshots/schedules/photos/run", headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == "The snapshot was not taken."


def test_snapshot_now_that_was_taken_answers_as_before(client, auth_headers, monkeypatch):
    taken = {"share": "photos", "name": "photos@auto-1", "ok": True, "pruned": [], "detail": ""}
    monkeypatch.setattr(snapshots_api.snaps, "take", lambda share, *a, **_kw: taken)
    r = client.post("/api/snapshots/schedules/photos/run", headers=auth_headers)
    assert r.status_code == 200 and r.json() == taken


def test_snapshot_now_on_the_private_folders_that_took_none_is_a_409(client, auth_headers, monkeypatch):
    none = {"share": "homes", "name": "", "ok": True, "taken": [], "detail": ""}
    monkeypatch.setattr(snapshot_service, "take", lambda share, *a, **_kw: none)
    noted = []
    monkeypatch.setattr(snapshot_service, "_note_result", lambda share, res, *a, **_kw: noted.append(res))
    r = client.post("/api/snapshots/schedules/homes/run", headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == snapshot_service.NONE_OF_THE_HOMES
    assert noted[-1]["ok"] is False  # the schedule's row says so too, not "ok"
    some = {**none, "taken": ["sam"]}
    monkeypatch.setattr(snapshot_service, "take", lambda share, *a, **_kw: some)
    r = client.post("/api/snapshots/schedules/homes/run", headers=auth_headers)
    assert r.status_code == 200 and r.json()["taken"] == ["sam"]
