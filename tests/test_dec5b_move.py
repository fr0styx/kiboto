"""What stayed on the system disk moves to a pool only when an administrator asks (APPSVM-4): copied,
compared, switched over, and only then deleted at the source; a step that fails is rolled back."""

import json
import os
import shutil
from pathlib import Path

import pytest

from backend import config, places
from backend.services import held_tree, move_made
from backend.services import system_disk_move as mv

REAL_RUN = mv._run  # the box replaces it with a pretend copy


class Docker:
    """Pretend Docker: containers by name with their mounts; recreate rewrites them."""

    def __init__(self):
        self.containers = {}
        self.calls = []
        self.fail_remake = False

    def add(self, name, source, running=True, labels=None):
        self.containers[name] = {"source": source, "running": running, "labels": labels or {}}

    def request(self, method, path, body=None, timeout=0, **_kw):
        self.calls.append((method, path))
        if path.startswith("/containers/json"):
            return 200, [
                {
                    "Id": f"id-{n}",
                    "Names": [f"/{n}"],
                    "State": "running" if c["running"] else "exited",
                    "Labels": c["labels"],
                    "Mounts": [{"Type": "bind", "Source": c["source"]}],
                }
                for n, c in self.containers.items()
            ]
        name = path.split("/")[2]
        if path.endswith("/stop?t=20") or path.endswith("/stop?t=10"):
            self.containers[name]["running"] = False
        elif path.endswith("/start"):
            self.containers[name]["running"] = True
        return 204, None

    def inspect(self, name):
        c = self.containers[name]
        return {"HostConfig": {"Binds": [f"{c['source']}:/config:rw"]}, "State": {"Running": c["running"]}}

    def recreate(self, cid, binds, **_kw):
        if self.fail_remake:
            raise RuntimeError("the new container did not start")
        self.containers[cid].update(source=binds[0].split(":")[0], running=True)
        return {"target_name": cid}


@pytest.fixture
def box(tmp_path, monkeypatch):
    from backend import docker_client, runtime
    from backend.services import compose_synthesizer, container_mutator, vm_places, vm_qemu, vm_store, vm_tools

    data, storage = tmp_path / "data", tmp_path / "storage"
    pool = storage / "tank"
    pool.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "POOL_PATH", str(storage))
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(mv, "_pools_here", lambda: [os.path.realpath(pool)])
    monkeypatch.setattr(move_made, "PATH", str(tmp_path / "root" / "move-made.json"))
    from backend.services import apps_place

    # the apps' pool (STORAGE-7): apps move only there
    monkeypatch.setattr(apps_place, "root", lambda: (str(pool / "appdata"), True))
    recorded = {"vms": str(data / "vms")}
    monkeypatch.setattr(places, "recorded", lambda kind: recorded.get(kind, ""))
    monkeypatch.setattr(places, "record", lambda kind, path: recorded.__setitem__(kind, path))
    # machines: one off, its disk on a backing file named by its full path; the list in vms.json
    vm = data / "vms" / "vm-1"
    vm.mkdir(parents=True)
    (vm / "base.qcow2").write_bytes(b"QFI\xfbbase")
    (vm / "disk.qcow2").write_bytes(b"QFI\xfbchild")
    (data / "vms" / "isos").mkdir()
    machines = [
        {"id": "vm-1", "name": "Den", "disk_path": str(vm / "disk.qcow2"), "iso_path": str(storage / "isos" / "d.iso")}
    ]
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(data / "vms.json"))
    (data / "vms.json").write_text(json.dumps(machines))
    running = set()
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: json.loads((data / "vms.json").read_text()))
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: vm_id in running)
    monkeypatch.setattr(
        vm_tools, "header_refs", lambda p: [("backing", str(vm / "base.qcow2"))] if p.endswith("disk.qcow2") else []
    )
    (storage / "isos").mkdir()
    (storage / "isos" / "d.iso").write_bytes(b"iso")
    app = storage / "appdata" / "jellyfin"
    app.mkdir(parents=True)
    (app / "config.xml").write_text("<x/>")
    docker = Docker()
    docker.add("jellyfin", str(app))
    monkeypatch.setattr(docker_client, "docker_request", docker.request)
    monkeypatch.setattr(compose_synthesizer, "fetch_container_raw_inspect", docker.inspect)
    monkeypatch.setattr(container_mutator, "recreate_container", docker.recreate)
    ran = []
    made = []

    def run(cmd, stoppable=True):
        ran.append(cmd)
        if cmd[0] == "cp":
            _cp(cmd[-2], cmd[-1])

    def make(up, name):
        os.mkdir(name, dir_fd=up.fd)
        made.append(os.path.join(up.where, name))
        return "subvolume"

    monkeypatch.setattr(mv, "_run", run)
    monkeypatch.setattr(mv, "_make", make)
    monkeypatch.setattr(vm_places, "_give_to_web_user", lambda path: None)
    monkeypatch.setattr(mv.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(100 << 30, 0, 100 << 30))
    box = type("Box", (), {})()
    box.data, box.storage, box.pool, box.vm, box.app = data, storage, pool, vm, app
    box.recorded, box.running, box.docker, box.ran, box.made = recorded, running, docker, ran, made
    return box


def _cp(src, dst):
    """cp -a as the move runs it: a folder's files into a folder that is there ("src/."), or one
    entry to a new name."""
    if os.path.isdir(src):
        shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)
    else:
        shutil.copy2(src, dst, follow_symlinks=False)


def _real(p):
    return os.path.realpath(str(p))


def _open(p):
    """A folder held open, as the move holds the ones it works in."""
    return held_tree.opened(_real(p))


def _same_tree(a, b):
    with _open(a) as x, _open(b) as y:
        return mv.same_tree(x, y)


def _changed(kind, src, dst):
    with _open(src) as x, _open(dst) as y, _open(os.path.dirname(dst)) as up:
        return mv.changed_since_copy(kind, x, y, mv._noted(up, os.path.basename(dst)))


def _note(dst, done, changed=None):
    with _open(os.path.dirname(dst)) as up:
        mv._note(up, os.path.basename(dst), done, changed)


def _noted(dst):
    with _open(os.path.dirname(dst)) as up:
        return mv._noted(up, os.path.basename(dst))


def _compose(folder, olds, new):
    with _open(folder) as copy:
        return mv._rewrite_compose(copy, olds, new)


def _stamp(path):
    with _open(os.path.dirname(path)) as top:
        return mv._stamp(top, os.path.basename(path))


def _bring(src, up):
    with _open(src) as x, _open(up) as top, _open(os.path.join(up, "isos")) as dst:
        return mv._bring_images(x, top, "isos", dst)


def test_the_plan_names_each_thing_and_the_room_it_needs(box):
    p = mv.plan(str(box.pool))
    assert [(i["kind"], i["name"], i["problem"]) for i in p["items"]] == [
        ("vms", "vms", ""),
        ("isos", "storage", ""),
        ("app", "jellyfin", ""),
    ]
    assert p["needed_bytes"] == sum(i["bytes"] for i in p["items"]) and p["fits"] is True
    box.running.add("vm-1")
    box.docker.add("jellyfin", str(box.app), labels={"com.docker.compose.project.working_dir": "/x"})
    p = mv.plan(str(box.pool))
    assert "Den" in p["items"][0]["problem"] and "Compose" in p["items"][2]["problem"]
    with pytest.raises(mv.MoveRefused):
        mv.plan(str(box.storage))  # not a pool


