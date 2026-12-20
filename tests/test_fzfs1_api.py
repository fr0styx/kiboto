"""Encrypted shared folders on ZFS, the API (fzfs-1): the shared routes (api/encrypted_shares.py) send a
folder on ZFS to the ZFS engine, write every action to the security log, tell refusals apart, and a
new shared folder in a ZFS pool's own folder is made as an encrypted dataset."""

import os
from types import SimpleNamespace

import pytest

from backend.api import encrypted_shares as api
from backend.errors import ApiError
from backend.services import encrypted_share_state, folder_zfs_shares, folder_zfs_state
from backend.services.encrypted_shares import EncryptedShareError

TOP = "/srv/pools/tank"
PATH = f"{TOP}/Vault"
PASSWORD = "correct horse battery"


@pytest.fixture
def engine(monkeypatch):
    calls = []

    def fake(name, answer):
        def run(*a):
            calls.append((name, a))
            if isinstance(answer, Exception):
                raise answer
            return answer

        monkeypatch.setattr(folder_zfs_shares, name, run)

    monkeypatch.setattr(folder_zfs_shares, "path_of", lambda share: PATH if share == "Vault" else "")
    monkeypatch.setattr(folder_zfs_state, "folders", lambda: {PATH: {"name": "Vault", "people": ["admin"]}})
    fake("unlock", {"name": "Vault", "unlocked": True})
    fake("lock", {"name": "Vault", "unlocked": False})
    fake("change_password", {"name": "Vault", "changed": True})
    fake("new_recovery", {"name": "Vault", "recovery_key": "ABCD-EFGH"})
    events = []
    monkeypatch.setattr(
        "backend.users_db.log_security_event", lambda event, outcome, **kw: events.append((event, outcome, kw))
    )
    return calls, fake, events


def test_each_route_goes_to_the_zfs_engine_and_is_logged(client, auth_headers, engine):
    calls, _fake, events = engine
    base = "/api/storage/shares/Vault"
    assert client.post(f"{base}/unlock", headers=auth_headers, json={"secret": "pw"}).json()["unlocked"] is True
    assert client.post(f"{base}/lock", headers=auth_headers).status_code == 200
    body = {"secret": "pw", "new_password": "a long new password"}
    assert client.post(f"{base}/encryption-password", headers=auth_headers, json=body).status_code == 200
    rk = client.post(f"{base}/recovery-key", headers=auth_headers, json={"secret": "pw"})
    assert rk.json()["recovery_key"] == "ABCD-EFGH"
    assert [c[0] for c in calls] == ["unlock", "lock", "change_password", "new_recovery"]
    assert calls[0][1] == ("Vault", "pw")
    assert [e[0] for e in events] == [
        "storage.encrypted_share_unlocked",
        "storage.encrypted_share_locked",
        "storage.encrypted_share_password",
        "storage.encrypted_share_recovery",
    ]
    assert all(e[1] == "success" and e[2]["details"] == {"share": "Vault"} for e in events)
    assert "pw" not in str(events)  # never a secret


def test_a_new_recovery_key_is_for_a_folder_on_zfs_only(client, auth_headers, engine, monkeypatch):
    calls, _fake, events = engine
    monkeypatch.setattr(encrypted_share_state, "record", lambda: {"Den": {"path": "/srv/data/Den", "people": None}})
    r = client.post("/api/storage/shares/Den/recovery-key", headers=auth_headers, json={"secret": "pw"})
    assert r.status_code == 409 and not calls
    r = client.post("/api/storage/shares/Nope/recovery-key", headers=auth_headers, json={"secret": "pw"})
    assert r.status_code == 404
    assert events[-1][:2] == ("storage.encrypted_share_recovery", "failure")


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (EncryptedShareError("wrong", "wrong_secret"), 403),
        (EncryptedShareError("Too many", "rate_limited"), 429),
        (EncryptedShareError("busy", "busy"), 409),
        (KeyError("Vault"), 404),
        (ValueError("bad name"), 400),
    ],
)
def test_refusals_are_told_apart_and_logged(client, auth_headers, engine, error, status):
    _calls, fake, events = engine
    fake("unlock", error)
    r = client.post("/api/storage/shares/Vault/unlock", headers=auth_headers, json={"secret": "pw"})
    assert r.status_code == status
    assert events[-1][:2] == ("storage.encrypted_share_unlocked", "failure")


