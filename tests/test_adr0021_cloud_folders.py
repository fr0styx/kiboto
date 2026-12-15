"""ADR 0021: cloud accounts and other servers as folders. Who may open which remote (shared and
personal), the guards that keep a hung mount from hanging anything, mounting on open and letting go
when idle, copies by rclone, deletes into the provider's bin, NFS through the door, and looking for
computers on the home network."""

import asyncio
import json
import os
import pathlib
import socket
import struct
import subprocess
import sys
import types

import pytest
from fastapi import HTTPException

import backend.config as config
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import (
    cloud_folders,
    mdns_responder,
    net_discover,
    nfs_client,
    remote_guard,
    remote_meta,
    remote_mounts,
    remote_search,
    remote_transfer,
)


@pytest.fixture()
def place(tmp_path, monkeypatch):
    """Kiboto's data folder, rclone's settings and /mnt/remotes, all in a folder of the test's own."""
    data = tmp_path / "data"
    remotes = tmp_path / "remotes"
    (data / "rclone").mkdir(parents=True)
    remotes.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "REMOTES_PATH", str(remotes))
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(data / "rclone" / "rclone.conf"))
    monkeypatch.setattr("backend.services.people_groups.list_groups", lambda: {"family": ["bea"]})
    # every name has an account whose id is the name itself (own settings files are named by id)
    monkeypatch.setattr(remote_meta, "account_id", lambda owner: remote_meta.check_user(owner))
    monkeypatch.setattr(remote_meta, "_accounts", lambda: {})
    remote_mounts._opened.clear()
    remote_guard._errors.clear()
    remote_guard._used.clear()
    yield types.SimpleNamespace(data=data, remotes=remotes, conf=data / "rclone" / "rclone.conf", root=str(remotes))
    remote_mounts._opened.clear()
    remote_guard._errors.clear()
    remote_guard._used.clear()


def conf(path, sections):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"[{n}]\n" + "".join(f"{k} = {v}\n" for k, v in kv.items()) for n, kv in sections.items()))


def person(name, role="share_user"):
    scopes = {"guest": ["shares:read"], "kid": ["shares:read", "shares:user_write"]}.get(
        role, ["shares:read", "shares:user_write"]
    )
    return AuthenticatedPrincipal(username=name, role_id=role, scopes=scopes, is_admin=False)


def admin():
    return AuthenticatedPrincipal(username="root", role_id="superadmin", scopes=["*"], is_admin=True)


def share(place, name="family", users=None, groups=None, default="none", **more):
    remote_meta.change(
        lambda d: d["remotes"].update(
            {name: {"access": {"users": users or {}, "groups": groups or {}, "default": default}, **more}}
        )
    )


# --- who may open which remote ----------------------------------------------------------------------


def test_a_shared_remote_is_granted_to_its_people_and_groups(place):
    share(place, users={"alex": "write"}, groups={"family": "read"})
    root = place.root
    assert (os.path.join(root, "family"), "write") in remote_meta.grants("alex", "share_user")
    assert (os.path.join(root, "family"), "read") in remote_meta.grants("bea", "share_user")  # by her group
    assert (os.path.join(root, "family"), "none") in remote_meta.grants("carl", "share_user")
    assert (os.path.join(root, "family"), "read") in remote_meta.grants("alex", "guest")  # guests read at most


def test_a_remote_without_a_record_stays_for_admins_only(place):
    conf(place.conf, {"gdrive": {"type": "drive"}})
    assert remote_meta.grants("alex", "share_user") == []
    assert [e["name"] for e in cloud_folders.visible("alex", "share_user", False, set())] == []
    assert [e["name"] for e in cloud_folders.visible("root", "superadmin", True, set())] == ["gdrive"]


def test_own_accounts_belong_to_their_owner_and_kids_need_an_admin(place):
    conf(place.data / "rclone" / "people" / "sam.conf", {"mine": {"type": "drive"}})
    conf(place.data / "rclone" / "people" / "alex.conf", {"box1": {"type": "box"}})
    mine = remote_meta.personal_path("alex", "box1")
    assert (mine, "write") in remote_meta.grants("alex", "share_user")
    assert not any(p == mine for p, _ in remote_meta.grants("bea", "share_user"))
    assert remote_meta.grants("sam", "kid") == []  # off for each kid (F11)
    remote_meta.change(lambda d: d.update(kids_allowed=["sam"]))
    assert (remote_meta.personal_path("sam", "mine"), "write") in remote_meta.grants("sam", "kid")
    assert not remote_meta.may_connect_own("gus", "guest")
    assert remote_meta.others_personal(mine, "bea") and not remote_meta.others_personal(mine, "alex")
    assert not remote_meta.others_personal(os.path.join(place.root, "family", "x"), "bea")


def test_grants_for_carries_the_remote_grants(place, monkeypatch):
    from backend.services import share_access

    share(place, users={"alex": "read"})
    monkeypatch.setattr(share_access, "_user", lambda u: {"role_id": "share_user", "home_directory": "/tmp/h"})
    monkeypatch.setattr(share_access, "known_shares", lambda: [])
    assert (os.path.join(place.root, "family"), "read") in share_access.grants_for("alex")


