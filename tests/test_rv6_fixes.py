"""Fixes of 4 Dec: a person's own cloud account is checked again before every rclone run (copies,
moves, search, not only mounts); a header-less tunnel from a container bridge is not the home
network; the face reader can never hand one picture's faces to the next; an app restore takes the
Compose folders from Kiboto's own list, never from the archive, and makes its folder without
following links; only a real loadvm failure drops a snapshot's memory; a whole-box restore stops
the apps that write into the whole apps' folder for the swap; a VM restore checks for room and puts
everything back when a replace fails; an app update that never started gives its claims back, and
one part's update claims its Compose app."""

from __future__ import annotations

import asyncio
import collections
import io
import ipaddress
import json
import os
import subprocess
import sys
import tarfile
import textwrap
import types

import pytest

from backend import config
from backend.services import remote_meta

# ---- a person's own cloud account: checked before every rclone run ----


@pytest.fixture
def own_clouds(tmp_path, monkeypatch):
    from backend.services import ssrf_guard

    data = tmp_path / "data"
    (data / "rclone" / "people").mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "REMOTES_PATH", str(tmp_path / "remotes"))
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(data / "rclone" / "rclone.conf"))
    accounts = {"sam": "id-sam-1", "root": "id-root-1"}
    monkeypatch.setattr(remote_meta, "_accounts", lambda: dict(accounts))
    monkeypatch.setattr(remote_meta, "account_id", lambda owner: accounts.get(remote_meta.check_user(owner), ""))
    scopes = {"sam": ["shares:user_write"], "root": ["*"]}
    monkeypatch.setattr(
        "backend.users_db.get_user_by_username", lambda name: {"scopes": scopes[name]} if name in scopes else None
    )
    table = {"sneaky.example.org": ["127.0.0.1"], "dav.example.org": ["93.184.216.34"]}
    monkeypatch.setattr(
        ssrf_guard, "_resolve_host_ips", lambda host: [ipaddress.ip_address(a) for a in table.get(host, [])]
    )
    monkeypatch.setattr(ssrf_guard, "own_addresses", lambda run=None: {"192.168.1.10"})
    monkeypatch.setattr(ssrf_guard, "_ip_links", lambda run=None: [])
    monkeypatch.setattr(ssrf_guard, "_docker_networks", lambda: [])
    monkeypatch.setattr(ssrf_guard, "_host_addresses", lambda run=None: set())
    conf = (
        "[dav]\ntype = webdav\nurl = http://sneaky.example.org/dav\n\n"
        "[safe]\ntype = crypt\nremote = dav:folder\npassword = x\n\n"
        "[good]\ntype = webdav\nurl = https://dav.example.org/dav\n"
    )
    for owner in accounts.values():
        (data / "rclone" / "people" / f"{owner}.conf").write_text(conf)
    return tmp_path / "remotes" / "people"


def test_a_persons_own_remote_that_points_here_now_is_refused_for_copies_and_search(own_clouds, tmp_path):
    from backend.services import remote_guard, remote_search, remote_transfer

    sam = own_clouds / "sam"
    with pytest.raises(ValueError, match="this machine"):
        remote_guard.rclone_spec(str(sam / "dav" / "docs"))
    with pytest.raises(ValueError, match="this machine"):  # an encrypted one over it, too
        remote_guard.rclone_spec(str(sam / "safe" / "docs"))
    local = tmp_path / "photo.jpg"
    local.write_bytes(b"x")
    with pytest.raises(ValueError):  # a copy or move into it never runs rclone
        remote_transfer.applies([str(local)], str(sam / "dav"))
    ran = []
    assert remote_search.search(str(sam / "dav"), "a", True, run=lambda *a, **k: ran.append(a)) == ([], "remote")
    assert ran == []
    # a server on the internet is fine; an admin's own account may point at this machine
    assert remote_guard.rclone_spec(str(sam / "good" / "d"))[0] == "good:d"
    assert remote_guard.rclone_spec(str(own_clouds / "root" / "dav" / "d"))[0] == "dav:d"