def test_someone_not_on_the_folders_list_is_refused(engine):
    from starlette.exceptions import HTTPException

    from backend.auth import AuthenticatedPrincipal

    with pytest.raises(HTTPException) as e:
        api._may(AuthenticatedPrincipal(scopes=["files:write"], username="den"), "Vault")
    assert e.value.status_code == 403
    api._may(AuthenticatedPrincipal(scopes=["files:write"], username="ADMIN"), "Vault")  # on its list


def _req(**kw):
    base = dict(
        name="Vault",
        path="",
        security="private",
        export_nfs=True,  # NFS works on ZFS
        timemachine=False,
        encrypt=True,
        encrypt_password=PASSWORD,
        quota_gb=0,
        user_permissions={"Den": "rw", "kid": "deny"},
    )
    return SimpleNamespace(**{**base, **kw})


def test_a_new_shared_folder_on_a_zfs_pool_is_made_as_an_encrypted_dataset(monkeypatch):
    made, locked = [], []
    monkeypatch.setattr(folder_zfs_shares, "pool_for", lambda path: "tank" if os.path.dirname(path) == TOP else "")
    monkeypatch.setattr(
        folder_zfs_shares, "make", lambda *a: made.append(a) or {"path": PATH, "recovery_key": "ABCD-EFGH"}
    )
    monkeypatch.setattr(folder_zfs_shares, "states", lambda: {"Vault": {"engine": "zfs", "unlocked": True}})
    monkeypatch.setattr(folder_zfs_shares, "lock_path", lambda path: locked.append(path))
    adapter = SimpleNamespace(_default_share_folder=lambda name: f"{TOP}/{name}")
    enc = api.ready(adapter, _req(), "sam")
    assert enc == {"engine": "zfs", "name": "Vault", "path": PATH, "recovery_key": "ABCD-EFGH"}
    assert made == [("tank", "Vault", PASSWORD, ["sam", "Den"])]  # its maker and the people chosen
    out = api.finish(adapter, enc)
    assert out["recovery_key"] == "ABCD-EFGH" and out["encryption"]["engine"] == "zfs"
    api.abandon(enc)  # made, but the shared folder was not: locked again, never destroyed
    assert locked == [PATH]
    for change, error in (
        ({"timemachine": True}, "encshare_invalid"),
        ({"path": f"{TOP}/Other"}, "encshare_invalid"),  # its folder has the shared folder's name
        ({"security": "public"}, "encshare_guests"),
    ):
        with pytest.raises(ApiError) as e:
            api.ready(adapter, _req(**change), "sam")
        assert e.value.error == error
    assert len(made) == 1


def test_a_folder_deeper_in_a_zfs_pool_is_refused_and_the_door_failing_is_said(monkeypatch):
    def deeper(path):
        raise ValueError(folder_zfs_shares.NOT_TOP)

    adapter = SimpleNamespace(_default_share_folder=lambda name: f"{TOP}/x/{name}")
    monkeypatch.setattr(folder_zfs_shares, "pool_for", deeper)
    with pytest.raises(ApiError) as e:
        api.ready(adapter, _req(), "sam")
    assert e.value.status_code == 400 and "pool's own folder" in str(e.value.detail)

    def failed(*a):
        raise RuntimeError("out of space")

    monkeypatch.setattr(folder_zfs_shares, "pool_for", lambda path: "tank")
    monkeypatch.setattr(folder_zfs_shares, "make", failed)
    adapter = SimpleNamespace(_default_share_folder=lambda name: f"{TOP}/{name}")
    with pytest.raises(ApiError) as e:
        api.ready(adapter, _req(), "sam")
    assert e.value.status_code == 409 and e.value.error == "encshare_failed"


def test_the_share_list_carries_the_zfs_folders(monkeypatch):
    from backend.api import storage
    from backend.auth import AuthenticatedPrincipal

    monkeypatch.setattr(folder_zfs_shares, "states", lambda: {"Vault": {"engine": "zfs", "unlocked": False}})
    shares = [SimpleNamespace(name=n, model_dump=lambda n=n: {"name": n}) for n in ("Vault", "Plain")]
    adapter = SimpleNamespace(
        list_shares=lambda: shares,
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=True),
        get_platform_type=lambda: SimpleNamespace(value="generic_linux"),
    )
    monkeypatch.setattr(storage, "get_storage_platform", lambda: adapter)
    rows = storage.get_storage_shares(AuthenticatedPrincipal(scopes=["shares:read"]))["shares"]
    assert rows[0]["encryption"]["engine"] == "zfs" and "encryption" not in rows[1]
