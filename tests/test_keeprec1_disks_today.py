"""Going back a version keeps what is true of today's disks: encrypted folders and machines' disk files."""

import ast
import glob
import json
import os
from types import SimpleNamespace

import pytest

from backend import encrypted_places
from backend.services import (
    data_snapshot,
    encrypted_share_state,
    folder_convert_state,
    folder_zfs_state,
    records_carry,
    self_updater,
    vm_save,
)
from tests.test_revert_update import FakeDocker

POOL = "/mnt/pools/tank"


@pytest.fixture
def box(tmp_path):
    data = tmp_path / "data"
    data.mkdir()

    def write(name, what):
        path = data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(what if isinstance(what, str) else json.dumps(what))

    def read(name):
        return json.loads((data / name).read_text())

    def copy(kind="update"):
        return data_snapshot.take_snapshot(str(data), "before", extra={"kind": kind})

    def back(copy):
        return data_snapshot.restore_snapshot(copy, str(data))

    return SimpleNamespace(data=data, write=write, read=read, copy=copy, back=back)


# --- virtual machines ---------------------------------------------------------------------------------
def _machine(**more):
    return {"id": "m1", "name": "Windows", "memory_mb": 4096, "disk_path": "/vms/m1/disk.qcow2", **more}


def test_a_machine_keeps_the_disks_it_has_today(box):
    then = _machine(
        disk_format="raw",
        disk_base="/vms/base.qcow2",
        linked_clone=True,
        iso_path="/isos/setup.iso",
        secondary_disks=[
            {"name": "data", "path": "/vms/m1/data.qcow2", "bus": "sata", "format": "qcow2"},
            {"name": "", "path": "/vms/m1/extra_disk_2.qcow2", "bus": "scsi"},
            {"name": "gone since", "path": "/vms/m1/gone.qcow2"},
        ],
    )
    box.write("vms.json", [then, {"id": "m2", "name": "Gone since", "disk_path": "/vms/m2/disk.qcow2"}])
    day = box.copy()
    moved = {"paths": ["/vms/m1/disk.qcow2"], "place": "", "at": 5, "started": True}
    now = _machine(
        name="Windows 11",
        memory_mb=8192,
        disk_path=f"{POOL}/vms/m1/disk.qcow2",
        disk_format="qcow2",
        driver_iso_path="/isos/virtio.iso",
        ever_started=True,
        moved_from=moved,
        secondary_disks=[
            {"name": "new", "path": f"{POOL}/vms/m1/new.qcow2"},
            {"name": "", "path": f"{POOL}/vms/m1/extra_disk_2.qcow2", "bus": "virtio"},
            {"name": "data", "path": f"{POOL}/vms/m1/data.qcow2", "bus": "virtio", "format": "raw"},
        ],
    )
    since = {"id": "m3", "name": "Made since", "disk_path": f"{POOL}/m3/disk.qcow2", "disk_base": f"{POOL}/b.qcow2"}
    box.write("vms.json", [since, now])
    box.back(day)
    one, two, three = box.read("vms.json")
    assert one == {
        # its settings are that day's
        **{"id": "m1", "name": "Windows", "memory_mb": 4096},
        # its files, and what Kiboto noted about them, are today's: what is not there today is gone
        **{"disk_path": f"{POOL}/vms/m1/disk.qcow2", "disk_format": "qcow2"},
        **{"driver_iso_path": "/isos/virtio.iso", "ever_started": True, "moved_from": moved},
        "secondary_disks": [
            {"name": "data", "path": f"{POOL}/vms/m1/data.qcow2", "bus": "sata", "format": "raw"},
            {"name": "", "path": f"{POOL}/vms/m1/extra_disk_2.qcow2", "bus": "scsi"},
            {"name": "gone since", "path": "/vms/m1/gone.qcow2"},
        ],
    }
    assert two == {"id": "m2", "name": "Gone since", "disk_path": "/vms/m2/disk.qcow2"}
    assert three == since  # a linked copy off the list could lose its base (vm_clone.prune_bases)
    box.back(day)  # done again, as after a power cut
    assert box.read("vms.json") == [one, two, three]