def test_an_account_that_cannot_be_read_counts_as_not_an_admins(monkeypatch):
    import sqlite3

    from backend.services import remote_guard

    def broken(name):
        raise sqlite3.OperationalError("no such table: users")

    monkeypatch.setattr("backend.users_db.get_user_by_username", broken)
    assert remote_guard.may_reach_here("sam") is False


def test_opening_a_persons_remote_uses_the_same_check(own_clouds, monkeypatch):
    from backend.services import remote_mounts

    mounted = []
    monkeypatch.setattr(remote_mounts, "_mount", lambda owner, name: mounted.append(name) or {"status": "mounted"})
    monkeypatch.setattr(remote_mounts, "note_error", lambda *a: None)
    with pytest.raises(ValueError):
        remote_mounts.open_remote("sam", "safe", may_reach_here=False)
    assert mounted == []


# ---- console links: a plain TCP tunnel in a container is not the home network ----


def test_a_header_less_connection_from_a_container_bridge_is_outside(monkeypatch):
    from backend.services import console_shares as cs
    from backend.services import ssrf_guard

    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [ipaddress.ip_network("172.18.0.0/16")])
    monkeypatch.setattr(config, "TRUSTED_PROXIES", ["127.0.0.1"])
    assert not cs.from_home("172.18.0.5", {}, "172.18.0.5")  # frp, rathole, newt, ngrok tcp
    assert not cs.from_home("172.18.0.5", {})
    assert cs.from_home("192.168.1.5", {}, "192.168.1.5")  # the home network
    assert cs.from_home("::1", {}, "::1")
    monkeypatch.setattr(config, "TRUSTED_PROXIES", ["127.0.0.1", "172.18.0.5"])
    assert cs.from_home("172.18.0.5", {}, "172.18.0.5")  # a proxy the admin trusts
    assert not cs.on_app_bridge("not an address")


# ---- the face reader ----


def _face_reader(tmp_path, monkeypatch, body):
    from backend.services import face_yunet

    script = tmp_path / "reader.py"
    script.write_text(textwrap.dedent(body))
    monkeypatch.setattr(face_yunet, "READER", str(script))
    detector = tmp_path / "d.onnx"
    detector.write_bytes(b"")
    return face_yunet.YuNetSFace(str(detector), str(detector))


def test_a_line_that_is_not_an_answer_stops_the_reader(tmp_path, monkeypatch):
    from backend.services import face_model

    model = _face_reader(
        tmp_path,
        monkeypatch,
        """
        import sys
        print('{"ready": true}', flush=True)
        for line in sys.stdin:
            print('[ WARN:0] some native library talking', flush=True)
            print('{"faces": [{"box": [0, 0, 1, 1], "score": 0.9, "vector": [1]}]}', flush=True)
        """,
    )
    with pytest.raises(face_model.ReaderGone):
        model.faces(b"first photo")
    assert not model.alive()
    with pytest.raises(face_model.ReaderGone):  # never the first photo's faces for the next one
        model.faces(b"second photo")


def test_native_output_never_mixes_with_the_answers(tmp_path):
    from backend.services import face_reader

    site = tmp_path / "site"
    site.mkdir()
    (site / "cv2.py").write_text(
        "import os, sys\nos.write(1, b'native noise\\n')\nprint('python noise')\nraise ImportError('no OpenCV here')\n"
    )
    res = subprocess.run(
        [sys.executable, "-I", face_reader.__file__, str(site), "det", "rec"],
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )
    assert res.returncode == 2
    assert [json.loads(x) for x in res.stdout.splitlines()] == [{"error": "load", "detail": "no OpenCV here"}]
    assert "native noise" in res.stderr and "python noise" in res.stderr


# ---- app restore: Compose folders from Kiboto's own list ----

from tests.test_rv5_store_app_folders import WORKING_DIR, _docker, _inspect, mnt  # noqa: E402,F401


def _archive(mnt, manifest, files, record):
    path = mnt["bk"] / "changed.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        for name, data in [("manifest.json", json.dumps(manifest).encode()), *files]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    from backend.services import app_backup

    app_backup.save_app_backup_record({"id": "abk_x", "app_name": "x", "filepath": str(path), **record})
    return "abk_x"


