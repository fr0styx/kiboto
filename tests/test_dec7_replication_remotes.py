"""OS10-DOOR-5: a copy comes back from another machine only as the root service knows it: a record
written with an administrator's password, its host key pinned, named by id from the web side."""

import base64
import os
import stat

import pytest

from backend.services import replication_engine as re_
from backend.services import replication_remotes as rr

KEY_A = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519" + b"A" * 32).decode()
KEY_B = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519" + b"B" * 32).decode()
JOB = {
    "id": "j1",
    "name": "Photos",
    "source_pool": "tank",
    "source_dataset": "photos",
    "target_type": "remote_ssh",
    "target_host": "backup.lan",
    "target_user": "kiboto",
    "target_port": 2222,
    "target_pool": "vault",
}


@pytest.fixture
def door_dir(tmp_path, monkeypatch):
    """The door's folder in a test folder; the machine shows KEY_A; any password but "bad" is right."""
    monkeypatch.setattr(rr, "KEY_DIR", str(tmp_path))
    monkeypatch.setattr(re_, "KEY_DIR", str(tmp_path))
    from backend.services import admin_verifiers, host_basics

    def check(user_id, password, **_kw):
        if password != "pw":
            raise PermissionError("The password is not right.")

    monkeypatch.setattr(admin_verifiers, "check_admin_here", check)
    shown = {"keys": [KEY_A], "ran": []}

    def run(cmd, timeout=20, **_kw):
        shown["ran"].append(cmd)
        if cmd[0] == "ssh-keyscan":
            return 0, "\n".join(f"[backup.lan]:2222 ssh-ed25519 {k}" for k in shown["keys"])
        if cmd[:2] == ["ssh-keygen", "-F"]:
            return 0, "# Host [backup.lan]:2222 found: line 1\n" + "\n".join(
                f"|1|hashed= ssh-ed25519 {k}" for k in shown.get("remembered", [])
            )
        return 0, ""

    monkeypatch.setattr(host_basics, "run", run)
    shown["dir"] = tmp_path
    return shown


def _save(**kw):
    args = {"host": "backup.lan", "user": "kiboto", "port": 2222, "fingerprint": "", "user_id": "u1", "password": "pw"}
    return rr.save_here(**{**args, **kw})


def test_a_record_is_written_only_with_the_administrators_password(door_dir):
    with pytest.raises(PermissionError):
        _save(password="bad")
    with pytest.raises(PermissionError):
        _save(password="")
    assert not os.path.exists(os.path.join(door_dir["dir"], "remotes.json")) and door_dir["ran"] == []

    rec = _save()
    assert rec["host"] == "backup.lan" and rec["fingerprints"] == [rr.fingerprint_of(KEY_A)]
    known = rr.known_hosts_of(rec["id"])
    with open(known, encoding="utf-8") as f:
        assert f.read() == f"[backup.lan]:2222 ssh-ed25519 {KEY_A}\n"
    assert stat.S_IMODE(os.stat(known).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.join(door_dir["dir"], "remotes.json")).st_mode) == 0o600
    assert rr.list_here() == [rec] and "known_hosts" not in rec
    assert _save()["id"] == rec["id"]  # one record per machine: saved again, its key replaced


def test_the_key_pinned_is_the_one_remembered_or_the_one_given(door_dir):
    door_dir["remembered"] = [KEY_B]  # the door's runs met the machine with another key
    (door_dir["dir"] / "known_hosts").write_text("|1|hashed= ssh-ed25519 x\n")
    with pytest.raises(ValueError, match="does not recognise"):
        _save()
    door_dir["keys"] = [KEY_A, KEY_B]
    assert _save()["fingerprints"] == [rr.fingerprint_of(KEY_B)]  # only the remembered one
    with pytest.raises(ValueError, match="not the one given"):
        _save(fingerprint=rr.fingerprint_of(base64.b64encode(b"C" * 51).decode()))
    assert _save(fingerprint=rr.fingerprint_of(KEY_A))["fingerprints"] == [rr.fingerprint_of(KEY_A)]
    with pytest.raises(ValueError):
        _save(fingerprint="SHA256:../x")
    door_dir["keys"] = []
    with pytest.raises(ValueError, match="did not answer"):
        _save()


@pytest.mark.parametrize(
    "bad", [{"host": "-oProxyCommand=x"}, {"user": "root;x"}, {"port": 0}, {"port": True}, {"host": 5}]
)
def test_a_record_names_a_machine_and_nothing_else(door_dir, bad):
    with pytest.raises(ValueError):
        _save(**bad)


def test_the_door_brings_back_from_the_records_machine_only(door_dir, monkeypatch):
    seen = {}
    monkeypatch.setattr(re_, "_door_checked", lambda job: ("adapter", re_.KEY))
    monkeypatch.setattr(
        re_, "bring_back", lambda job, snap, adapter, key, known="": seen.update(job=job, known=known) or {"path": "/x"}
    )
    for rid in ("", "nope", "0123456789ab"):
        with pytest.raises(ValueError, match="not one the root service knows"):
            re_.bring_back_here(dict(JOB), "s1", rid)
    assert seen == {}
    rec = _save()
    re_.bring_back_here(dict(JOB, target_host="evil.example", target_user="root", target_port=22), "s1", rec["id"])
    assert (seen["job"]["target_host"], seen["job"]["target_user"], seen["job"]["target_port"]) == (
        "backup.lan",
        "kiboto",
        2222,
    )
    assert seen["known"] == rr.known_hosts_of(rec["id"])
    side = re_._Side(seen["job"], re_.KEY, seen["known"])
    assert "StrictHostKeyChecking=yes" in side.ssh and f"UserKnownHostsFile={seen['known']}" in side.ssh
    assert "StrictHostKeyChecking=accept-new" not in side.ssh and side.ssh[-1] == "kiboto@backup.lan"
    os.unlink(seen["known"])  # a record whose pinned key is gone is no record
    with pytest.raises(ValueError):
        re_.bring_back_here(dict(JOB), "s1", rec["id"])


