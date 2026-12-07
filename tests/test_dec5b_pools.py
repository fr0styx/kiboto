"""Every pool is mounted without set-user-ID files or device nodes (DOOR-19), and nothing in the app
catalog needs either on a pool."""

import os

import pytest

from backend.hardware.pal import pool_registry as reg
from backend.hardware.pal_storage import GenericLinuxStorageAdapter
from backend.services import catalog_templates


class Tools:
    """Pretend tools: `answers` maps the start of a command to (code, out, err); the rest succeed."""

    def __init__(self):
        self.ran = []
        self.answers = {}

    def __call__(self, cmd, **_kw):
        self.ran.append(cmd)
        for start, answer in self.answers.items():
            if " ".join(cmd).startswith(start):
                return answer
        return 0, "", ""

    def did(self, start):
        return [c for c in self.ran if " ".join(c).startswith(start)]


@pytest.fixture
def tools(monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "POOL_PATH", "/")
    return Tools()


def _row(tmp_path, name="media", fs="btrfs", uuid="u-1", **more):
    return reg.record(name, fs, "single", uuid, [str(tmp_path / "drive-a")], str(tmp_path / "pools" / name), **more)


def test_the_options_always_carry_nosuid_and_nodev():
    assert reg.safe_options() == "nosuid,nodev"
    assert reg.safe_options("compress=zstd:1,noatime") == "compress=zstd:1,noatime,nosuid,nodev"
    assert reg.safe_options("noatime,nodev") == "noatime,nodev,nosuid"


def test_a_pool_brought_back_is_mounted_safe(tmp_path, tools):
    row = _row(tmp_path, options="noatime")
    assert reg.bring_back(row, tools) == ""
    assert tools.did("mount")[-1][:3] == ["mount", "-o", "noatime,nosuid,nodev"]


def test_a_zfs_pool_gets_its_properties_once(tmp_path, tools):
    row = _row(tmp_path, name="tank", fs="zfs", uuid="42")
    tools.answers["zpool get"] = (1, "", "no such pool")  # not there: imported
    tools.answers["zfs get -H -o property,value setuid,devices"] = (0, "setuid\ton\ndevices\ton\n", "")
    assert reg.bring_back(row, tools) == ""
    assert tools.did("zfs set") == [["zfs", "set", "setuid=off", "devices=off", "tank"]]
    tools.answers["zfs get -H -o property,value setuid,devices"] = (0, "setuid\toff\ndevices\toff\n", "")
    assert reg.make_safe(row, tools) is False and len(tools.did("zfs set")) == 1
    tools.answers["zfs get -H -o property,value setuid,devices"] = (0, "setuid\ton\ndevices\toff\n", "")
    tools.answers["zfs set"] = (1, "", "pool is read-only")
    assert reg.make_safe(row, tools) is False  # logged, nothing else


def test_a_pool_mounted_before_is_remounted_only_when_it_lacks_them(tmp_path, tools, monkeypatch):
    row = _row(tmp_path)
    monkeypatch.setattr(os.path, "ismount", lambda p: p == row["mountpoint"])
    monkeypatch.setattr(reg, "_mount_flags", lambda mp: reg.ST_NOSUID | reg.ST_NODEV)
    assert reg.make_safe(row, tools) is False and not tools.ran
    monkeypatch.setattr(reg, "_mount_flags", lambda mp: reg.ST_NOSUID)
    assert reg.make_safe(row, tools) is True
    assert tools.ran == [["mount", "-o", "remount,nosuid,nodev", "--", row["mountpoint"]]]
    tools.answers["mount"] = (32, "", "busy")
    assert reg.make_safe(row, tools) is False
    monkeypatch.setattr(reg, "_mount_flags", lambda mp: None)  # can't tell: left as it is
    assert reg.make_safe(row, tools) is False
    assert reg._mount_flags(str(tmp_path / "nowhere")) is None