def test_an_archive_cannot_name_a_shares_subfolder_as_its_compose_folder(mnt):
    from backend.services import app_backup

    album = mnt["photos"] / "album"
    album.mkdir()
    (album / "compose.yaml").write_text("services: {}\n")
    (album / "beach.jpg").write_text("family photo")
    manifest = {
        "app_name": "x",
        "containers": [],
        "compose_dirs": [str(album)],
        "working_dir": str(album),
        "mounts": [{"source": str(album), "archive_prefix": "data/mount_0"}],
    }
    inspect = json.dumps([{"Config": {"Labels": {WORKING_DIR: str(album)}}}]).encode()
    bid = _archive(
        mnt,
        manifest,
        [("data/mount_0/beach.jpg", b"overwritten"), ("container_inspect.json", inspect)],
        {"compose_dirs": []},
    )
    res = app_backup.restore_app_backup(bid, recreate_container=False)
    assert res["restored_mounts"] == [] and res["refused_mounts"][0]["source"] == str(album)
    assert (album / "beach.jpg").read_text() == "family photo"


def test_an_older_backup_takes_the_compose_folder_of_its_container_as_it_is_now(mnt, monkeypatch):
    from backend.services import app_backup

    stack = mnt["stack"]
    _docker(monkeypatch, _inspect("immich-db", [], stack))
    manifest = {"app_name": "x", "mounts": [{"source": str(stack / "postgres"), "archive_prefix": "data/mount_0"}]}
    bid = _archive(mnt, manifest, [("data/mount_0/PG_VERSION", b"15")], {"containers": ["immich-db"]})
    res = app_backup.restore_app_backup(bid, recreate_container=False)
    assert res["restored_mounts"] == [str(stack / "postgres")]
    assert (stack / "postgres" / "PG_VERSION").read_text() == "15"


def test_a_new_backup_records_its_compose_folders_in_kibotos_list(mnt, monkeypatch):
    from backend.services import app_backup
    from tests.test_rv5_store_app_folders import _immich

    _docker(monkeypatch, _immich(mnt))
    rec = app_backup.create_app_backup("immich-db")
    assert rec["compose_dirs"] == [str(mnt["stack"])]


def test_the_restore_target_is_made_without_following_a_link(mnt, monkeypatch):
    from backend.services import app_backup

    elsewhere = mnt["t"] / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, mnt["appdata"] / "vault")  # swapped in after the check
    with pytest.raises(OSError):
        app_backup._make_target(str(mnt["appdata"] / "vault" / "db"))
    assert os.listdir(elsewhere) == []
    app_backup._make_target(str(mnt["appdata"] / "kuma" / "data"))
    assert (mnt["appdata"] / "kuma" / "data").is_dir()


# ---- a snapshot's memory is dropped only for a real loadvm failure ----


def test_only_a_real_loadvm_failure_drops_the_snapshots_memory(monkeypatch):
    from backend.services import vm_qemu

    monkeypatch.setattr(vm_qemu, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a: None)

    def build(force_slirp=False):
        return ["qemu"]

    for err, cmd in [
        ("Device 'drive0' is writable but does not support snapshots", ["qemu", "-loadvm", "before"]),
        ("could not open disk image: snapshot=on needs a writable temp dir", ["qemu", "-loadvm", "before"]),
        ("Error -22 while loading VM state", ["qemu"]),  # this start did not ask for the memory
    ]:
        vm = {"id": "vm-m", "name": "m", "loadvm_next_start": "before"}
        monkeypatch.setattr(vm_qemu, "_spawn_with_fallback", lambda *a, e=err: (None, 0, e))
        assert vm_qemu._spawn_or_without_memory(vm, cmd, build, False, "/x")[2] == err
        assert vm["loadvm_next_start"] == "before", err
    for err in [
        "qemu-system-x86_64: Unknown savevm section or instance '0000:00:02.0/virtio-net' 0",
        "qemu-system-x86_64: Missing section footer for 0000:00:01.3/piix4_pm",
        "Error: Snapshot 'before' does not exist in one or more devices",
    ]:
        vm = {"id": "vm-m", "name": "m", "loadvm_next_start": "before"}
        answers = iter([(None, 0, err), ("proc", 1, None)])
        monkeypatch.setattr(vm_qemu, "_spawn_with_fallback", lambda *a, it=answers: next(it))
        assert vm_qemu._spawn_or_without_memory(vm, ["qemu", "-loadvm", "before"], build, False, "/x")[2] is None
        assert "loadvm_next_start" not in vm, err


