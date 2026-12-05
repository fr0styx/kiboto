"""Copy to the spare on a btrfs pool of LUKS drives (ADR 0018, last section): the spare is encrypted
with the pool's key and opened beside the failing drive, the pool's record names it before anything
is written on it and keeps the old drive until the copy is verified, then switches to it in one
write; a copy that stopped is rolled back; a restart in the middle opens both drives. Fake drives,
cryptsetup and btrfs only (folders stand in for /dev/mapper and /dev/disk/by-uuid)."""

import json
import os
from types import SimpleNamespace

import pytest

from backend.hardware.pal import drive_replace as dr
from backend.hardware.pal import pool_encryption, pool_keybox, pool_luks, pool_registry
from backend.hardware.pal import pool_key_rotation as rot
from backend.hardware.pal import spare_copy as sc
from backend.hardware.pal import spare_copy_luks as scl

G8 = 8 * 1024**3
U0, U1 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
KEY = "Dummy-Pool-Phrase-77"
POOL = SimpleNamespace(id="vault", fs_type="btrfs", mountpoint="/mnt/storage/vault", read_only=False, locked=False)
SERIALS = {"sda": "OLD1", "sdb": "GOOD2", "sdc": "SPARE3", "sdd": "SMALL4"}
RUNNING = "12.5% done, 0 write errs, 0 uncorr. read errs"
FINISHED = "Started on 3.Dec 10:00:00, finished on 3.Dec 12:00:00, 0 write errs, 0 uncorr. read errs"
CANCELED = "Started on 3.Dec 10:00:00, canceled on 3.Dec 10:30:00 at 5.0%, 0 write errs, 0 uncorr. read errs"