def test_a_pool_that_is_there_is_checked_at_start(tmp_path, tools, monkeypatch):
    _row(tmp_path)
    monkeypatch.setattr(reg, "is_there", lambda row, run: True)
    asked = []
    monkeypatch.setattr(reg, "make_safe", lambda row, run: asked.append(row["name"]))
    assert reg.bring_back_all(tools) == {"media": ""}
    assert asked == ["media"]


@pytest.fixture
def nas(tmp_path, tools):
    adapter = GenericLinuxStorageAdapter(pool_path=str(tmp_path / "pools"))
    adapter._run_cmd = tools
    adapter._resolve_disk_path = lambda d: d
    adapter._discover_hal_disks = lambda: []
    (tmp_path / "pools").mkdir()
    (tmp_path / "drive-a").write_text("")
    return adapter


@pytest.mark.parametrize("fs", ["zfs", "btrfs", "ext4"])
def test_a_new_pool_is_made_safe(nas, tools, tmp_path, fs):
    tools.answers["zpool get"] = (0, "42", "")
    nas.create_pool("tank", fs, "single", [str(tmp_path / "drive-a")], str(tmp_path / "pools" / "tank"))
    if fs == "zfs":
        create = next(c for c in tools.ran if c[:2] == ["zpool", "create"])
        assert create[create.index("setuid=off") - 1] == "-O" and create[create.index("devices=off") - 1] == "-O"
    else:
        mount = next(c for c in tools.ran if c[0] == "mount")
        assert "nosuid" in mount[2].split(",") and "nodev" in mount[2].split(",")


def test_the_app_catalog_needs_no_set_id_files_or_devices_on_a_pool():
    """Apps get devices from the host's /dev (passed through by Docker, never a node on a pool), run
    from images in Docker's own folder on the system disk, and none runs privileged."""
    apps = {a["id"]: a for a in catalog_templates.CURATED_APP_CATALOG + catalog_templates.MORE_APPS}
    for app in apps.values():
        assert not app.get("privileged"), app["id"]
        for dev in app.get("devices") or []:
            assert dev.startswith("/dev/"), app["id"]
        for target in (app.get("volumes") or {}).values():
            assert target.split(":")[0] not in ("/", "/dev", "/usr/bin", "/bin", "/sbin", "/var/lib/docker"), app["id"]


# --- APPSVM-4: machines, installer images and apps wait for a pool ------------------------------------


@pytest.fixture
def os_host(monkeypatch, tmp_path):
    from backend import config, runtime
    from backend.hardware.pal import system_disk

    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "storage"))
    pool = tmp_path / "pool1"
    pool.mkdir()
    rows = []
    monkeypatch.setattr(system_disk, "_pool_rows", lambda: rows)
    monkeypatch.setattr(system_disk, "first_pool", lambda: str(pool) if rows else "")
    return system_disk, rows, pool


def test_nothing_is_put_on_the_system_disk_before_a_pool(os_host):
    from backend.api.pool_first import pool_first
    from backend.errors import ApiError

    system_disk, rows, pool = os_host
    with pytest.raises(ApiError) as e:
        pool_first()
    assert e.value.status_code == 409 and e.value.error == "no_pool_yet"
    assert e.value.text == {"msg_key": "srv.no_pool_yet", "params": {}}
    rows.append({"name": "tank", "mountpoint": str(pool)})
    pool_first()  # a pool: allowed


def test_every_way_to_add_a_machine_an_image_or_an_app_asks_first():
    from backend.api import ai_pack, catalog, docker, vms, vms_more
    from backend.api.pool_first import pool_first

    wanted = {
        "/vms",
        "/vms/isos/upload",
        "/vms/catalog/{catalog_id}/download",
        "/vms/{vm_id}/clone",
        "/vms/import",
        "/docker/catalog/{app_id}/deploy",
        "/docker/stacks/{stack_name}/create",
        "/docker/stacks/{stack_name}/apply",
        "/docker/catalog/sideload",
        "/ai/pack/install",
    }
    guarded = set()
    for router in (vms.router, vms_more.router, catalog.router, docker.router, ai_pack.router):
        for route in router.routes:
            path = getattr(route, "path", "")
            if any(d.call is pool_first for d in route.dependant.dependencies):
                guarded.add(path if path.startswith(("/vms", "/docker", "/ai")) else "/vms" + path)
    assert wanted <= {p.rstrip("/") or "/vms" for p in guarded}, wanted - guarded


