"""Going back a version keeps what is true of today's disks: encrypted folders and machines' disk files."""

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
    box.write("vms.json", [{"id": "m3", "name": "Made since"}, now])
    box.back(day)
    one, two = box.read("vms.json")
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
    box.back(day)  # done again, as after a power cut
    assert box.read("vms.json") == [one, two]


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
    assert {s.split("/")[0] for s in records_carry._SHARED} <= set(data_snapshot.INCLUDE_DIRS)