def test_not_even_an_admin_opens_another_persons_own_account(place):
    from backend.services.path_access import check_user_path_access

    theirs = remote_meta.personal_path("alex", "box1") + "/doc.txt"
    with pytest.raises(HTTPException) as e:
        check_user_path_access(theirs, admin())
    assert e.value.status_code == 403
    check_user_path_access(os.path.join(place.root, "family", "a.txt"), admin())  # shared ones: as before


def test_admins_listing_never_shows_others_accounts(place, monkeypatch):
    from backend.api.files import browse

    people = place.remotes / "people"
    (people / "alex").mkdir(parents=True)
    (people / "root").mkdir()
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [place.root])
    got = browse._handle_browse_logic(str(people), False, admin())
    assert [e["name"] for e in got["dirs"] if e["name"] != ".."] == ["root"]
    top = browse._handle_browse_logic(place.root, False, admin())
    assert "people" not in [e["name"] for e in top["dirs"]]


# --- the guards ------------------------------------------------------------------------------------


def test_is_remote_reads_the_words_only(place):
    assert remote_guard.is_remote(place.root + "/gdrive/a.txt")
    assert not remote_guard.is_remote(place.root) and remote_guard.under_remotes(place.root)
    assert not remote_guard.is_remote(place.root + "/../user/x")
    assert remote_guard.split(place.root + "/gdrive/a/b.txt") == ("", "gdrive", "a/b.txt")
    assert remote_guard.split(place.root + "/people/Alex/box1/x") == ("alex", "box1", "x")
    assert remote_guard.split(place.root + "/people/alex") is None


def test_where_deletes_go(place):
    conf(
        place.conf,
        {
            "g": {"type": "drive"},
            "gnobin": {"type": "drive", "use_trash": "false"},
            "od": {"type": "onedrive", "hard_delete": "true"},
            "safe": {"type": "crypt", "remote": "g:vault"},
            "dav": {"type": "webdav"},
        },
    )
    bins = {n: remote_guard.describe(f"{place.root}/{n}/x")["bin"] for n in ("g", "gnobin", "od", "safe", "dav")}
    assert bins == {"g": "provider", "gnobin": "none", "od": "none", "safe": "provider", "dav": "none"}
    assert remote_guard.describe(f"{place.root}/g/x")["provider"] == "Google Drive"
    assert remote_guard.describe(f"{place.root}/safe")["crypt"] is True
    remote_meta.change(lambda d: d["servers"].update({"nas2": {"kind": "nfs", "server": "10.0.0.2", "export": "/x"}}))
    assert remote_guard.describe(f"{place.root}/nas2/a")["kind"] == "nfs"
    assert remote_guard.describe("/mnt/user/x") is None


def test_rclone_reaches_a_remote_from_where_its_mount_starts(place):
    conf(place.conf, {"g": {"type": "drive"}})
    share(place, name="g", remote_path="Photos")
    assert remote_guard.rclone_spec(f"{place.root}/g/2024/a.jpg") == ("g:Photos/2024/a.jpg", str(place.conf))
    conf(place.data / "rclone" / "people" / "alex.conf", {"box1": {"type": "box"}})
    spec = remote_guard.rclone_spec(f"{place.root}/people/alex/box1/doc")
    assert spec == ("box1:doc", str(place.data / "rclone" / "people" / "alex.conf"))
    remote_meta.change(lambda d: d["servers"].update({"nas2": {"kind": "nfs"}}))
    assert remote_guard.rclone_spec(f"{place.root}/nas2/a") is None


def test_the_first_byte_has_a_time_limit(place, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("hi")
    assert remote_guard.reachable(str(f))

    def hangs(*a, **k):
        raise subprocess.TimeoutExpired(a[0], k.get("timeout"))

    assert not remote_guard.reachable(str(f), run=hangs)
    remote_guard.require_reachable("/mnt/user/local.txt")  # a local path is not looked at
    gone = f"{place.root}/g/missing.txt"
    with pytest.raises(ApiError) as e:
        remote_guard.require_reachable(gone, timeout=5)
    assert e.value.status_code == 504 and e.value.error == "cloud_unreachable"
    assert remote_mounts.state_of("", "g", True) == "unreachable"


def test_two_thumbnails_at_a_time_per_remote(place):
    path = f"{place.root}/g/a.jpg"
    with remote_guard.slot(path), remote_guard.slot(path):
        with pytest.raises(remote_guard.RemoteBusy):
            with remote_guard.slot(path, wait=0.01):
                pass
        with remote_guard.slot("/mnt/user/a.jpg"):
            pass  # local pictures are never limited


def test_folder_sizes_never_walk_a_remote(place):
    from backend.api.files import details

    assert details._one_size(f"{place.root}/g/big", admin()) == {"bytes": None, "items": None, "state": "too_big"}


def test_the_thumbnail_pass_skips_remotes(place):
    from backend.api.files import preview
    from backend.services import thumb_prefetch

    (place.remotes / "g").mkdir()
    (place.remotes / "g" / "a.jpg").write_bytes(b"x")
    assert thumb_prefetch.folder_media(str(place.remotes / "g")) == []
    assert preview._queue_folder(str(place.remotes / "g")) == 0


def test_search_everywhere_leaves_remotes_out_and_says_so(place, monkeypatch, tmp_path):
    from backend.api.files import search

    local = tmp_path / "share"
    local.mkdir()
    (local / "holiday.jpg").write_text("x")
    (place.remotes / "g").mkdir()
    (place.remotes / "g" / "holiday2.jpg").write_text("x")
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(local), place.root])
    monkeypatch.setattr(search, "_asleep", lambda root: False)
    asked = []  # everywhere is answered by the index only (filesui-a); a cloud is never asked

    def index(root, query, recursive, principal):
        asked.append(root)
        return [{"name": "holiday.jpg", "path": f"{root}/holiday.jpg", "is_dir": False}] if root == str(local) else []

    monkeypatch.setattr(search, "_index_hits", index)
    search._SEARCH_CACHE.clear()
    got = asyncio.run(
        search.fs_search(size_min=None, size_max=None, q="holiday", scope="everywhere", principal=admin())
    )
    assert [r["name"] for r in got["results"]] == ["holiday.jpg"] and got["cloud_skipped"] is True
    assert str(place.remotes / "g") not in asked