@pytest.mark.parametrize(
    "path", ["/api/docker/stacks/den/apply", "/api/docker/catalog/sideload", "/api/docker/stacks/den/create"]
)
def test_the_mounted_routes_refuse_before_reading_the_request(os_host, client, auth_headers, path):
    res = client.post(path, headers=auth_headers, json={})
    assert res.status_code == 409 and res.json()["error"] == "no_pool_yet", res.text


def test_what_stayed_on_the_system_disk_is_named_once_there_is_a_pool(os_host, monkeypatch, tmp_path):
    from backend import places

    system_disk, rows, pool = os_host
    os.makedirs(tmp_path / "data" / "vms" / "vm-1")
    os.makedirs(tmp_path / "data" / "vms" / "isos")
    os.makedirs(tmp_path / "data" / "vms" / "_bases")
    os.makedirs(tmp_path / "data" / "vms" / ".backups")
    os.makedirs(tmp_path / "storage" / "appdata" / "jellyfin")
    os.makedirs(tmp_path / "storage" / "appdata" / ".backups")
    assert system_disk.left_behind() == {}  # no pool yet: nothing to move to
    rows.append({"name": "tank", "mountpoint": str(pool)})
    monkeypatch.setattr(places, "recorded", lambda kind: str(tmp_path / "data" / "vms") if kind == "vms" else "")
    (tmp_path / "storage" / "appdata" / "jellyfin" / "db").write_bytes(b"x" * 9000)
    left = system_disk.left_behind()
    assert left == {"vms": 1, "apps": ["jellyfin"], "bytes": left["bytes"]} and left["bytes"] >= 9000
    monkeypatch.setattr(places, "recorded", lambda kind: str(pool / "vms"))
    assert system_disk.left_behind()["apps"] == ["jellyfin"] and "vms" not in system_disk.left_behind()
    assert system_disk._folders(str(tmp_path / "nowhere")) == []


def test_machines_count_as_left_behind_before_the_machines_page_records_their_place(os_host, monkeypatch, tmp_path):
    from backend import door, places

    system_disk, rows, pool = os_host
    rows.append({"name": "tank", "mountpoint": str(pool)})
    monkeypatch.setattr(places, "recorded", lambda kind: "")  # GET /api/vms not visited yet
    vms = tmp_path / "data" / "vms"
    os.makedirs(vms / "isos")
    assert system_disk.machines_in(str(vms)) is False  # no machine there: new ones go on the pool
    assert "vms" not in system_disk.left_behind()
    os.makedirs(vms / "vm-1")
    assert system_disk.machines_in(str(vms)) is True  # the machines code keeps them here, as vms_root does
    assert system_disk.left_behind()["vms"] == 1
    assert system_disk.machines_in(str(tmp_path / "data" / "missing")) is False
    monkeypatch.setattr(door, "inside", lambda: True)  # the door never chooses from the pool list
    assert system_disk.machines_in(str(tmp_path / "data" / "missing")) is True


# --- a pool erased while something holds it ---------------------------------------------------------------


def _held_plan():
    return {"pool": "tank", "name": "tank", "kind": "btrfs", "drives": ["/dev/sdb"], "mountpoint": "/mnt/pools/tank"}