@pytest.mark.parametrize("since", [vm_save.saved_fields(), {"loadvm_next_start": "before-tests", "state": "stopped"}])
def test_a_machine_whose_memory_is_saved_in_its_disk_goes_on_from_it(box, since):
    """ "Save them as they are" writes it just before going back; with that day's hardware it could not be loaded."""
    box.write("vms.json", [_machine(ram_gb=4, state="running")])
    day = box.copy()
    now = _machine(ram_gb=8, disk_path=f"{POOL}/m1.qcow2", **since)
    box.write("vms.json", [now])
    box.back(day)
    assert box.read("vms.json") == [now]


def test_a_snapshot_that_waited_that_day_is_not_loaded_onto_todays_disk(box):
    ran = {"start_again": True, "vnc_port": 5901, "state": "running", "save_left": True}
    box.write("vms.json", [_machine(loadvm_next_start="before-tests", **ran), {**_machine(**ran), "id": "gone"}])
    day = box.copy()
    box.write("vms.json", [_machine(loadvm_next_start=None, state="stopped", vnc_port=5907)])
    box.back(day)
    one, gone = box.read("vms.json")
    assert one == _machine(loadvm_next_start=None, state="stopped", vnc_port=5907)
    assert gone == {**_machine(state="stopped"), "id": "gone"}  # not started by itself, and gets a port of its own


# what goes back of a machine: its settings
THAT_DAY = {
    *("id", "name", "description", "created_at", "preset", "os_family", "catalog_id", "cloud_image_id"),
    *("vcpus", "sockets", "cores", "threads", "cpu_affinity", "ram_gb", "memory_give_back", "override_active"),
    *("machine", "firmware", "secure_boot", "tpm_enabled", "boot_order", "windows_speed", "tablet_input"),
    *("disk_bus", "video_adapter", "display_adapter", "clipboard_channel", "screen_scale", "keyboard_layout"),
    *("bridge", "network_mode", "mac", "nic_model", "nic_vlan", "more_nics", "ssh_port"),
    *("usb_passthrough", "pci_passthrough", "host_shares", "folder_sharing"),
    *("autostart", "autostart_order", "autostart_delay_s", "starts_first"),
    "secondary_disks",  # which there are and how they are attached; the file of each is today's (_EXTRA_DISK)
}


def _machine_fields():
    """Every field of a machine the code makes, reads or writes by name, with where."""
    from backend.api import vms
    from backend.services import vm_household

    found = dict.fromkeys(vms._new_vm_record(vms.VmCreateRequest(name="new")), "a new machine")
    found |= dict.fromkeys(("screen_scale", "keyboard_layout"), "vm_household.for_new_screen")
    assert set(vm_household.for_new_screen()) <= set(found)
    for path in [*glob.glob("backend/**/vm*.py", recursive=True), "backend/main.py"]:
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        more = {"vm_presets.py": "out", "vm_clone.py": "new"}.get(os.path.basename(path), "")
        names = {"vm", "target_vm", "new_vm", more} - {""}
        for n in ast.walk(tree):
            keys = []
            if isinstance(n, ast.Subscript) and getattr(n.value, "id", "") in names:
                keys = [n.slice]
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.args:
                if n.func.attr in ("get", "pop", "setdefault"):
                    keys = n.args[:1] if getattr(n.func.value, "id", "") in names else []
                elif n.func.attr == "save_fields":
                    for a in [*n.args, *(k.value for k in n.keywords)]:
                        keys += a.keys if isinstance(a, ast.Dict) else a.elts if isinstance(a, ast.Tuple) else []
            for k in keys:
                if isinstance(k, ast.Constant) and isinstance(k.value, str):
                    found.setdefault(k.value, f"{path}:{n.lineno}")
    return found