def test_search_inside_a_remote_asks_rclone(place, monkeypatch):
    from backend.api.files import search

    conf(place.conf, {"g": {"type": "drive"}})
    out = [
        {
            "Name": "Holiday.jpg",
            "Path": "2024/Holiday.jpg",
            "Size": 5,
            "IsDir": False,
            "ModTime": "2024-05-01T10:00:00Z",
        }
    ]
    seen = {}

    def fake(cmd, **k):
        seen["cmd"] = cmd
        return types.SimpleNamespace(returncode=0, stdout=json.dumps(out + [{"Name": "other", "Path": "other"}]))

    monkeypatch.setattr(remote_search.subprocess, "run", fake)
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [place.root])
    search._SEARCH_CACHE.clear()
    got = asyncio.run(
        search.fs_search(size_min=None, size_max=None, q="holi[", path=f"{place.root}/g", principal=admin())
    )
    assert seen["cmd"][-1] == "g:" and "*holi\\[*" in seen["cmd"]
    search._SEARCH_CACHE.clear()
    got = asyncio.run(
        search.fs_search(size_min=None, size_max=None, q="holiday", path=f"{place.root}/g", principal=admin())
    )
    assert got["results"][0]["path"] == f"{place.root}/g/2024/Holiday.jpg" and got["results"][0]["mtime"] > 0


def test_a_remote_search_that_runs_out_of_time_is_partial(place):
    def slow(cmd, **k):
        raise subprocess.TimeoutExpired(cmd, 20, output=b"[")

    assert remote_search.search(f"{place.root}/g", "x", True, run=slow) == ([], "capped")
    failed = remote_search.search(
        f"{place.root}/g", "x", True, run=lambda c, **k: types.SimpleNamespace(returncode=1, stdout="")
    )
    assert failed == ([], "remote")


def test_kib_never_watches_a_cloud_folder(place):
    from backend.api import media

    with pytest.raises(HTTPException):
        media._not_a_cloud(f"{place.root}/g", "watched_paths")
    media._not_a_cloud(f"{place.root}/g", "excluded_paths")  # leaving one out is fine


# --- mounting on open, letting go when idle, back after a restart ----------------------------------


class FakeEngine:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def mount_remote(self, name, remote_path="", vfs_cache="writes", read_only=False):
        self.calls.append(("mount", name, remote_path, read_only))
        if self.fail:
            raise RuntimeError("no network")
        return {"status": "mounted"}

    def unmount_remote(self, name):
        self.calls.append(("unmount", name))
        return {"status": "unmounted"}


def test_open_mounts_and_idle_lets_go(place, monkeypatch):
    eng = FakeEngine()
    monkeypatch.setattr(remote_mounts, "engine_for", lambda owner: eng)
    share(place, name="g", remote_path="Docs", read_only=True)
    res = remote_mounts.open_remote("", "g")
    assert res == {"status": "mounted", "path": f"{place.root}/g"} and eng.calls[0] == ("mount", "g", "Docs", True)
    assert remote_meta.load()["mounted"] == ["g"]
    now = remote_guard.last_used("", "g")
    assert remote_mounts.idle_ones(now + 60) == []
    assert remote_mounts.sweep(now + 16 * 60) == ["g"]
    assert eng.calls[-1] == ("unmount", "g") and remote_meta.load()["mounted"] == []


def test_a_failed_open_shows_cant_reach_it(place, monkeypatch):
    monkeypatch.setattr(remote_mounts, "engine_for", lambda owner: FakeEngine(fail=True))
    with pytest.raises(RuntimeError):
        remote_mounts.open_remote("alex", "box1")
    assert remote_mounts.state_of("alex", "box1", False) == "unreachable"
    assert "no network" in remote_mounts.last_error("alex", "box1")
    assert remote_meta.load()["mounted"] == []  # personal accounts never come back by themselves


def test_after_a_restart_shared_remotes_come_back(place, monkeypatch):
    eng = FakeEngine()
    monkeypatch.setattr(remote_mounts, "engine_for", lambda owner: eng)
    share(place, name="kept1")
    share(place, name="off", auto_mount=False)
    remote_mounts.remember_kept("kept1", True, "Media")
    remote_meta.change(lambda d: d.update(mounted=sorted({*d["mounted"], "off", "opened"})))
    assert remote_mounts.mount_at_start() == ["kept1", "opened"]
    assert ("mount", "kept1", "Media", False) in eng.calls
    assert ("", "kept1") not in remote_mounts._opened and ("", "opened") in remote_mounts._opened
    remote_mounts.remember_kept("kept1", False)
    assert "kept1" not in remote_meta.load()["kept"]