# ---- whole-box restore: an app that writes into the whole apps' folder stops for the swap ----


def test_an_app_binding_the_whole_apps_folder_stops_for_the_swap_and_starts_again(tmp_path, monkeypatch):
    from backend import docker_client
    from backend.services import box_restore_apps, box_restore_flag, box_restore_swap, folder_swap, kept_copies

    monkeypatch.setattr(box_restore_flag, "FLAG_FILE", str(tmp_path / "box_restore.json"))
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(kept_copies, "_in_background", lambda fn, *a: fn(*a))
    box_restore_apps.begin("/l", "s1")
    folder = tmp_path / "appdata"
    (folder / "vault").mkdir(parents=True)
    running = {
        "f" * 64: {"Id": "f" * 64, "Names": ["/files"], "Mounts": [{"Source": str(folder), "RW": True}]},
        "p" * 64: {"Id": "p" * 64, "Names": ["/pool"], "Mounts": [{"Source": str(tmp_path)}]},
        "r" * 64: {"Id": "r" * 64, "Names": ["/stats"], "Mounts": [{"Source": "/", "RW": False}]},
    }
    calls = []

    def request(method, path, body=None, timeout=15.0, headers=None):
        if method == "GET":
            return 200, list(running.values())
        calls.append(path)
        return 204, {}

    monkeypatch.setattr(docker_client, "request", request)
    real_swap = folder_swap.swap_entries
    during = []
    monkeypatch.setattr(folder_swap, "swap_entries", lambda *a, **k: during.append(list(calls)) or real_swap(*a, **k))

    def restore_into(stage):
        os.makedirs(os.path.join(stage, "vault"))

    res = box_restore_swap.replace_folder(str(folder), restore_into)
    stops = [f"/containers/{'f' * 64}/stop?t=30", f"/containers/{'p' * 64}/stop?t=30"]
    assert during == [stops]  # both stopped before the swap; the read-only one never
    assert calls == [*stops, f"/containers/{'f' * 64}/start", f"/containers/{'p' * 64}/start"]
    assert res["stopped"] == [] and res["restarted"] == ["files", "pool"]


def test_a_holder_that_will_not_stop_leaves_the_folder_and_starts_the_others(monkeypatch):
    from backend import docker_client
    from backend.services import box_restore_swap

    rows = [
        {"Id": "a" * 64, "Names": ["/a"], "Mounts": [{"Source": "/mnt/user"}]},
        {"Id": "b" * 64, "Names": ["/b"], "Mounts": [{"Source": "/mnt/user/appdata"}]},
    ]
    calls = []

    def request(method, path, body=None, timeout=15.0, headers=None):
        if method == "GET":
            return 200, rows
        calls.append(path)
        return (500, {}) if path.startswith(f"/containers/{'b' * 64}/stop") else (204, {})

    monkeypatch.setattr(docker_client, "request", request)
    with pytest.raises(RuntimeError, match="could not be stopped"):
        box_restore_swap.stop_apps_above("/mnt/user/appdata")
    assert calls[-1] == f"/containers/{'a' * 64}/start"

    def gone(*a, **k):
        raise docker_client.DockerUnavailable(0, "no socket")

    monkeypatch.setattr(docker_client, "request", gone)
    assert box_restore_swap.start_again([("c" * 64, "c")]) == []


# ---- VM restore: room first, and no machine left half swapped ----