def test_an_erase_is_refused_before_the_pool_stops_while_apps_or_programs_hold_it(monkeypatch):
    from backend.hardware.pal import pool_erase as pe

    calls = []
    held = {"pids": [4242, 4343]}
    monkeypatch.setattr(pe, "programs_on", lambda mp, **_kw: held["pids"] if mp == "/mnt/pools/tank" else [])

    def run(cmd):
        calls.append(cmd)
        return (0, "", "")

    apps = [
        {"Names": ["/den-photos"], "Mounts": [{"Source": "/mnt/pools/tank/appdata/photos"}]},
        {"Names": ["/elsewhere"], "Mounts": [{"Source": "/mnt/pools/tankette/x"}]},
    ]
    with pytest.raises(pe.EraseRefused, match="den-photos"):
        pe.holders(_held_plan(), run, apps)
    with pytest.raises(pe.EraseRefused, match="2 programs"):
        pe.holders(_held_plan(), run, apps[1:])
    assert not [c for c in calls if c[0] in ("umount", "wipefs", "fuser")]  # fuser is not on the image
    held["pids"] = []
    pe.holders(_held_plan(), run, [])  # nothing holds it
    pe.holders({**_held_plan(), "mountpoint": ""}, run, apps)  # nothing mounted to hold


def _proc_tree(root, mountinfo, programs):
    """A pretend /proc: `programs` maps a pid to {"cwd"/"root"/"exe": path, "fd": [paths], "maps": [paths]}."""
    (root / "self").mkdir(parents=True)
    (root / "self" / "mountinfo").write_text(mountinfo)
    (root / "sys").mkdir()  # not a program
    for pid, has in programs.items():
        d = root / str(pid)
        (d / "fd").mkdir(parents=True)
        for name in ("cwd", "root", "exe"):
            if name in has:
                os.symlink(has[name], d / name)
        for n, path in enumerate(has.get("fd") or []):
            os.symlink(path, d / "fd" / str(n))
        lines = [f"7f00-7f01 r--p 00000000 08:01 12 {p}" for p in has.get("maps") or []]
        (d / "maps").write_text("\n".join([*lines, "7f02-7f03 rw-p 00000000 00:00 0"]) + "\n")


def test_the_programs_holding_a_pool_are_read_from_proc_without_fuser(tmp_path, monkeypatch):
    from backend.hardware.pal import pool_erase as pe

    mountinfo = (
        "21 1 8:2 / / rw - ext4 /dev/sda2 rw\n"
        "40 21 0:44 / /mnt/pools/tank rw - btrfs /dev/sdb rw\n"
        "41 21 0:44 /photos /srv/photos rw - btrfs /dev/sdb rw\n"  # the same pool, shown elsewhere
        "42 21 0:45 / /mnt/pools/tankette rw - btrfs /dev/sdc rw\n"
    )
    proc = tmp_path / "proc"
    _proc_tree(
        proc,
        mountinfo,
        {
            101: {"cwd": "/mnt/pools/tank/photos", "root": "/", "exe": "/usr/bin/bash"},
            102: {"cwd": "/", "fd": ["/dev/null", "/mnt/pools/tank/db.sqlite (deleted)"]},
            103: {"cwd": "/", "fd": ["socket:[1234]"], "maps": ["/mnt/pools/tank/lib/libx.so"]},
            104: {"cwd": "/srv/photos/2026"},  # through the bind mount
            105: {"exe": "/mnt/pools/tank/bin/tool"},
            106: {"cwd": "/mnt/pools/tankette", "fd": ["/mnt/pools/tanker/x"]},  # other pools only
            107: {},  # a kernel thread: nothing to read
            os.getpid(): {"cwd": "/mnt/pools/tank"},  # Kiboto itself is not counted
        },
    )
    assert pe.programs_on("/mnt/pools/tank/", proc=str(proc)) == [101, 102, 103, 104, 105]
    assert pe.programs_on("/mnt/pools/tankette", proc=str(proc)) == [106]
    assert pe.programs_on("/mnt/pools/elsewhere", proc=str(proc)) == []  # not mounted: its own path only
    assert pe.programs_on("/mnt/pools/tank", proc=str(tmp_path / "no-proc")) == []
    monkeypatch.setattr(pe, "PROC", str(proc))  # holders reads the same tree
    with pytest.raises(pe.EraseRefused, match="5 programs have files open"):
        pe.holders(_held_plan(), lambda cmd: (0, "", ""), [])