def test_the_sidebar_lists_what_each_person_may_open(place):
    conf(place.conf, {"g": {"type": "drive"}, "dav": {"type": "webdav"}})
    share(place, name="g", groups={"family": "read"})
    conf(place.data / "rclone" / "people" / "bea.conf", {"mine": {"type": "onedrive"}})
    got = cloud_folders.sidebar(person("bea"), [], False)
    assert [(e["owner"], e["name"], e["level"], e["state"]) for e in got] == [
        ("", "g", "read", "on_open"),
        ("bea", "mine", "write", "on_open"),
    ]
    listed = [{"name": "ud-share", "path": f"{place.root}/ud-share", "is_mounted": True}]
    names = [e["name"] for e in cloud_folders.sidebar(admin(), listed, True)]
    assert names == ["dav", "g", "ud-share"]  # an admin sees no one's own accounts


# --- copies by rclone ------------------------------------------------------------------------------


class Proc:
    def __init__(self, lines, code=0):
        self.stdout = types.SimpleNamespace(readline=iter([*lines, ""]).__next__)
        self.returncode = code
        self.killed = False

    def wait(self):
        return self.returncode

    def kill(self):
        self.killed = True


class Progress:
    def __init__(self):
        self.bytes = 0
        self.files = 0

    def checkpoint(self):
        pass

    def current(self, p):
        pass

    def add_bytes(self, n):
        self.bytes += n

    def file_done(self):
        self.files += 1


def test_which_transfers_rclone_does(place):
    conf(place.conf, {"g": {"type": "drive"}})
    conf(place.data / "rclone" / "people" / "alex.conf", {"box1": {"type": "box"}})
    remote_meta.change(lambda d: d["servers"].update({"nas2": {"kind": "nfs"}}))
    g, mine, nfs = f"{place.root}/g", f"{place.root}/people/alex/box1", f"{place.root}/nas2"
    assert remote_transfer.applies(["/mnt/user/a.txt"], g)
    assert remote_transfer.applies([f"{g}/a.txt"], "/mnt/user")
    assert not remote_transfer.applies(["/mnt/user/a.txt"], "/mnt/user/b")
    assert not remote_transfer.applies([f"{nfs}/a"], "/mnt/user")  # a kernel mount: copied as before
    assert not remote_transfer.applies([f"{mine}/a"], g)  # two settings files: through the mounts


def test_a_copy_to_the_cloud_runs_rclone_with_the_answers(place, tmp_path):
    conf(place.conf, {"g": {"type": "drive"}})
    src = tmp_path / "report.pdf"
    src.write_text("x")
    asked = []

    def run(cmd, **k):  # what is in the cloud already: report.pdf and report (1).pdf
        asked.append(cmd[-1])
        there = cmd[-1] in ("g:Docs/report.pdf", "g:Docs/report (1).pdf")
        return types.SimpleNamespace(returncode=0 if there else 3, stdout="{}")

    started = []

    def popen(cmd, **k):
        started.append(cmd)
        return Proc([json.dumps({"stats": {"bytes": 10, "transfers": 1}}), "not json"])

    prog = Progress()
    res = remote_transfer.transfer([str(src)], f"{place.root}/g/Docs", "copy", "keep_both", prog, run=run, popen=popen)
    assert res["transferred"] == 1 and not res["errors"]
    assert started[0][1] == "copyto" and started[0][-2:] == [str(src), "g:Docs/report (2).pdf"]
    assert prog.bytes == 10 and prog.files == 1
    skipped = remote_transfer.transfer([str(src)], f"{place.root}/g/Docs", "copy", "skip", prog, run=run, popen=popen)
    assert skipped["skipped"] == 1 and len(started) == 1


def test_a_move_down_from_the_cloud_moves_and_reports_failures(place, tmp_path):
    conf(place.conf, {"g": {"type": "drive"}})

    def run(cmd, **k):
        return types.SimpleNamespace(
            returncode=3 if "lsjson" in cmd and cmd[-1].startswith("/") else 0, stdout='{"IsDir": true}'
        )

    started = []

    def popen(cmd, **k):
        started.append(cmd)
        return Proc([], code=1)

    res = remote_transfer.transfer(
        [f"{place.root}/g/Photos"], str(tmp_path / "in"), "move", "merge", Progress(), run=run, popen=popen
    )
    assert started[0][1] == "move" and "--delete-empty-src-dirs" in started[0]
    assert res["status"] == "partial" and "code 1" in res["errors"][0]["error"]


def test_a_cancelled_cloud_copy_stops_rclone(place):
    from backend.services.fs_transfer import TransferCancelled

    class Cancel(Progress):
        def checkpoint(self):
            raise TransferCancelled()

    proc = Proc([json.dumps({"stats": {}})])
    with pytest.raises(TransferCancelled):
        remote_transfer.run_one("copyto", "/mnt/user/a", f"{place.root}/g/a", "", Cancel(), popen=lambda c, **k: proc)
    assert proc.killed