def test_every_field_of_a_machine_is_of_today_or_of_that_day():
    """A new field: does it say what is in the machine's disk files (_DISKS) or how its last run went (_RUN)?
    Then it stays as it is today when a version is gone back to. Is it a setting? Then it goes back, and
    belongs in THAT_DAY."""
    today = {*records_carry._DISKS, *records_carry._RUN}
    assert not today & THAT_DAY and len(today) == len([*records_carry._DISKS, *records_carry._RUN])
    found = _machine_fields()
    assert {"loadvm_next_start", "save_left", "start_again", "unattend"} <= set(found)
    assert {k: v for k, v in found.items() if k not in today | THAT_DAY} == {}


def test_two_extra_disks_of_one_name_are_known_by_their_files(box):
    disks = [{"name": "x", "path": "/vms/m1/a.qcow2"}, {"name": "x", "path": "/vms/m1/b.qcow2"}]
    box.write("vms.json", [_machine(secondary_disks=disks)])
    day = box.copy()
    box.write("vms.json", [_machine(secondary_disks=[{**d, "path": d["path"].replace("/vms", POOL)} for d in disks])])
    box.back(day)
    assert [d["path"] for d in box.read("vms.json")[0]["secondary_disks"]] == [
        f"{POOL}/m1/a.qcow2",
        f"{POOL}/m1/b.qcow2",
    ]


def test_a_file_is_never_two_extra_disks(box):
    """`data` was removed since, and `old`, whose file is called data.qcow2, got its name."""
    box.write(
        "vms.json",
        [_machine(secondary_disks=[{"name": "data", "path": "/v/a.qcow2"}, {"name": "old", "path": "/v/data.qcow2"}])],
    )
    day = box.copy()
    box.write("vms.json", [_machine(secondary_disks=[{"name": "data", "path": "/v/data.qcow2", "size_gb": 9}])])
    box.back(day)
    assert box.read("vms.json")[0]["secondary_disks"] == [
        {"name": "data", "path": "/v/a.qcow2"},
        {"name": "old", "path": "/v/data.qcow2", "size_gb": 9},
    ]
    box.write("vms.json", [_machine(disk_path="/v/a.qcow2", secondary_disks=[])])
    box.back(day)
    assert [d["name"] for d in box.read("vms.json")[0]["secondary_disks"]] == ["old"]


@pytest.mark.parametrize("odd", [5, True, "x", {"a": 1}, [5, {"path": ["x"], "name": {"a": 1}}]])
def test_odd_extra_disks_do_not_stop_going_back(box, odd):
    then = _machine(secondary_disks=[{"name": "d", "path": "/v/a"}])
    box.write("vms.json", [then])
    day = box.copy()
    box.write("vms.json", [_machine(secondary_disks=odd)])
    box.back(day)
    assert box.read("vms.json") == [then]
    box.write("vms.json", [_machine(secondary_disks=odd)])
    day = box.copy()
    box.write("vms.json", [then])
    box.back(day)
    assert box.read("vms.json") == [_machine(secondary_disks=odd)]


def test_a_damaged_list_of_that_day_leaves_todays_machines(box):
    box.write("vms.json", "{")
    day = box.copy()
    box.write("vms.json", [_machine()])
    box.back(day)
    assert box.read("vms.json") == [_machine()]


@pytest.mark.parametrize("today", ["{", "[" * 100_000, '{"id": "m1"}', '[1, null, {"id": null}]', None])
def test_a_list_that_can_not_be_read_today_does_not_stop_going_back(box, today):
    box.write("vms.json", [_machine()])
    day = box.copy()
    if today is None:
        (box.data / "vms.json").unlink()
    else:
        box.write("vms.json", today)
    box.back(day)
    assert box.read("vms.json") == [_machine()]


def test_undoing_going_back_puts_everything_back_whole(box):
    box.write("vms.json", [_machine(disk_path="/today")])
    box.write("encrypted_shares.json", {"shares": {"docs": {"id": "a", "path": "/today"}}})
    undo = box.copy("revert")
    box.write("vms.json", [_machine(disk_path="/that-day")])
    box.write("encrypted_shares.json", {"shares": {}})
    box.back(undo)
    assert box.read("vms.json")[0]["disk_path"] == "/today" and box.read("encrypted_shares.json")["shares"]