class Box:
    """A machine with a two-drive encrypted btrfs mirror (vault: sda failing, sdb), an empty spare
    (sdc) and a smaller empty drive (sdd). Mappings are files in a folder; LUKS UUIDs are links."""

    def __init__(self, root):
        self.dev, self.mapper, self.by_uuid = root / "dev", root / "mapper", root / "by-uuid"
        for d in (self.dev, self.mapper, self.by_uuid):
            d.mkdir()
        for name in SERIALS:
            (self.dev / name).write_text("")
        self.backing: dict[str, str] = {}
        self.luks: dict[str, str] = {}
        for u, disk in ((U0, "sda"), (U1, "sdb")):
            self.format(u, str(self.dev / disk))
            self.open(u, pool_luks.mapper_name("vault", 0 if disk == "sda" else 1))
        self.members = [(1, self.path("kb-vault-0")), (2, self.path("kb-vault-1"))]
        self.replace, self.refuse, self.busy, self.blkid, self.show_fails = (
            "Never started",
            False,
            set(),
            (2, "", ""),
            False,
        )
        self.seen: list[list[str]] = []
        self.fed: list[tuple[list[str], str]] = []
        self.at_format: list[dict] = []

    def path(self, name):
        return str(self.mapper / name)

    def format(self, u, disk):
        self.luks[disk] = u
        os.symlink(disk, self.by_uuid / u)

    def open(self, u, name):
        (self.mapper / name).write_text("")
        self.backing[name] = os.path.realpath(self.by_uuid / u)

    def tree(self):
        disks = []
        for name, serial in SERIALS.items():
            path = str(self.dev / name)
            kids = [
                {"name": m, "path": self.path(m), "size": G8, "type": "crypt", "fstype": "btrfs"}
                for m, d in self.backing.items()
                if d == path
            ]
            disks.append(
                {"name": name, "path": path, "size": G8 // 2 if name == "sdd" else G8, "type": "disk",
                 "serial": serial, "fstype": "crypto_LUKS" if path in self.luks else None, "children": kids or None}
            )  # fmt: skip
        return {"blockdevices": disks}

    def show(self):
        rows = "".join(f"\tdevid    {n} size {G8} used 1 path {p}\n" for n, p in self.members)
        return f"Label: 'vault'  uuid: f\n{rows}"

    def end_copy(self):
        self.members = [(1, self.path(pool_luks.copy_name("vault", 0))), (2, self.path("kb-vault-1"))]
        self.replace = FINISHED

    def __call__(self, cmd, feed=None):
        self.seen.append(cmd)
        if feed is not None:
            self.fed.append((cmd, feed))
        if cmd[:2] == ["lsblk", "-J"]:
            if "-d" in cmd:
                return 0, json.dumps({"blockdevices": [{"path": str(self.dev / n), "size": G8} for n in SERIALS]}), ""
            return 0, json.dumps(self.tree()), ""
        if cmd[0] == "cryptsetup":
            return self.cryptsetup(cmd, feed)
        if cmd[:3] == ["btrfs", "filesystem", "show"]:
            return (1, "", "no such") if self.show_fails else (0, self.show(), "")
        if cmd[:3] == ["btrfs", "filesystem", "df"]:
            return 0, "Data, RAID1: total=1, used=1\nMetadata, RAID1: total=1, used=1\n", ""
        if cmd[:3] == ["btrfs", "replace", "status"]:
            return 0, self.replace, ""
        if cmd[:3] == ["btrfs", "replace", "start"]:
            if self.refuse:
                return 1, "", "ERROR: ioctl(DEV_REPLACE_START) failed"
            self.replace = "0.0% done, 0 write errs, 0 uncorr. read errs"
            return 0, "", ""
        if cmd[:3] == ["btrfs", "scrub", "status"]:
            return 0, "Status: finished\n", ""
        if cmd[:3] == ["btrfs", "balance", "status"]:
            return 0, "No balance found\n", ""
        if cmd[0] == "blkid":
            return self.blkid
        if cmd[:2] == ["wipefs", "-a"]:
            gone = self.luks.pop(cmd[2], None)
            if gone:
                os.remove(self.by_uuid / gone)
        return 0, "", ""

    def cryptsetup(self, cmd, feed):
        if cmd[1] == "open" and "--test-passphrase" in cmd:
            return (0, "", "") if feed == KEY else (2, "", "No key available with this passphrase.")
        if cmd[1] == "luksFormat":
            self.at_format.append(pool_registry.find("vault") or {})
            self.format(cmd[cmd.index("--uuid") + 1], cmd[-1])
            return 0, "", ""
        if cmd[1] == "open":
            if feed != KEY:
                return 2, "", "No key available with this passphrase."
            self.open(next(u for d, u in self.luks.items() if d == os.path.realpath(cmd[-2])), cmd[-1])
            return 0, "", ""
        if cmd[1] == "close":
            if cmd[2] in self.busy:
                return 5, "", f"Device {cmd[2]} is still in use."
            os.remove(self.mapper / cmd[2])
            self.backing.pop(cmd[2], None)
        return 0, "", ""

    def ran(self, *words):
        return [c for c in self.seen if c[: len(words)] == list(words)]


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.config.POOL_PATH", "/")  # any folder is inside the storage folder here
    b = Box(tmp_path)
    monkeypatch.setattr(pool_luks, "MAPPER_DIR", str(b.mapper))
    monkeypatch.setattr(pool_luks, "BY_UUID", str(b.by_uuid))
    monkeypatch.setattr(pool_registry, "DATA_DIR", str(tmp_path / "data"))
    pool_registry.record("vault", "btrfs", "raid1", "f", [], POOL.mountpoint, luks=[U0, U1])
    monkeypatch.setattr(pool_encryption, "has_saved_key", lambda pool_id: True)
    monkeypatch.setattr(pool_encryption, "unseal_key", lambda pool_id, do=None: KEY)
    monkeypatch.setattr(rot, "read", lambda key_dir, pool_id: None)
    monkeypatch.setattr(pool_keybox, "from_pool", lambda row, do: "")
    monkeypatch.setattr(dr, "by_id", lambda path: path)
    monkeypatch.setattr(dr, "_watch_rebuild", lambda mount, run: None)
    return b


def _row():
    return pool_registry.find("vault")


# --- when it is offered -----------------------------------------------------------------------------
def test_an_encrypted_mirror_is_offered_when_the_machine_keeps_its_key(box):
    p = sc.plan(POOL, box)
    assert p["can"] is True and p["luks"] is True and p["why"] == ""
    assert [(m["serial"], m["state"]) for m in p["members"]] == [("OLD1", "ONLINE"), ("GOOD2", "ONLINE")]
    assert [s["serial"] for s in p["spares"]] == ["SPARE3"]  # the smaller drive is no spare
    assert not box.ran("cryptsetup") and not box.ran("blkid")  # deciding only reads