def test_execute_transfer_hands_cloud_ends_to_rclone(place, monkeypatch):
    from backend.services import fs_transfer

    conf(place.conf, {"g": {"type": "drive"}})
    seen = {}
    monkeypatch.setattr(remote_transfer, "transfer", lambda *a, **k: seen.setdefault("args", a) and {"status": "ok"})
    assert fs_transfer.execute_transfer(["/mnt/user/a"], f"{place.root}/g") == {"status": "ok"}
    assert seen["args"][2] == "copy"


# --- deletes and the encrypted-folder question ----------------------------------------------------


def test_a_delete_in_a_cloud_folder_goes_to_the_providers_bin(place, monkeypatch):
    from backend.api.files import operations

    conf(place.conf, {"g": {"type": "drive"}})
    (place.remotes / "g").mkdir()
    f = place.remotes / "g" / "old.txt"
    f.write_text("x")
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [place.root])
    monkeypatch.setattr(operations, "record_activity", lambda *a, **k: None)
    res = asyncio.run(operations.delete_item(operations.DeleteRequest(path=str(f)), admin()))
    assert res["bin"] == "provider" and res["provider"] == "Google Drive" and not f.exists()
    with pytest.raises(HTTPException):  # the remote itself is disconnected in Storage
        asyncio.run(operations.delete_item(operations.DeleteRequest(path=str(place.remotes / "g")), admin()))


def test_a_delete_that_hangs_says_so(place):
    def hangs(*a, **k):
        raise subprocess.TimeoutExpired(a[0], 1)

    with pytest.raises(RuntimeError):
        remote_guard.delete(f"{place.root}/g/x", run=hangs)
    with pytest.raises(RuntimeError, match="nope"):
        remote_guard.delete(f"{place.root}/g/x", run=lambda *a, **k: types.SimpleNamespace(returncode=1, stderr="nope"))


def test_files_leaving_an_encrypted_folder_ask_first(place, monkeypatch):
    from backend.api.files import operations
    from backend.services import encrypted_index

    conf(place.conf, {"g": {"type": "drive"}, "safe": {"type": "crypt", "remote": "g:v"}})
    monkeypatch.setattr(encrypted_index, "grant_paths", lambda: {"/mnt/enc/plain/tax": "family"})
    with pytest.raises(ApiError) as e:
        operations.ask_before_leaving_encryption(["/mnt/enc/plain/tax/2024.pdf"], f"{place.root}/g", False)
    assert e.value.status_code == 409 and e.value.error == "leaves_encryption" and "Google Drive" in e.value.detail
    operations.ask_before_leaving_encryption(["/mnt/enc/plain/tax/2024.pdf"], f"{place.root}/g", True)
    operations.ask_before_leaving_encryption(["/mnt/enc/plain/tax/2024.pdf"], f"{place.root}/safe", False)
    operations.ask_before_leaving_encryption(["/mnt/user/a.pdf"], f"{place.root}/g", False)


# --- NFS through the door -------------------------------------------------------------------------


def test_only_home_network_servers_and_plain_paths(place):
    assert nfs_client.check_server("192.168.1.20") == "192.168.1.20"
    assert nfs_client.check_server("fe80::1") == "fe80::1"
    for bad in ("8.8.8.8", "127.0.0.1", "-o", "a b", ""):
        with pytest.raises(ValueError):
            nfs_client.check_server(bad, resolve=lambda *a, **k: [(0, 0, 0, "", ("8.8.8.8", 0))])
    assert nfs_client.check_server("nas.local", resolve=lambda *a, **k: [(0, 0, 0, "", ("10.0.0.9", 0))])
    with pytest.raises(ValueError):
        nfs_client.check_server(
            "evil.example", resolve=lambda *a, **k: [(0, 0, 0, "", ("10.0.0.9", 0)), (0, 0, 0, "", ("1.2.3.4", 0))]
        )
    assert nfs_client.check_export("/srv/photos") == "/srv/photos"
    for bad in ("srv", "/a,b", "/a/../b", "/a b", "/x:y"):
        with pytest.raises(ValueError):
            nfs_client.check_export(bad)
    with pytest.raises(ValueError):
        nfs_client.check_name("people")


def test_the_mount_tries_nfs_4_2_then_3(place, monkeypatch):
    calls = []

    def run(cmd, **k):
        calls.append(cmd)
        return types.SimpleNamespace(returncode=0 if "vers=3" in cmd[4] else 32, stderr="no 4")

    monkeypatch.setattr(nfs_client, "is_mounted", lambda name: False)
    res = nfs_client.mount_here("nas2", "192.168.1.20", "/srv/photos", True, run=run)
    assert res["version"] == "3" and len(calls) == 2
    assert calls[0][4] == "soft,timeo=50,retrans=2,nosuid,nodev,noexec,vers=4.2,ro"
    assert calls[1][-2:] == ["192.168.1.20:/srv/photos", f"{place.root}/nas2"]
    failing = lambda cmd, **k: types.SimpleNamespace(returncode=32, stderr="refused")  # noqa: E731
    with pytest.raises(RuntimeError, match="refused"):
        nfs_client.mount_here("nas3", "192.168.1.20", "/srv", False, run=failing)
    assert not (place.remotes / "nas3").exists()