# --- encrypted folders ---------------------------------------------------------------------------------
PLAIN = [
    {"name": "docs", "path": f"{POOL}/docs", "comment": "that day", "previous_versions": True},
    {"name": "media", "path": f"{POOL}/media", "previous_versions": True},
    {"name": "zdocs", "path": f"{POOL}/zdocs", "previous_versions": True},
]


def _encrypted_since(box):
    """docs and zdocs were encrypted by copying since that day, secret was made encrypted."""
    box.write("samba/shares.json", PLAIN)
    box.write("nfs/exports.json", [{"name": "zdocs", "path": f"{POOL}/zdocs", "clients": "*"}])
    box.write("encrypted_shares.json", {"version": 1, "shares": {}})
    box.write("folder_conversions.json", {"version": 1, "shares": {"docs": {"state": "copied", "dest": "/x"}}})
    day = box.copy()
    today = {
        "encrypted_shares.json": {
            "version": 1,
            "shares": {
                "docs": {"id": "a", "path": f"{POOL}/docs-encrypted"},
                "secret": {"id": "b", "path": f"{POOL}/secret"},
            },
        },
        "encrypted_shares_zfs.json": {
            "version": 1,
            "folders": {f"{POOL}/zdocs-encrypted": {"share": "zdocs", "name": "z", "id": "c", "dataset": "tank/z"}},
        },
        "encrypted_places.json": {
            "version": 1,
            "places": {p: {"engine": "gocryptfs", "id": "a", "real": p} for p in (f"{POOL}/secret",)},
        },
        "folder_conversions.json": {"version": 1, "shares": {"docs": {"state": "done", "old": f"{POOL}/docs"}}},
        "vm_disk_jobs_under_way.json": {},
        "encrypted_folders.json": {"folders": {"taxes": {"id": "e", "path": f"{POOL}/media/taxes"}}},
    }
    for name, what in today.items():
        box.write(name, what)
    box.write("samba/shares.json", [{"name": "secret", "path": f"{POOL}/secret"}])
    return day, today


def test_the_lists_of_encrypted_folders_stay_as_they_are_today(box):
    day, today = _encrypted_since(box)
    box.back(day)
    for name, what in today.items():
        assert box.read(name) == what
    assert set(today) == set(records_carry.KEEP)


def test_a_folder_encrypted_since_is_shared_as_the_encrypted_one(box):
    day, _today = _encrypted_since(box)
    box.back(day)
    docs, media, zdocs = box.read("samba/shares.json")
    assert docs == {**PLAIN[0], "path": f"{POOL}/docs-encrypted", "previous_versions": False}
    assert media == PLAIN[1]
    assert zdocs == {**PLAIN[2], "path": f"{POOL}/zdocs-encrypted"}  # on ZFS it keeps Previous Versions
    assert box.read("nfs/exports.json") == [{"name": "zdocs", "path": f"{POOL}/zdocs-encrypted", "clients": "*"}]


def test_nothing_an_encrypted_folder_is_refused_comes_back(box):
    """Guests and Time Machine: Kiboto asks to turn them off before it encrypts a folder. NFS asks for no
    password, so who may mount it is what it is today; off ZFS an encrypted folder has no NFS and no snapshots."""
    day, _today = _encrypted_since(box)
    opened = {"guest_ok": True, "timemachine": True, "recycle_bin": True}
    zpath = f"{POOL}/zdocs-encrypted"
    then = [
        {**PLAIN[0], **opened},
        {**PLAIN[1], **opened},
        {"name": "was-named", "path": zpath + "/", **opened},  # known by its folder
        {"name": "inside", "path": f"{POOL}/secret/inside", **opened},
    ]
    exports = [
        {"name": n, "path": f"{POOL}/{n}", "clients": "*", "squash": "all_squash"} for n in ("docs", "media", "zdocs")
    ]
    plans = {n: {"share": n, "every": "hourly"} for n in ("docs", "media", "zdocs")}
    for name, what in {
        "samba/shares.json": then,
        "nfs/exports.json": exports,
        "snapshot_schedules.json": {"schedules": plans},
    }.items():
        with open(os.path.join(day, name), "w") as f:
            json.dump(what, f)
    with open(os.path.join(day, "manifest.json")) as f:
        said = json.load(f)
    with open(os.path.join(day, "manifest.json"), "w") as f:
        json.dump({**said, "files": [*said["files"], "snapshot_schedules.json"]}, f)
    todays = {"name": "zdocs", "path": zpath, "clients": "10.0.0.7", "squash": "root_squash"}
    for theirs, there in (([todays], [exports[1], todays]), ([], [exports[1]])):
        box.write("nfs/exports.json", theirs)
        for _twice in range(2):
            box.back(day)
            closed = {"guest_ok": False, "timemachine": False}
            assert box.read("samba/shares.json") == [
                {**then[0], **closed, "previous_versions": False, "path": f"{POOL}/docs-encrypted"},
                then[1],
                {**then[2], **closed, "path": zpath},
            ]
            assert box.read("nfs/exports.json") == there
            assert set(box.read("snapshot_schedules.json")["schedules"]) == {"media", "zdocs"}