@pytest.mark.parametrize("why", ["needs_key", "busy_key", "busy_rebuild"])
def test_no_key_a_waiting_new_key_or_an_unsettled_copy_is_not_offered(box, monkeypatch, why):
    if why == "needs_key":
        monkeypatch.setattr(pool_encryption, "has_saved_key", lambda pool_id: False)
    elif why == "busy_key":
        monkeypatch.setattr(rot, "read", lambda key_dir, pool_id: {"state": "pending"})
    else:
        pool_registry.set_luks_copy("vault", {"slot": 0, "uuid": "33333333-3333-4333-8333-333333333333", "old": U0})
    p = sc.plan(POOL, box)
    assert p["can"] is False and p["why"] == why and sc.WHY[why]
    with pytest.raises(dr.ReplaceError) as e:
        sc.start(POOL, "OLD1", "SPARE3", box)
    assert e.value.key == why and not box.ran("cryptsetup", "luksFormat")


def test_an_encrypted_ext4_pool_is_one_drive_and_still_not_copied(box):
    pool = SimpleNamespace(**{**vars(POOL), "fs_type": "ext4"})
    assert sc.plan(pool, box)["why"] == "no_copy"


@pytest.mark.parametrize(
    ("spare", "change", "key"),
    [
        ("SPARE3", {"blkid": (0, "PTTYPE=gpt\n", "")}, "not_empty"),
        ("SMALL4", {}, "no_spare"),
        ("SPARE3", {"replace": RUNNING}, "busy_rebuild"),
        ("GOOD2", {}, "no_spare"),
    ],
)
def test_the_refusals_keep_their_words_and_touch_nothing(box, spare, change, key):
    for attr, value in change.items():
        setattr(box, attr, value)
    with pytest.raises(dr.ReplaceError) as e:
        sc.start(POOL, "OLD1", spare, box)
    assert e.value.key == key and str(e.value) == sc.WHY[key]
    assert not box.ran("cryptsetup", "luksFormat") and not box.ran("btrfs", "replace", "start")
    assert "luks_copy" not in _row()


def test_a_saved_key_that_does_not_open_the_drive_starts_nothing(box, monkeypatch):
    monkeypatch.setattr(pool_encryption, "unseal_key", lambda pool_id, do=None: "Dummy-Other-77")
    with pytest.raises(dr.ReplaceError) as e:
        sc.start(POOL, "OLD1", "SPARE3", box)
    assert e.value.key == "needs_key" and not box.ran("cryptsetup", "luksFormat") and "luks_copy" not in _row()
    monkeypatch.setattr(pool_encryption, "unseal_key", lambda pool_id, do=None: (_ for _ in ()).throw(ValueError()))
    with pytest.raises(dr.ReplaceError) as e:
        sc.start(POOL, "OLD1", "SPARE3", box)
    assert e.value.key == "needs_key"


def test_a_failing_drive_not_open_in_its_place_is_refused(box):
    os.rename(box.mapper / "kb-vault-0", box.mapper / "elsewhere")  # btrfs names a device not opened as place 0
    box.backing["elsewhere"] = box.backing.pop("kb-vault-0")
    box.members[0] = (1, box.path("elsewhere"))
    with pytest.raises(dr.ReplaceError) as e:
        sc.start(POOL, "OLD1", "SPARE3", box)
    assert e.value.key == "no_member" and not box.ran("cryptsetup", "luksFormat")