def test_letting_go_of_an_nfs_mount_is_lazy(place, monkeypatch, tmp_path):
    (place.remotes / "nas2").mkdir()
    mounts = tmp_path / "mounts"
    mounts.write_text(f"10.0.0.2:/srv {place.root}/nas2 nfs4 rw 0 0\n")
    assert nfs_client.is_mounted("nas2", str(mounts))
    monkeypatch.setattr(nfs_client, "is_mounted", lambda name: True)
    calls = []
    res = nfs_client.unmount_here("nas2", run=lambda cmd, **k: calls.append(cmd) or types.SimpleNamespace(returncode=0))
    assert calls[0][:2] == ["umount", "-l"] and res["status"] == "unmounted" and not (place.remotes / "nas2").exists()


def test_nfs_needs_kiboto_os(place, monkeypatch):
    monkeypatch.setattr("backend.runtime.managed_host", lambda: False)
    with pytest.raises(ValueError, match="Kiboto OS"):
        nfs_client.mount("nas2", "10.0.0.2", "/srv")


def test_what_a_machine_shares(place):
    out = types.SimpleNamespace(returncode=0, stdout="/srv/photos 192.168.1.0/24\n/srv/music *\nnot-a-path x\n")
    assert nfs_client.exports("192.168.1.20", run=lambda *a, **k: out) == ["/srv/music", "/srv/photos"]

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("showmount", 8)

    assert nfs_client.exports("192.168.1.20", run=slow) == []


def test_the_door_takes_the_new_operations(place, monkeypatch):
    from backend.services import host_door, rclone_engine

    for op, args in (
        (
            "cloud.mount_person",
            {
                "owner": "alex",
                "user_id": "alex",
                "name": "box1",
                "remote_path": "",
                "vfs_cache": "writes",
                "read_only": False,
            },
        ),
        ("cloud.unmount_person", {"owner": "alex", "user_id": "alex", "name": "box1"}),
        ("remote.nfs_mount", {"name": "nas2", "server": "10.0.0.2", "export": "/srv", "read_only": False}),
        ("remote.nfs_unmount", {"name": "nas2"}),
    ):
        host_door._checked({"op": op, "args": args})
    with pytest.raises(ValueError):
        host_door._checked({"op": "remote.nfs_mount", "args": {"name": "nas2"}})
    seen = []
    monkeypatch.setattr(
        rclone_engine.RcloneEngine,
        "mount_remote",
        lambda self, *a: seen.append((self.owner, a)) or {"status": "mounted"},
    )
    assert host_door.OPERATIONS["cloud.mount_person"].run(
        owner="alex", user_id="alex", name="box1", remote_path="", vfs_cache="writes", read_only=False
    ) == {"status": "mounted"}
    assert seen == [("alex", ("box1", "", "writes", False))]
    with pytest.raises(ValueError):
        host_door.OPERATIONS["cloud.mount_person"].run(
            owner="../x", user_id="alex", name="box1", remote_path="", vfs_cache="writes", read_only=False
        )
    conf(place.conf, {"nas2": {"type": "drive"}})
    with pytest.raises(ValueError, match="cloud drive"):
        host_door.OPERATIONS["remote.nfs_mount"].run(name="nas2", server="10.0.0.2", export="/srv", read_only=False)


def test_a_persons_engine_keeps_to_their_own_settings_and_folder(place, monkeypatch):
    from backend.services import rclone_engine

    eng = rclone_engine.RcloneEngine("Alex")
    assert eng.owner == "alex" and eng.config_file.endswith(os.path.join("people", "alex.conf"))
    assert eng.remotes_dir == os.path.join(place.root, "people", "alex")
    assert rclone_engine.mount_unit("box1", "alex") == "kiboto-cloud-p-alex-box1.service"
    with pytest.raises(ValueError, match="people"):
        rclone_engine.RcloneEngine().create_remote("people", "drive", {})
    calls = []
    monkeypatch.setattr(rclone_engine, "_through_door", lambda: True)
    monkeypatch.setattr("backend.door.call", lambda op, **k: calls.append((op, k)) or {"status": "mounted"})
    eng.mount_remote("box1")
    eng.unmount_remote("box1")
    assert calls[0][0] == "cloud.mount_person" and calls[0][1]["owner"] == "alex"
    assert calls[0][1]["user_id"] == "alex"  # the door is handed the id; it never reads the accounts
    assert calls[1] == ("cloud.unmount_person", {"owner": "alex", "user_id": "alex", "name": "box1"})


# --- looking for computers on the home network ---------------------------------------------------


def answer(services, host="nas", ip="192.168.1.20"):
    recs = b""
    count = 0
    for svc in services:
        inst = f"{host} files.{svc}"
        recs += mdns_responder.record(svc, mdns_responder.PTR, 120, mdns_responder.encode_name(inst), False)
        recs += mdns_responder.record(
            inst, mdns_responder.SRV, 120, struct.pack("!HHH", 0, 0, 445) + mdns_responder.encode_name(f"{host}.local")
        )
        count += 2
    recs += mdns_responder.record(f"{host}.local", mdns_responder.A, 120, socket.inet_aton(ip))
    return struct.pack("!HHHHHH", 0, 0x8400, 0, count + 1, 0, 0) + recs