def test_the_plan_names_the_machines_before_their_place_is_written_down(box):
    from backend.services import pool_places

    box.recorded.clear()  # the machines page has not been opened since the pool was made
    assert [i["kind"] for i in mv.plan(str(box.pool))["items"]] == ["vms", "isos", "app"]
    # the same answer the machines code gives once it writes the place down
    assert pool_places.vms_root(str(box.data)) == str(box.data / "vms")
    shutil.rmtree(box.vm)
    box.recorded.clear()
    assert [i["kind"] for i in mv.plan(str(box.pool))["items"]] == ["isos", "app"]  # no machine to move


def test_everything_moves_and_every_path_follows(box):
    doc = {
        "pool": _real(box.pool),
        "items": [
            {"kind": k, "name": n, "state": "planned"}
            for k, n in (("vms", "vms"), ("isos", "storage"), ("app", "jellyfin"))
        ],
    }
    mv._write(doc)
    assert mv._go(doc) == []
    pool = _real(box.pool)
    assert not (box.data / "vms").exists() and os.path.isfile(f"{pool}/vms/vm-1/disk.qcow2")
    assert box.recorded["vms"] == f"{pool}/vms"
    machine = json.loads((box.data / "vms.json").read_text())[0]
    assert machine["disk_path"] == f"{pool}/vms/vm-1/disk.qcow2" and machine["iso_path"] == f"{pool}/vms/isos/d.iso"
    rebase = next(c for c in box.ran if c[0] == "qemu-img")
    assert rebase[-2] == f"{pool}/vms/vm-1/base.qcow2" and rebase[rebase.index("-F") + 1] == "qcow2"
    assert os.path.isfile(f"{pool}/vms/isos/d.iso") and not (box.storage / "isos").exists()
    assert box.docker.containers["jellyfin"] == {"source": f"{pool}/appdata/jellyfin", "running": True, "labels": {}}
    assert not box.app.exists() and not os.path.exists(mv.journal_file())


def test_a_copy_that_differs_is_rolled_back_and_the_source_stays(box, monkeypatch):
    def bad_copy(cmd, stoppable=True):
        _cp(cmd[-2], cmd[-1])
        with open(os.path.join(cmd[-1], "config.xml"), "w") as f:
            f.write("changed")

    monkeypatch.setattr(mv, "_run", bad_copy)
    doc = {"pool": _real(box.pool), "items": [{"kind": "app", "name": "jellyfin", "state": "planned"}]}
    problems = mv._go(doc)
    assert problems and "differs" in problems[0]
    assert (box.app / "config.xml").read_text() == "<x/>" and not (box.pool / "appdata" / "jellyfin").exists()
    assert not os.path.exists(str(box.pool / "appdata" / "jellyfin") + mv.PART)
    assert box.docker.containers["jellyfin"]["running"] is True  # started again as it was


def test_an_app_that_wont_start_at_its_new_place_goes_back(box):
    box.docker.fail_remake = True
    doc = {"pool": _real(box.pool), "items": [{"kind": "app", "name": "jellyfin", "state": "planned"}]}
    assert mv._go(doc)
    assert box.docker.containers["jellyfin"] == {"source": str(box.app), "running": True, "labels": {}}
    assert box.app.is_dir() and not (box.pool / "appdata" / "jellyfin").exists()


def test_a_machine_started_meanwhile_stops_the_machines_move(box):
    box.running.add("vm-1")
    doc = {"pool": _real(box.pool), "items": [{"kind": "vms", "name": "vms", "state": "planned"}]}
    assert "started" in mv._go(doc)[0]
    assert (box.vm / "disk.qcow2").is_file() and not (box.pool / "vms").exists()
    from backend.services import vm_store

    assert "vm-1" not in vm_store.MOVING  # let go again


def test_a_move_cut_off_by_a_restart_is_finished_or_rolled_back(box):
    pool = _real(box.pool)
    mv.copy_here("app", "jellyfin", pool)  # copied, then the machine restarted
    mv.copy_here("isos", "storage", pool)
    mv._write(
        {
            "pool": pool,
            "items": [
                {
                    "kind": "app",
                    "name": "jellyfin",
                    "state": "copied",
                    "containers": [],
                    "running": ["jellyfin"],
                    "remade": [],
                },
                {"kind": "isos", "name": "storage", "state": "switched"},
            ],
        }
    )
    assert mv.settle() == []
    assert box.app.is_dir() and not (box.pool / "appdata" / "jellyfin").exists()  # rolled back
    assert not (box.storage / "isos").exists() and os.path.isfile(f"{pool}/vms/isos/d.iso")  # finished
    assert not os.path.exists(mv.journal_file()) and mv.settle() == []


def test_the_source_goes_only_once_its_copy_is_proven(box):
    pool = _real(box.pool)
    with pytest.raises(mv.MoveRefused):
        mv.drop_here("app", "jellyfin", pool, "old")  # no copy on the pool yet
    os.makedirs(f"{pool}/appdata/jellyfin")
    (box.pool / "appdata" / "jellyfin" / "other").write_text("not a copy")
    assert mv.drop_here("app", "jellyfin", pool, "new").startswith("The copy at ")  # not an exact copy: it stays
    assert (box.pool / "appdata" / "jellyfin" / "other").exists()
    with pytest.raises(mv.MoveRefused):
        mv.copy_here("app", "jellyfin", pool)  # the place is taken
    (box.pool / "vms" / "isos").mkdir(parents=True)
    (box.pool / "vms" / "isos" / "d.iso").write_bytes(b"other")
    with pytest.raises(mv.MoveRefused):
        mv.copy_here("isos", "storage", pool)  # an image of the same name


@pytest.mark.parametrize(
    ("kind", "name"), [("vms", "other"), ("app", "../etc"), ("app", ""), ("isos", "boot"), ("homes", "sam")]
)
def test_only_known_things_move(box, kind, name):
    with pytest.raises(mv.MoveRefused):
        mv.pair(kind, name, _real(box.pool))


def test_a_folder_on_a_pool_is_not_a_source(box, monkeypatch):
    monkeypatch.setattr(config, "POOL_PATH", str(box.pool))
    with pytest.raises(mv.MoveRefused):
        mv.pair("app", "jellyfin", _real(box.pool))
    with pytest.raises(mv.MoveRefused):
        mv.pair("app", "jellyfin", str(box.data))  # not a pool