# --- the start --------------------------------------------------------------------------------------
def test_the_spare_is_recorded_first_then_encrypted_opened_beside_and_copied_onto(box, caplog):
    caplog.set_level("DEBUG")
    done = sc.start(POOL, "OLD1", "SPARE3", box)
    assert done["started"] is True and done["new"] == pool_luks.mapped("vault", 0)
    assert (done["failing"], done["spare"], done["kind"]) == ("OLD1", "SPARE3", "free")
    copy = _row()["luks_copy"]
    assert copy == {"slot": 0, "uuid": copy["uuid"], "old": U0, "spare": "SPARE3", "at": copy["at"]}
    assert isinstance(copy["at"], int) and copy["at"] > 0  # when: a lost start's copy is taken up after a while
    assert done["copy_uuid"] == copy["uuid"]  # the web side's row names the note it follows
    assert box.at_format == [{**box.at_format[0], "luks_copy": copy}]  # written before the spare was touched
    fmt = box.ran("cryptsetup", "luksFormat")[0]
    assert fmt[fmt.index("--uuid") + 1] == copy["uuid"] and fmt[-1] == str(box.dev / "sdc") and "luks2" in fmt
    assert box.ran("cryptsetup", "open", "--key-file=-")[-1][-1] == "kb-vault-0-copy"
    assert box.ran("btrfs", "replace", "start") == [
        ["btrfs", "replace", "start", "-f", "-r", "1", box.path("kb-vault-0-copy"), POOL.mountpoint]
    ]
    assert _row()["luks"] == [U0, U1]  # the old drive keeps its place until the copy is verified
    assert os.path.exists(box.mapper / "kb-vault-0")  # and stays open
    assert all(f == KEY for _, f in box.fed) and not any(KEY in " ".join(c) for c in box.seen)
    assert KEY not in caplog.text


def test_the_key_box_goes_onto_the_spare_too(box, monkeypatch):
    monkeypatch.setattr(pool_keybox, "from_pool", lambda row, do: "a box")
    wrote = []
    monkeypatch.setattr(pool_keybox, "luks_write", lambda dev, text, do: wrote.append((dev, text)) or True)
    sc.start(POOL, "OLD1", "SPARE3", box)
    assert wrote == [(str(box.dev / "sdc"), "a box")]


def test_a_refused_copy_closes_and_wipes_the_spare_and_takes_the_note_away(box):
    box.refuse = True
    with pytest.raises(dr.ReplaceError) as e:
        sc.start(POOL, "OLD1", "SPARE3", box)
    assert e.value.key == "failed"
    assert ["cryptsetup", "close", "kb-vault-0-copy"] in box.seen
    assert box.ran("wipefs", "-a") == [["wipefs", "-a", str(box.dev / "sdc")]]
    assert "luks_copy" not in _row() and _row()["luks"] == [U0, U1]
    assert sc.plan(POOL, box)["can"] is True  # offered again: the spare is empty


def test_a_spare_that_cannot_be_encrypted_takes_the_note_away(box, monkeypatch):
    real = box.cryptsetup
    monkeypatch.setattr(
        box, "cryptsetup", lambda cmd, feed: (1, "", "busy") if cmd[1] == "luksFormat" else real(cmd, feed)
    )
    with pytest.raises(dr.ReplaceError) as e:
        sc.start(POOL, "OLD1", "SPARE3", box)
    assert e.value.key == "failed" and "encrypted" in str(e.value)
    assert "luks_copy" not in _row() and not box.ran("wipefs")


def test_a_leftover_spare_mapping_refuses(box):
    (box.mapper / "kb-vault-0-copy").write_text("")
    with pytest.raises(dr.ReplaceError) as e:
        sc.start(POOL, "OLD1", "SPARE3", box)
    assert e.value.key == "busy_rebuild" and "luks_copy" not in _row()


# --- a restart in the middle --------------------------------------------------------------------------
def _restart(box):
    for name in list(box.backing):
        os.remove(box.mapper / name)
    box.backing.clear()


def test_a_restart_in_the_middle_opens_the_old_drive_and_the_spare_before_the_mount(box):
    sc.start(POOL, "OLD1", "SPARE3", box)
    box.replace = RUNNING
    _restart(box)
    row = _row()
    assert pool_registry.unsafe(row) == ""
    assert not pool_luks.is_open(row)  # bring_back mounts nothing before its drives are open
    pool_luks.open_all(row, KEY, box)
    assert sorted(box.backing) == ["kb-vault-0", "kb-vault-0-copy", "kb-vault-1"]
    assert box.backing["kb-vault-0"] == str(box.dev / "sda") and box.backing["kb-vault-0-copy"] == str(box.dev / "sdc")
    assert pool_luks.is_open(row)
    os.remove(box.mapper / "kb-vault-0-copy")
    assert not pool_luks.is_open(row)  # the pool is not mounted without the spare: btrfs would refuse
    assert sc.finish(POOL, "OLD1", "SPARE3", box) == {"ended": False, "joined": False, "old_out": False}
    assert _row()["luks"] == [U0, U1] and "luks_copy" in _row()