def test_the_question_asks_for_file_servers_only():
    q = net_discover.question()
    assert b"\x04_smb\x04_tcp\x05local" in q and b"\x04_nfs" in q and struct.unpack("!H", q[4:6])[0] == 2


def test_an_answer_names_the_machine_and_its_shares():
    got = net_discover.read_answer(answer(["_smb._tcp.local", "_nfs._tcp.local"]), "192.168.1.20")
    assert {(m["name"], m["host"], m["address"], m["kind"]) for m in got} == {
        ("nas files", "nas", "192.168.1.20", "smb"),
        ("nas files", "nas", "192.168.1.20", "nfs"),
    }
    assert net_discover.read_answer(b"\x00" * 12, "192.168.1.20") == []


class FakeSock:
    def __init__(self, packets):
        self.packets = list(packets)
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append(addr)

    def settimeout(self, t):
        pass

    def recvfrom(self, n):
        if not self.packets:
            raise TimeoutError
        return self.packets.pop(0)

    def close(self):
        pass


def test_discover_keeps_to_the_home_network():
    wsd_match = (
        b'<?xml version="1.0" encoding="utf-8"?><soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope" '
        b'xmlns:wsd="http://schemas.xmlsoap.org/ws/2005/04/discovery"><soap:Body><wsd:ProbeMatches><wsd:ProbeMatch>'
        b"<wsd:Types>wsdp:Device pub:Computer</wsd:Types></wsd:ProbeMatch></wsd:ProbeMatches></soap:Body></soap:Envelope>"
    )
    packets = [
        (answer(["_smb._tcp.local"]), ("192.168.1.20", 5353)),
        (answer(["_nfs._tcp.local"]), ("192.168.1.20", 5353)),
        (answer(["_smb._tcp.local"], host="far", ip="8.8.8.8"), ("8.8.8.8", 5353)),  # not from home
        (wsd_match, ("192.168.1.30", 3702)),
        (answer(["_smb._tcp.local"], host="me", ip="192.168.1.5"), ("192.168.1.5", 5353)),  # Kiboto itself
    ]
    sock = FakeSock(packets)
    got = net_discover.discover(wait=0.5, ips=["192.168.1.5"], open_socket=lambda ip: sock)
    assert [(m["address"], sorted(m["services"])) for m in got] == [
        ("192.168.1.30", ["smb"]),
        ("192.168.1.20", ["nfs", "smb"]),
    ] or [(m["address"], sorted(m["services"])) for m in got] == [
        ("192.168.1.20", ["nfs", "smb"]),
        ("192.168.1.30", ["smb"]),
    ]
    assert ("224.0.0.251", 5353) in sock.sent and ("239.255.255.250", 3702) in sock.sent
    assert net_discover.discover(wait=0.1, ips=["8.8.8.8"], open_socket=lambda ip: sock) == []  # never outside


# --- the routes ------------------------------------------------------------------------------------


def test_routes_share_a_folder_and_list_it_for_the_person(place, monkeypatch):
    from backend.api import cloud_folders as api

    conf(place.conf, {"g": {"type": "drive"}})
    monkeypatch.setattr("backend.users_db.list_users", lambda: [{"username": "Bea", "role_id": "share_user"}])
    got = asyncio.run(api.get_access("g"))
    assert got["people"] == [{"username": "bea", "role_id": "share_user"}] and got["groups"] == ["family"]
    asyncio.run(api.put_access("g", api.CloudAccessRequest(access={"users": {"bea": "write", "x y": "read"}})))
    listed = asyncio.run(api.list_folders(person("bea")))
    assert [(f["name"], f["level"]) for f in listed["folders"]] == [("g", "write")] and listed["can_connect_own"]
    with pytest.raises(HTTPException):
        asyncio.run(api.get_access("nothing"))


def test_routes_open_only_what_is_yours(place, monkeypatch):
    from backend.api import cloud_folders as api

    conf(place.conf, {"g": {"type": "drive"}})
    eng = FakeEngine()
    monkeypatch.setattr(remote_mounts, "engine_for", lambda owner: eng)
    with pytest.raises(HTTPException) as e:
        asyncio.run(api.open_folder(api.CloudOpenRequest(name="g"), person("bea")))
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        asyncio.run(api.open_folder(api.CloudOpenRequest(name="box1", owner="alex"), person("bea")))
    assert e.value.status_code == 403
    assert asyncio.run(api.open_folder(api.CloudOpenRequest(name="g"), admin()))["status"] == "mounted"
    eng.fail = True
    remote_meta.change(lambda d: d.update(mounted=[]))
    remote_mounts._opened.clear()
    with pytest.raises(ApiError) as e:
        asyncio.run(api.open_folder(api.CloudOpenRequest(name="g"), admin()))
    assert e.value.status_code == 502