@pytest.mark.parametrize("was, there", [("2.1.5-ab12-20261214", False), ("2.1.6-ab12-20261227", True), ("?", True)])
def test_a_version_older_than_encrypted_folders_is_not_sent_to_one(box, was, there):
    """It would write into the locked folder's empty place as if it were a plain one."""
    day, _today = _encrypted_since(box)
    manifest = os.path.join(day, "manifest.json")
    with open(manifest) as f:
        said = json.load(f)
    with open(manifest, "w") as f:
        json.dump({**said, "from_release": was}, f)
    box.back(day)
    assert (box.read("samba/shares.json")[0]["path"] == f"{POOL}/docs-encrypted") is there
    with open(os.path.join(day, "samba", "shares.json"), "w") as f:  # a plain folder was at an encrypted place
        json.dump([{"name": "secret", "path": f"{POOL}/secret"}, PLAIN[1]], f)
    box.back(day)
    assert [r["name"] for r in box.read("samba/shares.json")] == (["secret", "media"] if there else ["media"])


def test_who_may_mount_a_folder_encrypted_that_day_already_goes_back(box):
    zfs = {"folders": {f"{POOL}/z": {"share": "z", "name": "z", "id": "z", "dataset": "tank/z"}}}
    box.write("encrypted_shares_zfs.json", zfs)
    box.write("nfs/exports.json", [{"name": "z", "path": f"{POOL}/z", "clients": "10.0.0.7"}])
    day = box.copy()
    box.write("nfs/exports.json", [])
    box.back(day)
    assert box.read("nfs/exports.json")[0]["clients"] == "10.0.0.7"


def test_a_folder_in_the_lists_but_not_among_that_days_shares_stays_an_encrypted_one(box, monkeypatch):
    """Not shared, never taken for a plain folder, and nothing that reads the lists stumbles over it."""
    day, _today = _encrypted_since(box)
    box.back(day)
    assert "secret" not in [s["name"] for s in box.read("samba/shares.json")]
    monkeypatch.setattr(encrypted_share_state, "RECORD_FILE", str(box.data / "encrypted_shares.json"))
    monkeypatch.setattr(encrypted_places, "PLACES_FILE", str(box.data / "encrypted_places.json"))
    monkeypatch.setattr(folder_zfs_state, "RECORD_FILE", str(box.data / "encrypted_shares_zfs.json"))
    monkeypatch.setattr(folder_convert_state, "RECORD_FILE", str(box.data / "folder_conversions.json"))
    assert encrypted_places.inside_encrypted(f"{POOL}/secret/letter.txt", resolve=False)
    assert encrypted_share_state.locked_place(f"{POOL}/secret/letter.txt") == f"{POOL}/secret"
    assert folder_zfs_state.locked(f"{POOL}/zdocs-encrypted/x")
    from backend.services import encrypted_share_people, encrypted_shares, folder_convert, folder_zfs_shares

    monkeypatch.setattr(encrypted_shares, "_serve", lambda *a, **k: None)
    assert encrypted_shares.at_start() == 2  # both are locked, and stay registered
    folder_zfs_shares.sync_places()
    assert set(encrypted_places.places(fresh=True)) == {
        f"{POOL}/{n}" for n in ("secret", "docs-encrypted", "zdocs-encrypted")
    }
    seen = {r["name"]: r["unlocked"] for r in encrypted_share_people.listing("sam", manager=True)}
    assert seen == {"docs": False, "secret": False, "zdocs": False}
    rows = folder_convert.on_rows(box.read("samba/shares.json"))
    assert [r["conversion"]["state"] for r in rows] == ["done", "", ""]