def test_close_all_closes_the_spare_too(box):
    sc.start(POOL, "OLD1", "SPARE3", box)
    pool_luks.close_all(_row(), box)
    assert box.backing == {}


def test_a_restart_before_the_spare_was_written_rolls_back_cleanly(box):
    copy = {"slot": 0, "uuid": "44444444-4444-4444-8444-444444444444", "old": U0, "spare": "SPARE3"}
    pool_registry.set_luks_copy("vault", copy)
    _restart(box)
    pool_luks.open_all(_row(), KEY, box)  # the spare's container is not there: the pool opens as before
    assert sorted(box.backing) == ["kb-vault-0", "kb-vault-1"] and pool_luks.is_open(_row())
    end = sc.finish(POOL, "OLD1", "SPARE3", box)
    assert end == {"ended": True, "joined": False, "old_out": False, "rolled_back": True}
    assert "luks_copy" not in _row() and not box.ran("wipefs") and not box.ran("cryptsetup", "close")


# --- the end ----------------------------------------------------------------------------------------
def test_a_verified_copy_switches_the_record_and_closes_the_old_drive(box):
    sc.start(POOL, "OLD1", "SPARE3", box)
    copy = _row()["luks_copy"]
    box.end_copy()
    end = sc.finish(POOL, "OLD1", "SPARE3", box)
    assert end == {"ended": True, "joined": True, "old_out": True, "switched": True}
    assert _row()["luks"] == [copy["uuid"], U1] and "luks_copy" not in _row()
    assert ["cryptsetup", "close", "kb-vault-0"] in box.seen and "kb-vault-0" not in box.backing
    assert not box.ran("wipefs")  # the old drive is left as it is, for removal
    assert pool_luks.is_open(_row())  # the spare still counts under its second name until the next start
    assert sc.finish(POOL, "OLD1", "SPARE3", box) == {"ended": True, "joined": True, "old_out": True}  # once
    assert U0 not in pool_registry.luks_uuids()  # the old drive is no pool's: Storage offers to erase it


def test_after_the_switch_the_next_start_opens_the_spare_in_the_old_drives_place(box):
    sc.start(POOL, "OLD1", "SPARE3", box)
    box.end_copy()
    sc.finish(POOL, "OLD1", "SPARE3", box)
    _restart(box)
    pool_luks.open_all(_row(), KEY, box)
    assert box.backing == {"kb-vault-0": str(box.dev / "sdc"), "kb-vault-1": str(box.dev / "sdb")}


def test_a_stop_between_the_switch_and_the_close_is_finished_next_time(box, monkeypatch):
    sc.start(POOL, "OLD1", "SPARE3", box)
    box.end_copy()
    box.busy.add("kb-vault-0")
    assert sc.finish(POOL, "OLD1", "SPARE3", box)["switched"] is True  # the record first; the close waits
    assert "kb-vault-0" in box.backing
    pool_luks.open_all(_row(), KEY, box)  # place 0 is open already (both names): nothing opened twice
    assert len(box.ran("cryptsetup", "open", "--key-file=-")) == 1  # only the start's


def test_a_cancelled_copy_is_rolled_back_and_told_as_stopped(box):
    sc.start(POOL, "OLD1", "SPARE3", box)
    box.replace = CANCELED
    end = sc.finish(POOL, "OLD1", "SPARE3", box)
    assert end == {"ended": True, "joined": False, "old_out": False, "rolled_back": True}
    assert _row()["luks"] == [U0, U1] and "luks_copy" not in _row()
    assert box.ran("wipefs", "-a") == [["wipefs", "-a", str(box.dev / "sdc")]]
    assert "kb-vault-0" in box.backing  # the pool goes on from the old drive


def test_a_spare_btrfs_still_holds_is_not_wiped(box):
    sc.start(POOL, "OLD1", "SPARE3", box)
    box.replace = CANCELED
    box.busy.add("kb-vault-0-copy")
    assert sc.finish(POOL, "OLD1", "SPARE3", box) == {"ended": False, "joined": False, "old_out": False}
    assert not box.ran("wipefs") and "luks_copy" in _row()