def test_an_erase_that_stops_before_any_drive_mounts_the_pool_again(tmp_path, monkeypatch):
    from backend.hardware.pal import generic_linux
    from backend.hardware.pal import pool_erase as pe
    from backend.hardware.pal_storage import GenericLinuxStorageAdapter

    adapter = GenericLinuxStorageAdapter(pool_path=str(tmp_path))
    adapter._run_cmd = lambda cmd: (0, "", "")
    monkeypatch.setattr(adapter, "resolve_pool", lambda pid: pid)
    monkeypatch.setattr(adapter, "_no_merged_folder", lambda p: None)
    monkeypatch.setattr(generic_linux, "_running_containers", lambda: [])
    monkeypatch.setattr(pe, "plan", lambda p, run: _held_plan())
    monkeypatch.setattr(reg, "find", lambda name: {"name": name})
    brought = []
    monkeypatch.setattr(reg, "bring_back", lambda row, run: brought.append(row["name"]) or "")

    def stopped(erased):
        def execute(p, run):
            raise pe.EraseRefused("/dev/sdb was not erased; no drive was.", "busy", erased)

        return execute

    monkeypatch.setattr(pe, "execute", stopped([]))
    with pytest.raises(RuntimeError, match="no drive was"):
        adapter.erase_pool("tank")
    assert brought == ["tank"]
    monkeypatch.setattr(reg, "bring_back", lambda row, run: "mount failed")
    with pytest.raises(RuntimeError):
        adapter.erase_pool("tank")  # said in the log; the refusal stands
    monkeypatch.setattr(pe, "execute", stopped(["/dev/sdb"]))
    brought.clear()
    with pytest.raises(RuntimeError):
        adapter.erase_pool("tank")
    assert brought == []  # a drive was erased: nothing to mount again


def test_no_docker_means_no_running_apps(monkeypatch):
    from backend import docker_client
    from backend.hardware.pal import generic_linux

    def gone(*a, **k):
        raise RuntimeError("Docker socket not reachable")

    monkeypatch.setattr(docker_client, "docker_request", gone)
    assert generic_linux._running_containers() == []
    monkeypatch.setattr(docker_client, "docker_request", lambda *a, **k: (200, [{"Names": ["/x"]}]))
    assert generic_linux._running_containers() == [{"Names": ["/x"]}]


def test_a_failed_wipe_says_whether_drives_before_it_were_erased():
    from backend.hardware.pal import pool_erase as pe

    p = {**_held_plan(), "drives": ["/dev/sdb", "/dev/sdc"]}
    with pytest.raises(pe.EraseRefused, match="no drive was") as e:
        pe.execute(p, lambda cmd: (1, "", "busy") if cmd[0] == "wipefs" else (0, "", ""))
    assert e.value.erased == []
    with pytest.raises(pe.EraseRefused, match="before it were") as e:
        pe.execute(p, lambda cmd: (1, "", "busy") if cmd[-1] == "/dev/sdc" else (0, "", ""))
    assert e.value.erased == ["/dev/sdb"]


def test_a_program_holding_a_pool_is_named_from_proc(tmp_path):
    from backend.hardware.pal import pool_erase as pe

    for pid, comm in ((14428, "sleep\n"), (14429, "ta\x1bil\n")):
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / "comm").write_text(comm)
    assert pe.program_name(14428, proc=str(tmp_path)) == "sleep (14428)"
    assert pe.program_name(14429, proc=str(tmp_path)) == "tail (14429)"  # no control characters
    assert pe.program_name(14430, proc=str(tmp_path)) == "PID 14430"  # ended: its number only