def _no_longer_shared_since(box, tmp_path):
    """Four folders encrypted that day, none on today's lists; `new` was made since."""
    pool = tmp_path / "pool"
    kept, plain_now, gone, zkept = (str(pool / n) for n in ("kept", "plain-now", "gone", "zkept"))
    for p in (kept, plain_now, zkept):
        os.makedirs(p)
    for p in (kept, plain_now):  # the encrypted files stay when a folder is no longer shared
        os.makedirs(encrypted_share_state.cipher_root(p))
        open(encrypted_share_state.box_path(p), "w").close()
    (pool / "plain-now" / "letter.txt").write_text("written since, as a plain folder")
    names = {"kept": kept, "plain-now": plain_now, "gone": gone}
    rows = {n: {"id": n, "path": p, "people": ["sam"], "opened_in": "2.1.6"} for n, p in names.items()}
    zfs = {zkept: {"share": "zkept", "name": "z", "id": "z", "dataset": "tank/z", "open_at_start": True}}
    place = {"engine": "gocryptfs", "id": "kept", "real": kept, "people": ["sam"]}
    box.write("samba/shares.json", [{"name": n, "path": p} for n, p in {**names, "zkept": zkept}.items()])
    box.write("encrypted_shares.json", {"version": 1, "shares": rows})
    box.write("encrypted_shares_zfs.json", {"version": 1, "folders": zfs})
    box.write("encrypted_places.json", {"version": 1, "places": {kept: place}})
    day = box.copy()
    box.write("encrypted_shares.json", {"version": 1, "shares": {"new": {"id": "n", "path": str(pool / "new")}}})
    box.write("encrypted_shares_zfs.json", {"version": 1, "folders": {}})
    box.write("encrypted_places.json", {"version": 1, "places": {}})
    box.write("samba/shares.json", [])
    return day, kept, zkept, place


def test_an_encrypted_folder_no_longer_shared_since_comes_back_as_an_encrypted_one(box, tmp_path):
    """That day's list shares it again: without its record its empty place would be a plain folder. One
    that holds plain files today, or whose encrypted files are gone, stays off the lists."""
    day, kept, zkept, place = _no_longer_shared_since(box, tmp_path)
    for _twice in range(2):  # going back that was cut off is done again
        box.back(day)
        shares = box.read("encrypted_shares.json")["shares"]
        assert set(shares) == {"new", "kept"} and shares["kept"] == {"id": "kept", "path": kept, "people": ["sam"]}
        zfs = box.read("encrypted_shares_zfs.json")["folders"]
        assert zfs == {zkept: {"share": "zkept", "name": "z", "id": "z", "dataset": "tank/z"}}
        assert box.read("encrypted_places.json")["places"] == {kept: place}


def test_a_folder_encrypted_again_under_the_same_name_is_todays(box, tmp_path):
    day, kept, _zkept, _place = _no_longer_shared_since(box, tmp_path)
    today = {"kept": {"id": "other", "path": kept + "-2"}}
    box.write("encrypted_shares.json", {"version": 1, "shares": today})
    box.back(day)
    assert box.read("encrypted_shares.json")["shares"] == today
    assert box.read("samba/shares.json")[0]["path"] == kept + "-2"


def test_encrypted_folders_no_longer_shared_come_back_while_their_pool_is_away(box, tmp_path):
    day, kept, zkept, _place = _no_longer_shared_since(box, tmp_path)
    os.rename(tmp_path / "pool", tmp_path / "away")
    os.makedirs(tmp_path / "pool")  # where it is mounted, empty
    box.back(day)
    assert set(box.read("encrypted_shares.json")["shares"]) >= {"new", "kept"}
    assert set(box.read("encrypted_shares_zfs.json")["folders"]) == {zkept}