def test_nothing_is_settled_when_the_pools_status_cannot_be_read(box):
    sc.start(POOL, "OLD1", "SPARE3", box)
    box.replace = CANCELED
    box.show_fails = True
    assert sc.finish(POOL, "OLD1", "SPARE3", box)["ended"] is False
    assert not box.ran("cryptsetup", "close") and "luks_copy" in _row()


def test_a_container_not_on_the_spare_is_never_wiped(box):
    copy = {"slot": 0, "uuid": "55555555-5555-4555-8555-555555555555", "old": U0, "spare": "SPARE3"}
    pool_registry.set_luks_copy("vault", copy)
    box.format(copy["uuid"], str(box.dev / "sdd"))  # someone's container with that id, on another drive
    assert sc.finish(POOL, "OLD1", "SPARE3", box)["rolled_back"] is True
    assert not box.ran("wipefs")


def test_both_still_members_waits(box):
    sc.start(POOL, "OLD1", "SPARE3", box)
    box.replace = FINISHED
    box.members.append((0, box.path("kb-vault-0-copy")))
    assert sc.finish(POOL, "OLD1", "SPARE3", box)["ended"] is False and "luks_copy" in _row()


def test_a_record_the_copy_cannot_read_settles_nothing(box, monkeypatch):
    monkeypatch.setattr(
        pool_registry, "find", lambda name: {"name": "vault", "luks": [U0, U1], "luks_copy": {"slot": 9}}
    )
    assert scl.finish(POOL, {"progress": {}, "members": [{}]}, "OLD1", "SPARE3", box)["ended"] is False


def test_a_changed_record_is_not_switched(box):
    sc.start(POOL, "OLD1", "SPARE3", box)
    copy = _row()["luks_copy"]
    rows = pool_registry.load()
    rows[0]["luks"][0] = "66666666-6666-4666-8666-666666666666"
    pool_registry._save(rows)
    box.end_copy()
    assert sc.finish(POOL, "OLD1", "SPARE3", box)["switched"] is False
    assert _row()["luks_copy"] == copy and not box.ran("cryptsetup", "close")


# --- the record ----------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "copy",
    [
        {"slot": 2, "uuid": "33333333-3333-4333-8333-333333333333"},
        {"slot": True, "uuid": "33333333-3333-4333-8333-333333333333"},
        {"slot": 0, "uuid": "--help"},
        {"slot": 0, "uuid": U1},
        "not a dict",
    ],
)
def test_a_record_of_a_copy_kiboto_did_not_write_is_not_acted_on(copy):
    row = {"name": "vault", "fs_type": "btrfs", "mountpoint": "/mnt/storage/vault", "luks": [U0, U1], "luks_copy": copy}
    assert pool_registry.unsafe(row)
    with pytest.raises(ValueError):
        pool_luks.copy_of(row)


def test_the_spare_being_filled_counts_as_the_pools_drive(box):
    pool_registry.set_luks_copy("vault", {"slot": 1, "uuid": "77777777-7777-4777-8777-777777777777", "old": U1})
    assert "77777777-7777-4777-8777-777777777777" in pool_registry.luks_uuids()
    assert not pool_registry.set_luks_copy("other", None) and not pool_registry.switch_luks_copy("other")


def test_a_new_key_is_not_made_while_a_drive_is_copied(box, monkeypatch):
    pool_registry.set_luks_copy("vault", {"slot": 0, "uuid": "33333333-3333-4333-8333-333333333333", "old": U0})
    monkeypatch.setattr(pool_encryption, "encryption_status", lambda pool_id, do=None: (True, False))
    monkeypatch.setattr(pool_encryption, "_settle_new_key", lambda pool_id, do: None)
    with pytest.raises(ValueError, match="being copied"):
        pool_encryption.rotate_key_here("vault", do=box)


def test_the_adapter_runs_the_encrypted_copy_in_its_door_operations(box, monkeypatch):
    from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter

    a = GenericLinuxStorageAdapter.__new__(GenericLinuxStorageAdapter)
    monkeypatch.setattr(a, "resolve_pool", lambda pid: POOL)
    monkeypatch.setattr(a, "_run_cmd", box)
    assert a._copy_to_spare_here("vault", "OLD1", "SPARE3")["started"] is True
    box.end_copy()
    assert a._finish_spare_copy_here("vault", "OLD1", "SPARE3")["switched"] is True