def test_the_compare_finds_every_difference(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    (a / "d").mkdir(parents=True)
    (a / "f").write_text("1")
    os.symlink("f", a / "l")
    shutil.copytree(a, b, symlinks=True)
    assert _same_tree(a, b) == 1
    os.remove(b / "l")
    os.symlink("d", b / "l")
    with pytest.raises(mv.MoveRefused, match="points elsewhere"):
        _same_tree(a, b)
    os.remove(b / "l")
    with pytest.raises(mv.MoveRefused, match="missing"):
        _same_tree(a, b)
    os.symlink("f", b / "l")
    shutil.rmtree(b / "d")
    (b / "d").write_text("")
    with pytest.raises(mv.MoveRefused, match="kind"):
        _same_tree(a, b)


def test_it_starts_only_when_asked_and_when_it_fits(box, monkeypatch):
    monkeypatch.setattr(mv.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(1 << 30, 0, 1 << 20))
    with pytest.raises(mv.MoveRefused, match="space"):
        mv.start(str(box.pool))
    monkeypatch.setattr(mv.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(100 << 30, 0, 100 << 30))

    class Now:
        def __init__(self, target, **_kw):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(mv.threading, "Thread", Now)
    res = mv.start(str(box.pool), owner="sam")
    assert res["job_id"] and not box.app.exists() and not (box.data / "vms").exists()
    with pytest.raises(mv.MoveRefused, match="Nothing"):
        mv.start(str(box.pool))


@pytest.mark.real_confirmations
def test_the_routes_where_the_page_calls_them(box, monkeypatch, client, auth_headers):
    from backend.hardware.pal import pool_registry

    monkeypatch.setattr(
        pool_registry, "find", lambda n: {"name": n, "mountpoint": str(box.pool)} if n == "tank" else None
    )
    url = "/api/storage/system-disk/move/{}"  # as frontend/src/components/system-disk-move.js calls it
    res = client.get(url.format("tank"), headers=auth_headers)
    assert res.status_code == 200 and res.json()["fits"] is True, res.text
    assert client.get(url.format("nope"), headers=auth_headers).status_code == 404
    assert client.post(url.format("tank"), headers=auth_headers, json={}).status_code == 428  # asks first
    assert box.app.is_dir()
    monkeypatch.setattr(mv, "plan", lambda pool: (_ for _ in ()).throw(mv.MoveRefused("no")))
    assert client.get(url.format("tank"), headers=auth_headers).status_code == 409


def test_the_routes_answer_a_refusal_with_409(box, monkeypatch):
    from fastapi import HTTPException

    from backend.api import storage
    from backend.hardware.pal import pool_registry

    monkeypatch.setattr(pool_registry, "find", lambda n: {"name": n, "mountpoint": str(box.pool)})
    monkeypatch.setattr(mv, "start", lambda pool, owner=None: (_ for _ in ()).throw(mv.MoveRefused("busy")))
    with pytest.raises(HTTPException) as e:
        storage.post_system_disk_move("tank", type("P", (), {"username": "sam"})())
    assert e.value.status_code == 409


def test_the_doors_record_moves_with_the_machines(box, monkeypatch, tmp_path):
    from backend import door, door_places

    monkeypatch.setattr(door_places, "PATH", str(tmp_path / "door" / "places.json"))
    monkeypatch.setattr(door_places, "FOLDER", str(tmp_path / "door"))
    monkeypatch.setattr(door_places, "checked", lambda kind, path: os.path.realpath(path) if kind == "vms" else "")
    monkeypatch.setattr(door, "inside", lambda: True)
    with pytest.raises(mv.MoveRefused):
        mv.place_here(_real(box.pool))  # the machines are not there yet
    os.makedirs(f"{_real(box.pool)}/vms")
    assert mv.place_here(_real(box.pool)) == f"{_real(box.pool)}/vms"
    assert door_places.recorded("vms") == f"{_real(box.pool)}/vms"
    with pytest.raises(ValueError):
        door_places.set_place("homes", "/etc")


# --- found in a trial on a test machine -------------------------------------------------------------------


def test_each_machine_gets_a_place_of_its_own_and_the_copy_takes_no_acl_from_the_pool(box, monkeypatch):
    """Copied into a pool with a default ACL, a disk read as r-- for the machines' group: each entry
    must have its source's rights, and each machine a subvolume or dataset as a new one gets."""
    acls = {}  # path -> {name: value}: the copy inherits the pool's default ACL, the source has none

    def get(path, name):
        return acls.get(os.path.realpath(path), {}).get(name)

    def drop(path, name):
        acls.get(os.path.realpath(path), {}).pop(name, None)

    def run(cmd, stoppable=True):
        box.ran.append(cmd)
        if cmd[0] == "cp":
            _cp(cmd[-2], cmd[-1])
            for top, dirs, files in os.walk(cmd[-1]):
                for e in [""] + dirs + files:
                    acls[os.path.realpath(os.path.join(top, e))] = {mv.ACLS[0]: b"group::r-x,mask::rw-"}

    monkeypatch.setattr(mv, "_acl", get)
    monkeypatch.setattr(mv, "_drop_acl", drop)
    monkeypatch.setattr(mv, "_run", run)
    pool = _real(box.pool)
    os.chmod(box.vm / "disk.qcow2", 0o660)
    mv.copy_here("vms", "vms", pool)
    disk = f"{pool}/vms/vm-1/disk.qcow2"
    assert get(disk, mv.ACLS[0]) is None and get(f"{pool}/vms/vm-1", mv.ACLS[0]) is None
    assert mv._rights(disk) == mv._rights(str(box.vm / "disk.qcow2"))  # as the machine's own disk was
    assert box.made == [f"{pool}/vms", f"{pool}/vms/vm-1"]  # the machines' folder and each machine's
    note = json.loads(Path(mv.mark_of(f"{pool}/vms")).read_text())
    assert {k: note[k] for k in ("done", "changed")} == {"done": True, "changed": ["vm-1/disk.qcow2"]}
    assert note["seen"] == {"vm-1/disk.qcow2": _stamp(box.vm / "disk.qcow2")}  # the source as it was


def test_the_compare_checks_owners_rights_and_acls(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    (a / "disk").write_text("x")
    shutil.copytree(a, b)
    os.chmod(b / "disk", 0o600)
    os.chmod(a / "disk", 0o660)
    with pytest.raises(mv.MoveRefused, match="rights"):
        _same_tree(a, b)
    os.chmod(b / "disk", 0o660)
    monkeypatch.setattr(mv, "_acl", lambda p, n: b"acl" if _real(p).startswith(_real(b)) and n == mv.ACLS[0] else None)
    with pytest.raises(mv.MoveRefused, match="rights"):
        _same_tree(a, b)
    assert _same_tree(a, a) == 1


@pytest.mark.skipif(not hasattr(os, "getxattr") or not shutil.which("setfacl"), reason="Linux ACL tools")
def test_a_real_default_acl_on_the_pool_is_not_carried_into_the_copy(tmp_path):
    import subprocess

    src, pool = tmp_path / "src", tmp_path / "pool"
    (src / "vm-1").mkdir(parents=True)
    (src / "vm-1" / "disk.qcow2").write_text("disk")
    os.chmod(src / "vm-1" / "disk.qcow2", 0o660)
    pool.mkdir()
    if subprocess.run(["setfacl", "-d", "-m", "g::r-x,m::rwx", str(pool)], check=False).returncode:
        pytest.skip("this file system keeps no ACLs")
    copy = pool / "vms"
    copy.mkdir()
    subprocess.run(["cp", "-a", "--", str(src / "vm-1"), str(copy / "vm-1")], check=True)
    with _open(src) as x, _open(copy) as y:
        mv.unshare_acls(x, y)
    assert mv._rights(str(copy / "vm-1" / "disk.qcow2")) == mv._rights(str(src / "vm-1" / "disk.qcow2"))
    assert _same_tree(src, copy) == 4


def test_a_running_machine_stops_the_whole_move_before_anything_moves(box, monkeypatch):
    box.running.add("vm-1")
    with pytest.raises(mv.MoveRefused, match="Den"):
        mv.start(str(box.pool))
    assert box.app.is_dir() and box.docker.containers["jellyfin"]["running"] is True
    assert not os.path.exists(mv.journal_file()) and not box.ran
    assert mv.plan(str(box.pool))["items"][0]["running"] == ["Den"]


def test_kibotos_own_compose_file_follows_the_folder_and_goes_back_with_a_rollback(box):
    old = str(box.app)
    compose = f"services:\n  jellyfin:\n    volumes:\n      - {old}:/config\n      - {old}/cache:/cache:ro\n      - {old}x:/other\n"
    (box.app / "docker-compose.yml").write_text(compose)
    (box.app / ".env").write_text(f"CONFIG={old}\n")
    pool = _real(box.pool)
    new = f"{pool}/appdata/jellyfin"
    box.docker.fail_remake = True
    doc = {"pool": pool, "items": [{"kind": "app", "name": "jellyfin", "state": "planned"}]}
    assert mv._go(doc)  # did not start at its new place: rolled back
    assert (box.app / "docker-compose.yml").read_text() == compose and not os.path.exists(new)
    assert not os.path.exists(mv.mark_of(new))  # the changed copy went too
    box.docker.fail_remake = False
    doc = {"pool": pool, "items": [{"kind": "app", "name": "jellyfin", "state": "planned"}]}
    assert mv._go(doc) == []
    moved = Path(f"{new}/docker-compose.yml").read_text()
    assert f"- {new}:/config" in moved and f"- {new}/cache:/cache:ro" in moved and f"- {old}x:/other" in moved
    assert Path(f"{new}/.env").read_text() == f"CONFIG={new}\n"
    assert not box.app.exists() and not os.path.exists(mv.mark_of(new))


def test_only_the_files_the_move_may_change_are_left_out_of_the_compare(box):
    pool = _real(box.pool)
    new = f"{pool}/appdata/jellyfin"
    shutil.copytree(box.app, new)
    (box.pool / "appdata" / "jellyfin" / "config.xml").write_text("someone else's")
    _note(new, True, ["config.xml", "docker-compose.yml"])
    assert mv._skip("app", _noted(new)) == frozenset({"docker-compose.yml"})
    assert mv.drop_here("app", "jellyfin", pool, "new").endswith("config.xml differs in the copy.")  # it stays
    _note(new, False)
    assert mv._skip("app", _noted(new)) == frozenset()


def test_a_cut_off_machines_copy_is_removed_only_when_all_it_holds_came_from_the_source(box):
    pool = _real(box.pool)
    dst = f"{pool}/vms"
    os.makedirs(f"{dst}/vm-1")
    (box.pool / "vms" / "vm-1" / "disk.qcow2").write_bytes(b"QFI")  # half copied
    _note(dst, False)
    assert mv.drop_here("vms", "vms", pool, "new") is True and not os.path.exists(dst)
    os.makedirs(f"{dst}/vm-9")
    _note(dst, False)
    said = mv.drop_here("vms", "vms", pool, "new")
    assert said.endswith("holds something the source has not: vm-9") and os.path.isdir(f"{dst}/vm-9")
    with pytest.raises(mv.MoveRefused, match="not on the pool"):
        mv.drop_here("vms", "vms", pool, "old")  # not done: the source stays
    shutil.rmtree(dst)
    os.makedirs(f"{dst}/vm-1")
    _note(dst, False)
    mv.copy_here("vms", "vms", pool)  # a copy cut off before is removed first, then made again
    assert os.path.isfile(f"{dst}/vm-1/disk.qcow2") and _noted(dst)["done"] is True


def test_a_copy_that_fails_removes_what_it_made(box, monkeypatch):
    pool = _real(box.pool)

    def broken(cmd, stoppable=True):
        if cmd[0] == "cp":
            raise RuntimeError("cp failed: no room")

    monkeypatch.setattr(mv, "_run", broken)
    with pytest.raises(RuntimeError):
        mv.copy_here("vms", "vms", pool)
    assert not os.path.exists(f"{pool}/vms") and not os.path.exists(mv.mark_of(f"{pool}/vms"))
    with pytest.raises(RuntimeError):
        mv.copy_here("app", "jellyfin", pool)
    assert not os.path.exists(f"{pool}/appdata/jellyfin{mv.PART}")
    assert not mv._COPYING.locked()


def test_a_copy_left_running_by_a_restart_is_stopped_before_the_rollback(monkeypatch):
    import threading

    assert mv.halt_here() == {"stopped": False}
    monkeypatch.setattr(mv, "_run", REAL_RUN)
    seen = []

    def copying():
        with mv._COPYING:
            try:
                mv._run(["sleep", "30"])
            except mv.MoveRefused as e:
                seen.append(str(e))

    t = threading.Thread(target=copying)
    t.start()
    for _ in range(200):
        if mv._PROCS:
            break
        threading.Event().wait(0.01)
    assert mv.halt_here() == {"stopped": True}
    t.join(5)
    assert seen == ["The copy was stopped."] and not mv._PROCS and not mv._HALT.is_set()


def test_settle_stops_the_doors_copy_first_and_says_so(box, monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(mv, "halt_here", lambda: calls.append("halt") or {"stopped": True})
    mv._write(
        {
            "pool": _real(box.pool),
            "items": [
                {
                    "kind": "app",
                    "name": "jellyfin",
                    "state": "stopped",
                    "containers": ["jellyfin"],
                    "running": ["jellyfin"],
                    "remade": [],
                }
            ],
        }
    )
    box.docker.containers["jellyfin"]["running"] = False
    with caplog.at_level("WARNING"):
        assert mv.settle() == []
    assert calls == ["halt"] and "stopped" in caplog.text
    assert box.docker.containers["jellyfin"]["running"] is True and not os.path.exists(mv.journal_file())


def test_a_copy_that_cant_be_stopped_leaves_the_journal_and_no_new_move_starts(box, monkeypatch):
    def stuck():
        raise RuntimeError("The copy under way did not stop.")

    monkeypatch.setattr(mv, "halt_here", stuck)
    journal = {"pool": _real(box.pool), "items": [{"kind": "app", "name": "jellyfin", "state": "copied"}]}
    mv._write(journal)
    assert mv.settle() == ["The copy under way did not stop."]
    with pytest.raises(mv.MoveRefused, match="cut off before"):
        mv.start(str(box.pool))
    assert mv._journal() == journal


def test_without_docker_the_apps_wait_and_the_rest_can_move(box, monkeypatch):
    from backend import docker_client

    def gone(*a, **k):
        raise RuntimeError("Docker socket not reachable")

    monkeypatch.setattr(docker_client, "docker_request", gone)
    items = mv.plan(str(box.pool))["items"]
    assert [i["problem"] for i in items if i["kind"] == "app"] == ["Docker did not answer: apps can't be moved now."]
    assert all(not i["problem"] for i in items if i["kind"] != "app")


def test_the_door_does_not_trip_over_a_caller_that_went_away(monkeypatch, caplog):
    from backend.services import host_door

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def settimeout(self, t):
            pass

        def recv(self, n):
            return b'{"op": "sysmove.copy", "args": {}}\n'

        def sendall(self, data):
            raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr(host_door, "peer_uid", lambda conn: 999)
    monkeypatch.setattr(host_door, "handle", lambda request, uid: {"ok": True, "result": {}})
    with caplog.at_level("WARNING"):
        host_door._serve_one(Conn(), {999})
    assert "sysmove.copy finished after its caller had gone" in caplog.text


def test_the_compose_rewrite_takes_either_form_of_the_old_path_and_nothing_longer(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(
        "- /mnt/storage/appdata/den:/a\n- /var/lib/kiboto/storage/appdata/den/x:/b\n"
        "- /mnt/storage/appdata/denx:/c\n- '/var/lib/kiboto/storage/appdata/den'\n"
    )
    olds = ["/var/lib/kiboto/storage/appdata/den", "/mnt/storage/appdata/den"]
    assert _compose(tmp_path, olds, "/mnt/storage/tank/appdata/den") == ["docker-compose.yml"]
    assert (tmp_path / "docker-compose.yml").read_text() == (
        "- /mnt/storage/tank/appdata/den:/a\n- /mnt/storage/tank/appdata/den/x:/b\n"
        "- /mnt/storage/appdata/denx:/c\n- '/mnt/storage/tank/appdata/den'\n"
    )
    assert _compose(tmp_path, olds, "/elsewhere") == []  # nothing left to change


def test_an_app_folder_is_found_by_either_path_docker_holds(box, monkeypatch, tmp_path):
    link = tmp_path / "linked"
    os.symlink(box.storage, link)
    monkeypatch.setattr(config, "POOL_PATH", str(link))
    box.docker.add("jellyfin", str(link / "appdata" / "jellyfin"))  # Docker holds the path through the link
    doc = {"pool": _real(box.pool), "items": [{"kind": "app", "name": "jellyfin", "state": "planned"}]}
    assert mv._go(doc) == []
    assert box.docker.containers["jellyfin"]["source"] == f"{_real(box.pool)}/appdata/jellyfin"
    assert not box.app.exists()


def test_the_old_folder_stays_while_anything_still_uses_it(box, monkeypatch):
    real = mv._containers_using
    calls = []

    def using(src):
        calls.append(src)
        found = real(src)
        return found if len(calls) == 1 else [{"name": "late-comer", "running": True}]

    monkeypatch.setattr(mv, "_containers_using", using)
    doc = {"pool": _real(box.pool), "items": [{"kind": "app", "name": "jellyfin", "state": "planned"}]}
    mv._write(doc)
    problems = mv._go(doc)
    assert problems and "late-comer" in problems[0]
    assert box.app.is_dir() and doc["items"][0]["state"] == "switched"  # finished at the next start
    assert os.path.exists(mv.journal_file())


def test_the_compose_rewrite_never_writes_through_a_link_the_app_folder_holds(box, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("someone else's file\n")
    os.symlink(outside, box.app / ("docker-compose.yml" + mv.PART))  # named like the old temporary file
    (box.app / "docker-compose.yml").write_text(f"volumes:\n  - {box.app}:/config\n")
    pool = _real(box.pool)
    assert mv.copy_here("app", "jellyfin", pool)["changed"] == ["docker-compose.yml"]
    new = f"{pool}/appdata/jellyfin"
    assert outside.read_text() == "someone else's file\n"
    assert Path(f"{new}/docker-compose.yml").read_text() == f"volumes:\n  - {new}:/config\n"
    assert os.path.islink(f"{new}/docker-compose.yml{mv.PART}")  # copied as the link it was
    assert not [n for n in os.listdir(new) if n.startswith(".kiboto-compose-")]


def test_a_compose_rewrite_that_fails_leaves_no_new_file_behind(tmp_path, monkeypatch):
    (tmp_path / "compose.yml").write_text("- /mnt/storage/appdata/den:/a\n")
    os.chmod(tmp_path / "compose.yml", 0o640)

    def refuse(a, b, **_at):
        raise OSError("disk full")

    monkeypatch.setattr(mv.os, "replace", refuse)
    with pytest.raises(OSError, match="disk full"):
        _compose(tmp_path, ["/mnt/storage/appdata/den"], "/mnt/storage/tank/appdata/den")
    assert sorted(os.listdir(tmp_path)) == ["compose.yml"]
    assert (tmp_path / "compose.yml").read_text() == "- /mnt/storage/appdata/den:/a\n"


def test_the_rewritten_compose_file_keeps_its_mode(tmp_path):
    (tmp_path / "compose.yml").write_text("- /mnt/storage/appdata/den:/a\n")
    os.chmod(tmp_path / "compose.yml", 0o640)
    _compose(tmp_path, ["/mnt/storage/appdata/den"], "/mnt/storage/tank/appdata/den")
    assert oct(os.stat(tmp_path / "compose.yml").st_mode & 0o777) == "0o640"
    assert (tmp_path / "compose.yml").read_text() == "- /mnt/storage/tank/appdata/den:/a\n"


@pytest.mark.parametrize("where", ["appdata", "appdata/jellyfin"])
def test_an_app_is_never_copied_through_a_link_on_the_pool(box, tmp_path, where):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (box.pool / where).parent.mkdir(parents=True, exist_ok=True)
    os.symlink(elsewhere, box.pool / where)
    pool = _real(box.pool)
    with pytest.raises(mv.MoveRefused, match="is a link"):
        mv.copy_here("app", "jellyfin", pool)
    (elsewhere / "theirs").write_text("not Kiboto's")
    assert mv.drop_here("app", "jellyfin", pool, "new") is False  # a rollback deletes nothing through it
    assert os.listdir(elsewhere) == ["theirs"] and box.app.is_dir()


def test_machines_and_images_are_never_copied_through_a_link_on_the_pool(box, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, box.pool / "vms")
    pool = _real(box.pool)
    for kind, name in (("vms", "vms"), ("isos", "storage")):
        with pytest.raises(mv.MoveRefused, match="is a link"):
            mv.copy_here(kind, name, pool)
        with pytest.raises(mv.MoveRefused, match="is a link"):
            mv.drop_here(kind, name, pool, "old")
    with pytest.raises(mv.MoveRefused, match="is a link"):
        mv.place_here(pool)
    assert os.listdir(elsewhere) == [] and (box.vm / "disk.qcow2").is_file()


def test_the_way_down_is_checked_from_the_pools_top(tmp_path):
    pool = tmp_path / "tank"
    (pool / "appdata").mkdir(parents=True)
    mv._plain_way(str(pool), _real(pool / "appdata" / "den"))  # not there yet: fine
    for dst in (_real(pool), _real(tmp_path / "other")):
        with pytest.raises(mv.MoveRefused):
            mv._plain_way(str(pool), dst)


def test_backing_file_names_are_followed_only_inside_the_copy(tmp_path, monkeypatch):
    from backend.services import vm_tools

    src, copy = _real(tmp_path / "old"), _real(tmp_path / "copy")
    outside = tmp_path / "outside"
    (outside / "d").mkdir(parents=True)
    (outside / "d" / "base.qcow2").write_bytes(b"QFI\xfbx")
    os.makedirs(f"{copy}/vm-1")
    Path(f"{copy}/vm-1/base.qcow2").write_bytes(b"QFI\xfbbase")
    Path(f"{copy}/vm-1/raw.img").write_bytes(b"raw")
    os.symlink(outside / "d", f"{copy}/linked")  # a folder link copied from the source
    os.mkfifo(f"{copy}/vm-1/pipe")
    for n in ("good", "escape", "via-link", "pipe-ref", "raw-ref"):
        Path(f"{copy}/vm-1/{n}.qcow2").write_bytes(b"QFI\xfbchild")
    os.symlink(outside / "d" / "base.qcow2", f"{copy}/vm-1/link.qcow2")
    refs = {
        "good": f"{src}/vm-1/base.qcow2",
        "escape": f"{src}/../outside/d/base.qcow2",
        "via-link": f"{src}/linked/base.qcow2",
        "pipe-ref": f"{src}/vm-1/pipe",
        "raw-ref": f"{src}/vm-1/raw.img",
        "link": f"{src}/vm-1/base.qcow2",
    }
    seen = []

    def header_refs(p):
        seen.append(os.path.basename(p))
        stem = os.path.basename(p).removesuffix(".qcow2")
        return [("backing", refs[stem])] if stem in refs else []

    monkeypatch.setattr(vm_tools, "header_refs", header_refs)
    ran = []
    monkeypatch.setattr(mv, "_run", lambda cmd, stoppable=True: ran.append(cmd))
    with _open(copy) as folder:
        renamed = mv._rebase(folder, src, "/new")
    assert sorted(renamed) == ["vm-1/good.qcow2", "vm-1/raw-ref.qcow2"]
    assert [(c[c.index("-F") + 1], c[-2]) for c in sorted(ran, key=lambda c: c[-1])] == [
        ("qcow2", "/new/vm-1/base.qcow2"),
        ("raw", "/new/vm-1/raw.img"),
    ]
    assert "link.qcow2" not in seen and "pipe" not in seen  # a link or a pipe is never opened


# --- every folder is checked against the root it must be under (code scanning) ---------------------------


def test_a_folder_outside_its_root_is_refused(tmp_path):
    root = str(tmp_path / "root")
    assert mv._inside(f"{root}/a//b/./c", root) == f"{root}/a/b/c"
    for path in (root, f"{root}/", f"{root}/../other", f"{root}/a/../../other", f"{root}x/a", "/etc"):
        with pytest.raises(mv.MoveRefused):
            mv._inside(path, root)


def test_the_pool_is_the_folder_the_list_of_pools_names(box):
    pool = _real(box.pool)
    assert mv._pool_here(f"{box.pool}/") == pool and mv._pool_here(f"{box.storage}/x/../tank") == pool
    for wrong in ("", str(box.storage), f"{pool}/vms", "/etc"):
        with pytest.raises(mv.MoveRefused, match="not a storage pool"):
            mv._pool_here(wrong)
    assert mv.pair("app", "jellyfin", f"{box.pool}/") == (_real(box.app), f"{pool}/appdata/jellyfin")


@pytest.mark.parametrize("pool", ["", "/etc", "storage", "storage/tank/vms"])
def test_every_door_operation_refuses_a_place_that_is_not_a_pool(box, pool):
    where = str(box.storage / pool.removeprefix("storage/")) if pool.startswith("storage") else pool
    with pytest.raises(mv.MoveRefused, match="not a storage pool"):
        mv.copy_here("app", "jellyfin", where)
    with pytest.raises(mv.MoveRefused, match="not a storage pool"):
        mv.drop_here("app", "jellyfin", where, "old")
    with pytest.raises(mv.MoveRefused, match="not a storage pool"):
        mv.place_here(where)
    with pytest.raises(mv.MoveRefused, match="not a storage pool"):
        mv.plan(where)
    assert box.app.is_dir() and not box.ran and os.listdir(box.pool) == []


# --- a move where nothing could be copied leaves nothing behind (MV-1) ------------------------------------


def _at_once(monkeypatch):
    class Now:
        def __init__(self, target, **_kw):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(mv.threading, "Thread", Now)


def test_a_move_where_every_item_is_refused_rolls_back_and_clears_the_journal(box, tmp_path, monkeypatch, caplog):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, box.pool / "vms")
    os.symlink(elsewhere, box.pool / "appdata")
    _at_once(monkeypatch)
    with caplog.at_level("WARNING"):
        mv.start(str(box.pool))
    assert not os.path.exists(mv.journal_file())
    assert "could not be rolled back" not in caplog.text and "is a link" in caplog.text
    assert os.listdir(elsewhere) == [] and (box.vm / "disk.qcow2").is_file() and box.app.is_dir()
    assert (box.storage / "isos" / "d.iso").is_file() and box.docker.containers["jellyfin"]["running"] is True
    assert mv.plan(str(box.pool))["items"]  # all still there to move once the links are gone


def test_an_item_no_copy_was_asked_for_rolls_back_without_the_door(box, monkeypatch):
    asked = []
    real_via = mv._via
    monkeypatch.setattr(mv, "_via", lambda op, here, **kw: asked.append(op) or real_via(op, here, **kw))
    box.running.add("vm-1")  # started after the plan: the machines' step stops before any copy
    doc = {"pool": _real(box.pool), "items": [{"kind": "vms", "name": "vms", "state": "planned", "copying": False}]}
    mv._write(doc)
    assert "started" in mv._go(doc)[0]
    assert asked == [] and doc["items"][0]["state"] == "rolled_back" and not os.path.exists(mv.journal_file())


def test_a_journal_from_before_still_has_its_copy_removed(box, monkeypatch):
    asked = []
    monkeypatch.setattr(mv, "_via", lambda op, here, **kw: asked.append((op, kw.get("which"))))
    doc = {"pool": _real(box.pool), "items": [{"kind": "isos", "name": "storage", "state": "planned"}]}
    mv._write(doc)
    assert mv.settle() == []
    assert ("sysmove.drop", "new") in asked and not os.path.exists(mv.journal_file())


def test_the_copy_is_written_down_before_the_door_is_asked(box, monkeypatch):
    seen = []
    monkeypatch.setattr(mv, "_via", lambda op, here, **kw: seen.append((op, mv._journal()["items"][0].get("copying"))))
    doc = {
        "pool": _real(box.pool),
        "items": [{"kind": "isos", "name": "storage", "state": "planned", "copying": False}],
    }
    mv._write(doc)
    mv._go(doc)
    assert seen[0] == ("sysmove.copy", True)


# --- the source is looked over again before it goes; nothing new while the move runs (OS10-STORAGE-1) ----


def test_a_machine_made_after_the_compare_keeps_the_old_folder(box, monkeypatch):
    real_rewrite = mv.rewrite_machines

    def meanwhile(old, new):  # between the compare and the switch-over, a new machine on the system disk
        (box.data / "vms" / "vm-2").mkdir()
        (box.data / "vms" / "vm-2" / "disk.qcow2").write_bytes(b"QFI\xfbnew")
        real_rewrite(old, new)

    monkeypatch.setattr(mv, "rewrite_machines", meanwhile)
    doc = {"pool": _real(box.pool), "items": [{"kind": "vms", "name": "vms", "state": "planned", "copying": False}]}
    mv._write(doc)
    problems = mv._go(doc)
    assert problems and "vm-2 changed after it was copied: the source stays." in problems[0]
    assert (box.data / "vms" / "vm-2" / "disk.qcow2").read_bytes() == b"QFI\xfbnew" and box.vm.is_dir()
    assert doc["items"][0]["state"] == "switched" and os.path.exists(mv.journal_file())


def test_the_recheck_finds_a_file_written_after_the_copy(box):
    pool = _real(box.pool)
    mv.copy_here("vms", "vms", pool)
    dst = f"{pool}/vms"
    assert _changed("vms", box.data / "vms", dst) == ""
    base = box.vm / "base.qcow2"
    st = os.stat(base)
    os.utime(base, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))  # written meanwhile, same size
    assert _changed("vms", box.data / "vms", dst) == "vm-1/base.qcow2"
    with pytest.raises(mv.MoveRefused, match="changed after it was copied"):
        mv.drop_here("vms", "vms", pool, "old")
    assert base.is_file()
    os.utime(base, ns=(st.st_atime_ns, st.st_mtime_ns))
    os.remove(f"{dst}/vm-1/base.qcow2")
    os.symlink("elsewhere", f"{dst}/vm-1/base.qcow2")
    assert _changed("vms", box.data / "vms", dst) == "vm-1/base.qcow2"  # another kind
    os.remove(f"{dst}/vm-1/base.qcow2")
    assert _changed("vms", box.data / "vms", dst) == "vm-1/base.qcow2"  # missing


def test_a_file_the_move_changed_is_held_to_how_it_was_when_copied(box):
    pool = _real(box.pool)
    mv.copy_here("vms", "vms", pool)
    dst, disk = f"{pool}/vms", box.vm / "disk.qcow2"
    with open(f"{dst}/vm-1/disk.qcow2", "ab") as f:  # the backing file's new name, as qemu-img writes it
        f.write(b"/new/place")
    assert _changed("vms", box.data / "vms", dst) == ""
    disk.write_bytes(b"QFI\xfbchild+snapshot")  # a snapshot taken at the source meanwhile
    assert _changed("vms", box.data / "vms", dst) == "vm-1/disk.qcow2"
    note = json.loads(Path(mv.mark_of(dst)).read_text())
    note.pop("seen")  # a note written before sizes were kept: that file is left out, as before
    Path(mv.mark_of(dst)).write_text(json.dumps(note))
    assert _changed("vms", box.data / "vms", dst) == ""


def test_links_compare_by_where_they_point(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    os.symlink("one", a / "l")
    os.symlink("two", b / "l")
    assert _changed("app", a, b) == "l"
    os.remove(b / "l")
    os.symlink("one", b / "l")
    assert _changed("app", a, b) == ""


def test_a_file_system_with_whole_seconds_counts_as_the_same_time():
    t = 1_900_000_000_123_456_789
    assert mv._same_time(t, t) and mv._same_time(t, 1_900_000_000_000_000_000)
    assert not mv._same_time(t, t + 1) and not mv._same_time(t, 1_900_000_001_000_000_000)


def test_a_move_under_way_includes_settling_one_cut_off(box, monkeypatch):
    seen = []
    monkeypatch.setattr(mv, "_settle", lambda doc: seen.append(mv.under_way()) or [])
    assert mv.under_way() is False
    mv._write({"pool": _real(box.pool), "items": [{"kind": "isos", "name": "storage", "state": "switched"}]})
    assert mv.settle() == [] and seen == [True] and mv.under_way() is False


def _vm_routes():
    return [
        ("post", "/api/vms", {}),
        ("post", "/api/vms/vm-1/clone", {"name": "copy"}),
        ("post", "/api/vms/import", {"path": "/x/y.qcow2"}),
        ("post", "/api/vms/vm-1/snapshots", {"name": "s"}),
        ("post", "/api/vms/vm-1/snapshots/s/revert", {}),
        ("delete", "/api/vms/vm-1/snapshots/s", None),
        ("post", "/api/vms/backups/b-1/restore", {}),
        ("post", "/api/vms/isos/upload?filename=d.iso", None),
        ("post", "/api/vms/catalog/debian/download", None),
    ]


@pytest.mark.real_confirmations
def test_machines_are_not_made_or_changed_while_the_move_runs(monkeypatch, client, auth_headers):
    from backend.hardware.pal import system_disk

    monkeypatch.setattr(system_disk, "waits_for_pool", lambda: False)
    monkeypatch.setattr(mv, "_BUSY", {"job-1"})
    for method, url, body in _vm_routes():
        kw = {"json": body} if body is not None else {}
        res = getattr(client, method)(url, headers=auth_headers, **kw)
        assert res.status_code == 409, (url, res.text)
        assert res.json()["error"] == "sysmove_under_way", (url, res.text)
    monkeypatch.setattr(mv, "_BUSY", set())
    res = client.post("/api/vms", headers=auth_headers, json={})
    assert res.status_code == 422, res.text  # no move: the request itself is looked at


def test_a_disk_is_not_grown_while_the_move_runs(monkeypatch):
    from backend.api import vms as route
    from backend.errors import ApiError
    from backend.services import vm_qemu

    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [{"id": "vm-1", "name": "Den", "disk_size_gb": 8}])
    monkeypatch.setattr(mv, "_BUSY", {"job-1"})
    req = route.VmDiskResizeRequest(new_size_gb=16)
    with pytest.raises(ApiError) as e:
        route.resize_vm_disk("vm-1", req, type("P", (), {"username": "sam"})())
    assert e.value.status_code == 409 and e.value.text == {"msg_key": "srv.sysmove_under_way", "params": {}}


def test_a_scheduled_snapshot_waits_while_its_machine_moves(monkeypatch):
    from backend.services import vm_snapshots, vm_store

    monkeypatch.setattr(vm_snapshots, "list_schedules", lambda: {"vm-1": {"enabled": True}})
    monkeypatch.setattr(vm_snapshots, "is_schedule_due", lambda s, ts: True)
    monkeypatch.setattr(vm_snapshots, "_write_last", lambda done: None)
    monkeypatch.setattr(vm_store, "MOVING", {"vm-1"})
    made = []
    out = vm_snapshots.run_due_schedules(
        now=1_900_000_000.0,
        vms_loader=lambda: [{"id": "vm-1", "disk_path": "/nowhere/disk.qcow2"}],
        running_checker=lambda vm_id: False,
        snapshot_fn=lambda *a, **kw: made.append(a) or {},
    )
    assert out == [{"vm_id": "vm-1", "ok": False, "status": "waiting"}] and made == []


# --- an image put in the old folder during the move goes to the pool too (OS10-STORAGE-10) ----------------


def test_an_image_uploaded_during_the_move_is_brought_to_the_pool(box, monkeypatch):
    real_rewrite = mv.rewrite_machines

    def meanwhile(old, new):  # uploaded after the copy, then a machine pointed at it
        (box.storage / "isos" / "new.iso").write_bytes(b"new image")
        real_rewrite(old, new)

    monkeypatch.setattr(mv, "rewrite_machines", meanwhile)
    doc = {
        "pool": _real(box.pool),
        "items": [{"kind": "isos", "name": "storage", "state": "planned", "copying": False}],
    }
    mv._write(doc)
    assert mv._go(doc) == []
    pool = _real(box.pool)
    assert Path(f"{pool}/vms/isos/new.iso").read_bytes() == b"new image" and os.path.isfile(f"{pool}/vms/isos/d.iso")
    assert not (box.storage / "isos").exists() and not os.path.exists(f"{pool}/vms/isos{mv.PART}")
    assert not os.path.exists(mv.journal_file())


def test_a_brought_image_that_differs_leaves_the_old_folder(box, monkeypatch):
    pool = _real(box.pool)
    mv.copy_here("isos", "storage", pool)
    (box.storage / "isos" / "new.iso").write_bytes(b"new image")

    def bad_copy(cmd, stoppable=True):
        _cp(cmd[-2], cmd[-1])
        Path(cmd[-1]).write_bytes(b"new imagX")

    monkeypatch.setattr(mv, "_run", bad_copy)
    with pytest.raises(mv.MoveRefused, match="differs"):
        mv.drop_here("isos", "storage", pool, "old")
    assert (box.storage / "isos" / "new.iso").is_file() and not os.path.exists(f"{pool}/vms/isos/new.iso")
    assert not os.path.exists(f"{pool}/vms/isos{mv.PART}") and not mv._COPYING.locked()


def test_images_are_not_brought_while_another_copy_runs(box):
    pool = _real(box.pool)
    mv.copy_here("isos", "storage", pool)
    (box.storage / "isos" / "new.iso").write_bytes(b"new image")
    with mv._COPYING, pytest.raises(mv.MoveRefused, match="under way"):
        mv.drop_here("isos", "storage", pool, "old")
    assert (box.storage / "isos" / "new.iso").is_file()
    assert _bring(box.storage / "isos", f"{pool}/vms") == ["new.iso"]
    assert _bring(box.storage / "isos", f"{pool}/vms") == []  # nothing left to bring


def test_a_folder_of_images_is_brought_whole(box):
    pool = _real(box.pool)
    mv.copy_here("isos", "storage", pool)
    (box.storage / "isos" / "set").mkdir()
    (box.storage / "isos" / "set" / "a.iso").write_bytes(b"a")
    assert mv.drop_here("isos", "storage", pool, "old") is True
    assert Path(f"{pool}/vms/isos/set/a.iso").read_bytes() == b"a" and not (box.storage / "isos").exists()


def _apps_on_fast(box, monkeypatch):
    """A second pool, "fast", that the apps keep their data on (apps_place), beside the chosen tank."""
    from backend.services import apps_place

    fast = box.storage / "fast"
    fast.mkdir()
    monkeypatch.setattr(mv, "_pools_here", lambda: [_real(box.pool), _real(fast)])
    monkeypatch.setattr(apps_place, "root", lambda: (str(fast / "appdata"), True))
    return fast


def test_apps_always_go_to_the_apps_pool_whatever_pool_is_chosen(box, monkeypatch):
    """STORAGE-7: an app moved anywhere else would be outside the apps' backups and update copies."""
    fast = _apps_on_fast(box, monkeypatch)
    p = mv.plan(str(box.pool))
    app = next(i for i in p["items"] if i["kind"] == "app")
    assert app["pool"] == _real(fast) and p["apps_pool"] == _real(fast)
    assert p["apps_needed_bytes"] == app["bytes"] and p["needed_bytes"] < sum(i["bytes"] for i in p["items"])
    with pytest.raises(mv.MoveRefused, match=r"Apps move only to the apps' pool \(fast\)"):
        mv.pair("app", "jellyfin", _real(box.pool))  # the door's own check too
    assert mv.pair("app", "jellyfin", _real(fast))[1] == os.path.join(_real(fast), "appdata", "jellyfin")

    class Now:
        def __init__(self, target, **_kw):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(mv.threading, "Thread", Now)
    mv.start(str(box.pool), owner="sam")
    assert (fast / "appdata" / "jellyfin" / "config.xml").is_file() and not (box.pool / "appdata").exists()
    assert (box.pool / "vms" / "vm-1").is_dir()  # the machines went to the pool chosen
    assert box.docker.containers["jellyfin"]["source"] == os.path.join(_real(fast), "appdata", "jellyfin")


def test_the_apps_pool_needs_room_for_the_apps(box, monkeypatch):
    fast = _apps_on_fast(box, monkeypatch)
    small = shutil._ntuple_diskusage(1 << 30, 0, 1 << 20)
    big = shutil._ntuple_diskusage(100 << 30, 0, 100 << 30)
    monkeypatch.setattr(mv.shutil, "disk_usage", lambda p: small if p == _real(fast) else big)
    assert mv.plan(str(box.pool))["fits"] is False


def test_without_an_apps_pool_the_apps_wait_and_the_rest_can_move(box, monkeypatch):
    from backend.services import apps_place

    monkeypatch.setattr(apps_place, "root", lambda: ("/nowhere/appdata", False))
    items = mv.plan(str(box.pool))["items"]
    assert next(i for i in items if i["kind"] == "app")["problem"] == mv.NO_APPS_POOL
    assert next(i for i in items if i["kind"] == "vms")["problem"] == ""


def test_the_pool_list_names_the_apps_pool_for_the_card(box, monkeypatch):
    from backend.api import storage
    from backend.hardware.pal import pool_registry

    fast = _apps_on_fast(box, monkeypatch)
    monkeypatch.setattr(pool_registry, "load", lambda: [{"name": "Fast", "mountpoint": str(fast)}])
    assert storage._with_apps_pool({"apps": ["jellyfin"]}) == {"apps": ["jellyfin"], "apps_pool": "Fast"}
    assert storage._with_apps_pool({"vms": 1}) == {"vms": 1}
    monkeypatch.setattr(mv, "_pools_here", lambda: [])
    assert storage._with_apps_pool({"apps": ["jellyfin"]}) == {"apps": ["jellyfin"]}