def test_a_damaged_list_of_today_is_not_written_over(box, tmp_path):
    day, _kept, zkept, _place = _no_longer_shared_since(box, tmp_path)
    box.write("encrypted_shares.json", '{"version": 1, "shares": {"new": {"id"')
    box.back(day)
    assert (box.data / "encrypted_shares.json").read_text() == '{"version": 1, "shares": {"new": {"id"'
    assert set(box.read("encrypted_shares_zfs.json")["folders"]) == {zkept}


@pytest.mark.parametrize("path", ["/a\0b", "/" + "x" * 5000, "relative", 5])
def test_odd_folders_do_not_stop_going_back(box, path):
    lists = {
        "encrypted_shares.json": {"shares": {"docs": {"path": path}}},
        "encrypted_shares_zfs.json": {"folders": {str(path): {"share": "media"}}},
        "samba/shares.json": [{"name": "docs", "path": path}, *PLAIN[1:]],
    }
    for name, what in lists.items():
        box.write(name, what)
    day = box.copy()
    for name in lists:
        box.write(name, {})
    box.back(day)
    for name, what in lists.items():
        box.write(name, what)
    box.back(day)
    assert PLAIN[2] in box.read("samba/shares.json")


@pytest.mark.parametrize(
    "odd", ["{", "[]", '{"shares": [], "folders": 3}', '{"shares": {"docs": 1, "media": {"path": 5}}}']
)
def test_a_damaged_list_of_today_changes_no_share(box, odd):
    box.write("samba/shares.json", PLAIN)
    day = box.copy()
    for name in ("encrypted_shares.json", "encrypted_shares_zfs.json"):
        box.write(name, odd)
    box.back(day)
    assert box.read("samba/shares.json") == PLAIN


# --- the Container edition's own going back -------------------------------------------------------------
def test_the_container_editions_going_back_keeps_them_too(box, monkeypatch):
    box.write("vms.json", [_machine(memory_mb=1)])
    day, today = _encrypted_since(box)
    box.write("vms.json", [_machine(memory_mb=2, disk_path=f"{POOL}/m1.qcow2")])
    clock = {"t": 1000.0}  # sleeping moves it: the wait for a healthy start passes at once
    monkeypatch.setattr(self_updater.time, "time", lambda: clock["t"])
    monkeypatch.setattr(self_updater.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    monkeypatch.setattr(self_updater, "_docker_request", FakeDocker())
    self_updater.apply_update_from_helper("kiboto-toolkit", "sha256:old", 0.0, data_dir=str(box.data), restore_from=day)
    assert box.read("vms.json") == [_machine(memory_mb=1, disk_path=f"{POOL}/m1.qcow2")]
    assert box.read("encrypted_shares.json") == today["encrypted_shares.json"]
    assert box.read("samba/shares.json")[0]["path"] == f"{POOL}/docs-encrypted"


def test_every_file_kept_is_one_a_copy_holds():
    for name in (*records_carry.KEEP, records_carry.VMS):
        assert data_snapshot._wanted_file(name) and os.sep not in name
    assert {s.split("/")[0] for s in (records_carry.SMB, records_carry.NFS)} <= set(data_snapshot.INCLUDE_DIRS)
    assert data_snapshot._wanted_file(records_carry.SCHEDULES)


def test_the_container_editions_helper_is_the_running_versions(monkeypatch):
    """The one of the version gone back to would put that day's passwords and lists of encrypted folders back."""
    fake = FakeDocker()
    monkeypatch.setattr(self_updater, "_docker_request", fake)
    monkeypatch.setattr(self_updater, "_data_mount_source", lambda name: "/host/data")
    assert self_updater.spawn_self_updater("sha256:old", "kiboto-toolkit", 2.5, "saved")
    made = next(body for _, path, body in fake.calls if path == "/containers/create?name=kiboto-self-updater")
    assert made["Image"] == "sha256:new" and made["Cmd"][made["Cmd"].index("--image") + 1] == "sha256:old"