def _vm_backup(tmp_path, files):
    folder = tmp_path / "backup"
    for rel, data in files.items():
        (folder / "vm_data" / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / "vm_data" / rel).write_bytes(data)
    vm_dir = tmp_path / "vm"
    vm_dir.mkdir(exist_ok=True)
    return {"filepath": str(folder)}, vm_dir


def test_a_restore_without_room_refuses_with_how_much_is_needed_and_free(tmp_path, monkeypatch):
    from backend.services import vm_backup

    record, vm_dir = _vm_backup(tmp_path, {"disk.qcow2": b"n" * 4096})
    (vm_dir / "disk.qcow2").write_bytes(b"old")
    usage = collections.namedtuple("usage", "total used free")
    monkeypatch.setattr(vm_backup.shutil, "disk_usage", lambda p: usage(10**9, 10**9 - 1024, 1024))
    with pytest.raises(vm_backup.NotEnoughRoom) as e:
        vm_backup._write_all(record, str(vm_dir))
    assert e.value.need == 4096 + vm_backup.ROOM_SPARE and e.value.free == 1024
    assert "it needs 64.0 MB and 1.0 KB is free" in str(e.value)
    assert os.listdir(vm_dir) == ["disk.qcow2"] and (vm_dir / "disk.qcow2").read_bytes() == b"old"


def test_the_route_says_the_room_needed_in_the_readers_language(monkeypatch):
    from backend.api import vms as vms_api
    from backend.errors import ApiError
    from backend.services import vm_backup

    def no_room(*a):
        raise vm_backup.NotEnoughRoom(3 * 1024**3, 1024**3)

    monkeypatch.setattr(vm_backup, "restore", no_room)
    with pytest.raises(ApiError) as e:
        asyncio.run(vms_api.restore_virtual_machine_backup("vmb_1"))
    assert e.value.status_code == 507 and e.value.error == "no_room"
    params = {"need": "3.0 GB", "free": "1.0 GB", "missing": 2, "pool": "its storage"}
    assert e.value.text == {"msg_key": "srv.vm_restore_no_room", "params": params}


def test_a_replace_that_fails_part_way_puts_every_file_back(tmp_path, monkeypatch):
    from backend.services import vm_backup

    record, vm_dir = _vm_backup(tmp_path, {"disk.qcow2": b"new disk", "extra-0.qcow2": b"new", "vars.fd": b"new"})
    (vm_dir / "disk.qcow2").write_bytes(b"old disk")
    (vm_dir / "vars.fd").write_bytes(b"old vars")
    (vm_dir / "vars.fd.restoring").write_bytes(b"left by a crash")
    real = os.replace
    moved = []

    def replace(src, dst, *a, **k):
        if str(src).endswith(".restoring"):
            moved.append(dst)
            if len(moved) == 2:
                raise OSError(5, "Input/output error")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(OSError):
        vm_backup._write_all(record, str(vm_dir))
    monkeypatch.setattr(os, "replace", real)
    assert sorted(os.listdir(vm_dir)) == ["disk.qcow2", "vars.fd"]  # no .restoring, nothing half swapped
    assert (vm_dir / "disk.qcow2").read_bytes() == b"old disk" and (vm_dir / "vars.fd").read_bytes() == b"old vars"
    vm_backup._write_all(record, str(vm_dir))  # and once it works, all of them
    assert sorted(os.listdir(vm_dir)) == ["disk.qcow2", "extra-0.qcow2", "vars.fd"]
    assert (vm_dir / "disk.qcow2").read_bytes() == b"new disk"


def test_room_is_counted_for_an_older_archive_too(tmp_path):
    from backend.services import vm_backup

    path = tmp_path / "old.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        for name, data in [("manifest.json", b"{}"), ("vm_data/disk.qcow2", b"d" * 300)]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    assert vm_backup._member_bytes({"filepath": str(path)}) == 300


# ---- app updates: claims given back, and one part claims its Compose app ----


@pytest.fixture
def fresh_claims(monkeypatch):
    from backend.services import docker_stacks, docker_updates

    monkeypatch.setattr(docker_updates, "_UPDATING", set())
    monkeypatch.setattr(docker_stacks, "_APPLYING", set())
    return docker_updates, docker_stacks