def test_a_copy_on_this_machine_needs_no_record(monkeypatch):
    seen = []
    monkeypatch.setattr(re_, "_door_checked", lambda job: ("adapter", ""))
    monkeypatch.setattr(re_, "bring_back", lambda job, snap, adapter, key, known="": seen.append(known) or {})
    re_.bring_back_here(dict(JOB, target_type="local"), "s1", "")
    assert seen == [""]


def test_forgetting_the_machines_key_drops_its_record(door_dir):
    rec = _save()
    assert re_.forget_host_here("backup.lan", 2222) is True
    assert rr.list_here() == [] and not os.path.exists(rr.known_hosts_of(rec["id"]))
    assert rr.forget_here("backup.lan", 2222) == 0


def test_the_door_knows_the_operations():
    from backend.services import host_door

    assert set(host_door.OPERATIONS["replication.bring_back"].args) == {"job", "snapshot", "remote_id"}
    assert set(host_door.OPERATIONS["replication.remotes"].args) == set()
    assert set(host_door.OPERATIONS["replication.remote_save"].args) == {
        "host",
        "user",
        "port",
        "fingerprint",
        "user_id",
        "password",
    }


@pytest.fixture
def on_os(door_dir, monkeypatch):
    from backend import door, runtime

    monkeypatch.setattr(runtime, "without_root", lambda: True)
    calls = []

    def via(op, here, **kw):  # what the door itself runs for the operation
        from backend.services import host_door

        calls.append((op, {k: v for k, v in kw.items() if k != "password"}))
        return host_door.OPERATIONS[op].run(**kw)

    monkeypatch.setattr(door, "via", via)
    return calls


def test_the_web_side_names_the_record_and_asks_for_the_password_once(on_os):
    with pytest.raises(rr.NeedsRecord) as e:
        rr.remote_id_for(dict(JOB))
    assert e.value.host == "backup.lan"
    rid = rr.remote_id_for(dict(JOB), "u1", "pw")
    assert rr.remote_id_for(dict(JOB)) == rid  # found again without a password
    assert [op for op, _ in on_os] == [
        "replication.remotes",
        "replication.remotes",
        "replication.remote_save",
        "replication.remotes",
    ]
    assert rr.remote_id_for(dict(JOB, target_type="local")) == ""


def test_the_route_asks_for_the_password_then_starts(on_os, monkeypatch, client, auth_headers):
    from backend.api import replication as api

    monkeypatch.setattr(api, "_available", lambda: None)
    eng = re_.get_replication_engine()
    monkeypatch.setattr(eng, "get_job", lambda job_id: dict(JOB) if job_id == "j1" else None)
    started = []
    monkeypatch.setattr(eng, "bring_back_async", lambda job_id, snap: started.append(snap) or {"status": "started"})
    url = "/api/storage/replication/jobs/j1/bring-back"
    r = client.post(url, json={"snapshot": "s1"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed"
    assert r.json()["text"] == {"msg_key": "srv.repl_remote_needs_password", "params": {"host": "backup.lan"}}
    r = client.post(url, json={"snapshot": "s1", "current_password": "bad"}, headers=auth_headers)
    assert r.status_code == 403 and started == []
    r = client.post(url, json={"snapshot": "s1", "current_password": "pw"}, headers=auth_headers)
    assert r.status_code == 200 and started == ["s1"]
    assert (
        client.post(
            "/api/storage/replication/jobs/zz/bring-back", json={"snapshot": "s1"}, headers=auth_headers
        ).status_code
        == 404
    )


def test_the_background_run_and_machine_restores_name_the_record(on_os, monkeypatch):
    from backend.services import vm_backup_plans

    rid = rr.remote_id_for(dict(JOB), "u1", "pw")
    got = []
    monkeypatch.setattr(
        re_, "bring_back_here", lambda job, snapshot, remote_id: got.append(remote_id) or {"path": "/p"}
    )
    vm_backup_plans.repl("replication.bring_back", dict(JOB), snapshot="s1")
    assert got == [rid] and on_os[-1] == (
        "replication.bring_back",
        {"job": dict(JOB), "snapshot": "s1", "remote_id": rid},
    )

    eng = re_.ReplicationEngine()
    monkeypatch.setattr(re_, "_finished", lambda *a, **k: None)
    eng._bring_back(dict(JOB), "s1")
    assert got == [rid, rid]


def test_a_machine_restore_asks_for_the_password_first(on_os, monkeypatch, client, auth_headers):
    from backend.api import vm_backup_plans as api
    from backend.services import vm_backup_plans as plans

    monkeypatch.setattr(api, "_available", lambda: None)
    monkeypatch.setattr(plans, "get_plan", lambda pid: {"id": pid, "name": "P"})
    monkeypatch.setattr(plans, "job_for", lambda plan, vm_id: dict(JOB))
    started = []
    monkeypatch.setattr(plans, "restore_async", lambda *a, **k: started.append(a) or {"job_id": "r1"})
    url = "/api/vms/backup-plans/0123456789ab/restore"
    body = {"vm_id": "vm1", "snapshot": "kiboto-repl-x-20261201-010203", "as_new": True, "name": "copy"}
    headers = auth_headers
    r = client.post(url, json=body, headers=headers)
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed" and started == [], r.text
    r = client.post(url, json={**body, "current_password": "pw"}, headers=headers)
    assert r.status_code == 200 and len(started) == 1