def test_routes_kids_and_own_accounts(place, monkeypatch):
    from backend.api import cloud_folders as api
    from backend.api import remotes as remotes_api
    from backend.services import rclone_engine

    monkeypatch.setattr("backend.users_db.list_users", lambda: [{"username": "sam", "role_id": "kid"}])
    assert asyncio.run(api.get_kids()) == {"kids": [{"username": "sam", "allowed": False}]}
    with pytest.raises(HTTPException) as e:
        asyncio.run(api.connect_mine(api.CloudMineRequest(name="mine", type="drive"), person("sam", "kid")))
    assert e.value.status_code == 403
    asyncio.run(api.put_kids(api.CloudKidsRequest(allowed=["Sam", "bad name"])))
    assert remote_meta.load()["kids_allowed"] == ["sam"]
    made = []
    monkeypatch.setattr(
        rclone_engine.RcloneEngine,
        "create_remote",
        lambda self, n, t, p, **_kw: made.append((self.owner, n, p)) or {"status": "ok"},
    )
    monkeypatch.setitem(remotes_api._ACTIVE_OAUTH_SESSIONS, "s1", {"owner": "sam", "token": "T-sam"})
    monkeypatch.setitem(remotes_api._ACTIVE_OAUTH_SESSIONS, "s2", {"owner": "bea", "token": "T-bea"})
    res = asyncio.run(
        api.connect_mine(
            api.CloudMineRequest(name="mine", type="drive", parameters={"token": "********oauth_ref:s1"}),
            person("sam", "kid"),
        )
    )
    assert made == [("sam", "mine", {"token": "T-sam"})] and res["path"].endswith("people/sam/mine")
    with pytest.raises(HTTPException):  # someone else's sign-in is never used
        asyncio.run(
            api.connect_mine(
                api.CloudMineRequest(name="x", type="drive", parameters={"token": "********oauth_ref:s2"}),
                person("sam", "kid"),
            )
        )
    with pytest.raises(HTTPException):
        asyncio.run(api.oauth_status("s2", person("sam", "kid")))
    params = remotes_api._resolve_masked_oauth_parameters("drive", {"token": "********oauth_ref:s1"})
    assert params["token"].startswith("********")  # an admin's save never picks up a person's token


def test_a_person_ends_only_their_own_unfinished_sign_in(place, monkeypatch):
    from backend.api import cloud_folders as api
    from backend.api import remotes as remotes_api

    monkeypatch.setattr(remotes_api, "_ACTIVE_OAUTH_SESSIONS", {"s1": {"owner": "sam"}, "s2": {"owner": "bea"}})
    with pytest.raises(HTTPException) as e:
        api.oauth_cancel("s2", person("sam"))
    assert e.value.status_code == 404 and "s2" in remotes_api._ACTIVE_OAUTH_SESSIONS
    assert api.oauth_cancel("s1", person("sam")) == {"status": "ok"}
    assert "s1" not in remotes_api._ACTIVE_OAUTH_SESSIONS


def test_routes_add_a_server_on_kiboto_os(place, monkeypatch):
    from backend.api import cloud_folders as api

    monkeypatch.setattr(nfs_client, "available", lambda: False)
    with pytest.raises(HTTPException):
        asyncio.run(api.add_server(api.CloudServerRequest(name="nas2", server="10.0.0.2", export="/srv")))
    monkeypatch.setattr(nfs_client, "available", lambda: True)
    res = asyncio.run(api.add_server(api.CloudServerRequest(name="nas2", server="10.0.0.2", export="/srv")))
    assert res["path"] == f"{place.root}/nas2" and remote_meta.server("nas2")["export"] == "/srv"
    with pytest.raises(HTTPException):
        asyncio.run(api.add_server(api.CloudServerRequest(name="nas3", server="1.1.1.1", export="/srv")))
    monkeypatch.setattr(nfs_client, "is_mounted", lambda n: False)
    assert asyncio.run(api.remove_server("nas2"))["deleted"] == "nas2" and remote_meta.server("nas2") is None
    monkeypatch.setattr(net_discover, "discover", lambda: [{"address": "10.0.0.2"}])
    assert asyncio.run(api.discover()) == {"machines": [{"address": "10.0.0.2"}]}


@pytest.mark.parametrize("key", ["type", "TYPE", " Type "])
def test_a_setting_named_type_never_replaces_the_checked_kind(place, key):
    from backend.services import rclone_engine

    eng = rclone_engine.RcloneEngine("Alex")
    with pytest.raises(ValueError, match="not one Kiboto takes"):
        eng.create_remote("box1", "webdav", {"url": "https://dav.example.com", key: "alias", "remote": "/"})
    with pytest.raises(ValueError, match="not one Kiboto takes"):
        eng.test_remote_config("webdav", {"url": "https://dav.example.com", key: "alias"})
    assert not os.path.exists(eng.config_file) or "alias" not in pathlib.Path(eng.config_file).read_text()


def test_a_persons_drive_of_a_kind_kiboto_does_not_set_up_is_not_mounted(place, monkeypatch):
    from backend.services import rclone_engine

    eng = rclone_engine.RcloneEngine("Alex")
    conf(
        pathlib.Path(eng.config_file),
        {"whole": {"type": "alias", "remote": "/"}, "enc": {"type": "crypt", "remote": "/etc"}},
    )
    monkeypatch.setattr(rclone_engine, "_through_door", lambda: False)
    monkeypatch.setattr(rclone_engine, "ensure_fuse_device", lambda: pytest.fail("mounted anyway"))
    with pytest.raises(ValueError, match="kind 'alias'"):
        eng.mount_remote("whole")
    with pytest.raises(ValueError, match="wraps one of your other drives"):
        eng.mount_remote("enc")
    with pytest.raises(ValueError, match="no drive named"):
        eng.mount_remote("gone")