def test_an_update_job_that_never_starts_gives_its_claims_back(fresh_claims, monkeypatch):
    from backend.services import whole_app
    from backend.services.jobs import job_manager

    updates, stacks = fresh_claims
    monkeypatch.setattr(whole_app, "parts_with_updates", lambda stack: ["shop-web-1"])

    def no_job(*a, **k):
        raise RuntimeError("the jobs list is full")

    monkeypatch.setattr(job_manager, "register", no_job)
    with pytest.raises(RuntimeError):
        whole_app.start_app_update("shop", database_ok=True)
    assert not stacks.applying("shop") and "app:shop" not in updates._UPDATING
    monkeypatch.undo()
    monkeypatch.setattr(updates, "_UPDATING", set())
    monkeypatch.setattr(stacks, "_APPLYING", set())
    monkeypatch.setattr(whole_app, "parts_with_updates", lambda stack: ["shop-web-1"])
    finished = []
    monkeypatch.setattr(job_manager, "finish", lambda jid, status="done", error=None, **k: finished.append(status))

    class NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(whole_app, "threading", types.SimpleNamespace(Thread=NoThread))
    with pytest.raises(RuntimeError):
        whole_app.start_app_update("shop", database_ok=True)
    assert finished == ["error"] and not stacks.applying("shop") and "app:shop" not in updates._UPDATING


def test_one_parts_update_claims_its_compose_app(fresh_claims, monkeypatch):
    from backend.services import safe_update, update_runs

    _, stacks = fresh_claims
    labels = {"shop-web-1": {update_runs.PROJECT: "shop"}, "solo": {}}
    monkeypatch.setattr(
        "backend.services.container_mutator.docker_request",
        lambda method, path, **k: (200, {"Config": {"Labels": labels.get(path.split("/")[2], {})}}),
    )
    seen = []
    monkeypatch.setattr(
        safe_update,
        "update_container_safely",
        lambda name, ok=False, reauth=None, **_kw: seen.append(stacks.applying("shop")),
    )
    assert update_runs.run_container("shop-web-1")["status"] == "updated" and seen == [True]
    assert not stacks.applying("shop")  # given back after
    stacks.claim_apply("shop")  # an apply of its Compose file runs
    assert update_runs.run_container("shop-web-1")["status"] == "skipped" and seen == [True]
    assert update_runs.run_container("solo")["status"] == "updated"  # a container on its own claims nothing

    def down(*a, **k):
        raise RuntimeError("Docker socket not reachable")

    monkeypatch.setattr("backend.services.container_mutator.docker_request", down)
    assert update_runs._project_of("shop-web-1") == ""


# ---- cloud drives on Kiboto OS: the web user's cache folder, and a local failure said as one ----


def test_the_web_users_cache_folder_is_made_before_rclone_opens_its_log(tmp_path):
    from backend.services import rclone_engine as re_

    mount = tmp_path / "remotes" / "mydav"
    mount.mkdir(parents=True)
    cache = tmp_path / "vfs_cache" / "people" / "id-sam-1"
    log = str(cache / "rclone_mount_mydav.log")
    ids = (os.getuid(), os.getgid())
    out = re_.as_web_user(["rclone", "--cache-dir", str(cache), "--log-file", log], str(mount), str(cache), ids)
    own = cache / "web"
    assert own.is_dir() and (own.stat().st_mode & 0o777) == 0o700
    assert out[out.index("--log-file") + 1] == str(own / "rclone_mount_mydav.log")
    os.chmod(own, 0o755)
    re_.as_web_user(["rclone"], str(mount), str(cache), ids)  # there already: kept, made 0700 again
    assert (own.stat().st_mode & 0o777) == 0o700
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    os.symlink(elsewhere, other / "web")
    with pytest.raises(OSError):  # a link put there is never followed
        re_.as_web_user(["rclone"], str(mount), str(other), ids)


def test_a_mount_that_stops_before_the_remote_is_the_nas_not_the_cloud(tmp_path, monkeypatch):
    from backend.services import rclone_engine as re_
    from backend.services import remote_mounts

    assert isinstance(re_.mount_failure("Job failed", "", 1), re_.MountNotStarted)  # nothing in its log
    local = re_.mount_failure("", "Failed to open log file: open /x/web/l.log: no such file or directory", 1)
    assert isinstance(local, re_.MountNotStarted) and str(local).startswith(re_.NOT_STARTED)
    remote = re_.mount_failure("", "Fatal error: couldn't connect: 401 Unauthorized", 1)
    assert not isinstance(remote, re_.MountNotStarted) and str(remote).startswith("Mount failed")

    class Failed:
        returncode = 1
        stderr = "Job for kiboto-cloud-mydav.service failed."

    monkeypatch.setattr(re_, "web_user_ids", lambda: None)
    monkeypatch.setattr(re_, "run_bounded", lambda cmd, **k: Failed())
    mount = tmp_path / "remotes" / "mydav"
    mount.mkdir(parents=True)
    eng = re_.RcloneEngine.__new__(re_.RcloneEngine)
    eng.cache_dir, eng.owner, eng._active_mounts = str(tmp_path / "cache"), "", {}
    with pytest.raises(re_.MountNotStarted) as e:
        eng._mount_as_unit("mydav", ["rclone"], str(mount), str(tmp_path / "cache" / "none.log"))
    answer = remote_mounts.mount_error("mydav", e.value)
    assert answer.status_code == 503 and answer.error == "mount_not_started"
    assert answer.text == {"msg_key": "srv.cloudf_not_started", "params": {"name": "mydav"}}
    assert "Job for kiboto-cloud-mydav.service failed." in answer.detail and "Can't reach" not in answer.detail
    # through the host door it comes back as a plain error with the same words
    assert remote_mounts.mount_error("mydav", RuntimeError(str(e.value))).error == "mount_not_started"
    assert remote_mounts.mount_error("mydav", remote).status_code == 502

    monkeypatch.setattr(re_, "web_user_ids", lambda: (os.getuid(), os.getgid()))
    monkeypatch.setattr(
        re_, "as_web_user", lambda *a: (_ for _ in ()).throw(PermissionError(1, "Operation not permitted"))
    )
    with pytest.raises(re_.MountNotStarted):
        eng.owner = "sam"
        eng._mount_as_unit("mydav", ["rclone"], str(mount), "")


def test_the_admins_mount_says_why_instead_of_a_bare_500(monkeypatch):
    from backend.api import remotes as remotes_api
    from backend.errors import ApiError
    from backend.services import rclone_engine as re_

    class Engine:
        def mount_remote(self, *a):
            raise re_.MountNotStarted(f"{re_.NOT_STARTED}: Failed to open log file")

    monkeypatch.setattr(remotes_api, "get_rclone_engine", lambda: Engine())
    with pytest.raises(ApiError) as e:
        asyncio.run(remotes_api.mount_cloud_remote("mydav"))
    assert e.value.status_code == 503 and e.value.error == "mount_not_started"


def test_deleting_a_person_takes_the_lock_beside_their_settings_too(tmp_path, monkeypatch):
    data = tmp_path / "data"
    people = data / "rclone" / "people"
    people.mkdir(parents=True)
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(data / "rclone" / "rclone.conf"))
    monkeypatch.setattr(config, "RCLONE_CACHE_DIR", str(data / "rclone" / "vfs_cache"))
    monkeypatch.setattr(remote_meta, "change", lambda fn: None)
    for f in ("id-sam-1.conf", "id-sam-1.conf.lock", "old.conf", "old.conf.lock", "anna.conf", "anna.conf.lock"):
        (people / f).write_text("")
    remote_meta.forget_person("sam", "id-sam-1")
    remote_meta._move_or_drop(str(people), "old", "")  # left by an account deleted before
    remote_meta._move_or_drop(str(people), "anna", "id-anna-1")  # moved to the account's id
    assert sorted(os.listdir(people)) == ["id-anna-1.conf"]
