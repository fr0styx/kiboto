"""STORAGE-2: a removed person's private folder that is still in use (an SMB or SFTP session of
theirs holds it) is let go and tried again, then set aside under a name no person has; a new person
with the same name always gets a fresh, empty folder. zfs, umount, smbcontrol and the SFTP restart
are fakes here."""

import os
import stat
import time

import pytest

from backend.services import door_homes, homes_versions, host_door, person_sessions
from backend.services import user_spaces as us

RETIRE = us.retire_home  # without a session closer: the fixture hands one in for the other tests


@pytest.fixture(autouse=True)
def quiet(monkeypatch, tmp_path):
    """No real command runs: zfs, btrfs, umount, smbstatus/smbcontrol and the SFTP/WebDAV restart."""
    homes = tmp_path / "homes"
    homes.mkdir()
    monkeypatch.setattr(us, "homes_root", lambda: str(homes))
    # A real account of the same name can override homes_root with its own folder.
    monkeypatch.setattr("backend.users_db.get_user_by_username", lambda name: None)
    monkeypatch.setattr(us, "_through_door", lambda: False)
    monkeypatch.setattr(us, "_serves_files", lambda: False)
    monkeypatch.setattr(us, "_btrfs", lambda args: False)
    monkeypatch.setattr(us, "_cmd", lambda args: False)
    monkeypatch.setattr(us, "_own_dataset", lambda path: None)
    monkeypatch.setattr(us, "_refuse_on_system_disk", lambda home, **_kw: None)
    monkeypatch.setattr(us.fs_quota, "zfs_child_dataset", lambda *a, **_kw: None)
    monkeypatch.setattr(homes_versions, "person_snapshots", lambda person, **_kw: [])
    monkeypatch.setattr(homes_versions, "drop_person_snapshots", lambda person, **_kw: 0)
    let = []
    real = us.retire_home
    monkeypatch.setattr(us, "retire_home", lambda *a, **kw: real(*a, let_go=let.append, **kw))  # as the route calls it
    return homes, let


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def test_a_busy_zfs_folder_is_let_go_and_deleted_on_the_second_try(monkeypatch, quiet):
    homes, let = quiet
    (homes / "sam").mkdir()
    monkeypatch.setattr(us, "_own_dataset", lambda path: "tank/homes/sam")
    ran = []

    def zfs(args):
        ran.append(args)
        return len([a for a in ran if a[0] == "destroy"]) > 1  # busy the first time only

    monkeypatch.setattr(us, "_zfs", zfs)
    assert us.retire_home("sam", "delete") == {"files": "deleted"}
    assert let == ["sam"]
    assert ran == [["destroy", "-r", "tank/homes/sam"], ["destroy", "-r", "tank/homes/sam"]]


def test_a_zfs_folder_still_busy_is_renamed_without_unmounting_then_taken_off_its_place(monkeypatch, quiet):
    homes, let = quiet
    (homes / "sam").mkdir()
    monkeypatch.setattr(us, "_own_dataset", lambda path: "tank/homes/sam")
    ran = []
    monkeypatch.setattr(us, "_zfs", lambda args: ran.append(args) or args[:2] == ["rename", "-u"] or args[0] == "mount")
    monkeypatch.setattr(us, "_cmd", lambda args: ran.append(args) or True)
    got = us.retire_home("Sam", "delete")
    aside = f".retired-sam-{_today()}"
    assert got == {"files": "set_aside", "where": str(homes / aside), "busy": True}
    assert let == ["Sam"]
    assert ran[-4:] == [
        ["rename", "tank/homes/sam", f"tank/homes/{aside}"],
        ["rename", "-u", "tank/homes/sam", f"tank/homes/{aside}"],
        ["umount", "-l", str(homes / "sam")],
        ["mount", f"tank/homes/{aside}"],
    ]
    assert not (homes / "sam").exists()  # the empty folder it was mounted on went too


def test_a_dataset_that_stays_mounted_is_an_error_not_a_folder_for_the_next_person(monkeypatch, quiet):
    homes, _let = quiet
    (homes / "sam").mkdir()
    monkeypatch.setattr(us, "_own_dataset", lambda path: "tank/homes/sam")
    monkeypatch.setattr(us, "_zfs", lambda args: args[:2] == ["rename", "-u"])
    with pytest.raises(OSError, match="still mounted"):
        us.retire_home("sam", "delete")  # the route says "could not be handled"; nothing is given out


def test_a_busy_folder_is_set_aside_closed_and_the_next_sam_gets_an_empty_one(monkeypatch, quiet):
    homes, let = quiet
    old = homes / "sam"
    old.mkdir()
    (old / "diary.txt").write_text("mine")

    def busy(path):
        raise OSError(16, "Device or resource busy")

    monkeypatch.setattr(us, "_remove", busy)
    got = us.retire_home("sam", "delete")
    aside = homes / f".retired-sam-{_today()}"
    assert got["files"] == "set_aside" and got["where"] == str(aside)
    assert (aside / "diary.txt").read_text() == "mine"
    assert stat.S_IMODE(os.stat(aside).st_mode) == 0o700
    assert let == ["sam"]
    home, _made = us.make_home("sam")  # a new person with the same name
    assert home == str(old) and os.listdir(home) == []


def test_keep_still_busy_is_kept_under_the_former_name(monkeypatch, quiet):
    homes, _let = quiet
    (homes / "sam").mkdir()
    tries = []

    def rename(src, dest):
        tries.append(dest)
        raise OSError(16, "busy")

    monkeypatch.setattr(us, "_rename", rename)
    got = us.retire_home("sam", "keep")
    former = homes / f"sam-former-{_today()}"
    assert got == {"files": "kept", "where": str(former), "busy": True} and former.is_dir()
    assert len(tries) == 2  # once before their sessions were ended, once after


def test_the_door_is_asked_again_with_aside_after_the_sessions_are_ended(monkeypatch, quiet):
    from backend import door

    homes, let = quiet
    asked = []

    def call(op, **kw):
        asked.append((op, kw))
        if not kw["aside"]:
            raise door.DoorError("cannot destroy 'tank/homes/sam': dataset is busy", "runtime")
        return {"files": "set_aside", "where": str(homes / ".retired-sam")}

    monkeypatch.setattr(us, "_through_door", lambda: True)
    monkeypatch.setattr(door, "call", call)
    assert us.retire_home("sam", "delete")["files"] == "set_aside"
    assert [kw["aside"] for _op, kw in asked] == [False, True] and let == ["sam"]
    for op, kw in asked:  # what the web process sends is what the door takes
        host_door._checked({"op": op, "args": kw})


def test_a_refusal_in_the_door_is_not_retried(monkeypatch, quiet):
    from backend import door

    _homes, let = quiet

    def call(op, **kw):
        raise door.DoorError("only the folder of a person who was removed is retired", "value")

    monkeypatch.setattr(us, "_through_door", lambda: True)
    monkeypatch.setattr(door, "call", call)
    with pytest.raises(ValueError):
        us.retire_home("sam", "delete")
    assert let == []


@pytest.mark.parametrize(
    "kind, message",
    [
        ("permission", "/x/homes/sam is not a folder"),
        ("other", "[Errno 40] Too many levels of symbolic links: '/x/homes'"),
        ("not_found", "no homes folder"),
    ],
)
def test_a_link_or_missing_folder_is_not_tried_again(monkeypatch, quiet, kind, message):
    from backend import door

    _homes, let = quiet
    asked = []

    def call(op, **kw):
        asked.append(kw["aside"])
        raise door.DoorError(message, kind)

    monkeypatch.setattr(us, "_through_door", lambda: True)
    monkeypatch.setattr(door, "call", call)
    with pytest.raises(OSError):
        us.retire_home("sam", "delete")
    assert asked == [False] and let == []  # no session ended, nothing set aside


@pytest.fixture
def door_homes_at(monkeypatch, tmp_path):
    """Inside the root service: the homes folder in a pool under the storage folder, reached only as
    a folder held open (door_homes), as tests/test_au10_door_homes.py sets it up."""
    from backend import config, door
    from backend.hardware.pal import system_disk

    pool = tmp_path / "storage" / "P"
    (pool / "homes").mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "storage"))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [])
    monkeypatch.setenv(door.IN_DOOR, "1")
    monkeypatch.setattr("backend.places.homes_root", lambda: str(pool / "homes"))
    monkeypatch.setattr(door_homes, "_ok", lambda args, timeout=60: False)  # no btrfs, zfs or umount here
    monkeypatch.setattr(door_homes, "_run", lambda args, timeout=60: None)
    monkeypatch.setattr(system_disk, "applies", lambda: False)
    monkeypatch.setattr("backend.users_db.get_user_by_username", lambda u: {"username": u} if u == "ana" else None)
    return pool / "homes"


def test_the_door_sets_aside_only_when_asked(monkeypatch, door_homes_at):
    root = door_homes_at
    (root / "sam").mkdir()
    (root / "sam" / "diary.txt").write_text("mine")
    monkeypatch.setattr(door_homes, "_remove", lambda hfd, r, name: (_ for _ in ()).throw(OSError(16, "busy")))
    run = host_door.OPERATIONS["files.retire_home"].run
    with pytest.raises(OSError):
        run(username="sam", files="delete", give_to="", aside=False)
    got = run(username="sam", files="delete", give_to="", aside=True)
    aside = root / f".retired-sam-{_today()}"
    assert got == {"files": "set_aside", "where": str(aside), "busy": True}
    assert not (root / "sam").exists() and (aside / "diary.txt").read_text() == "mine"
    assert stat.S_IMODE(os.stat(aside).st_mode) == 0o700


def test_the_door_sets_a_busy_dataset_aside_by_name_in_the_held_folder(monkeypatch, door_homes_at):
    root = door_homes_at
    (root / "sam").mkdir()
    ran = []

    def ok(args, timeout=60):
        ran.append(args)
        if args[:2] == ["zfs", "mount"]:  # mounted at its new name
            os.mkdir(root / f".retired-sam-{_today()}")
        return args[:3] in (["zfs", "rename", "-u"], ["umount", "-l", "--"], ["zfs", "mount", "--"])

    monkeypatch.setattr(door_homes, "_dataset_of", lambda fd, where: "tank/homes/sam")
    monkeypatch.setattr(door_homes, "_ok", ok)
    got = us.retire_in_door("sam", "delete", aside=True)
    new = f"tank/homes/.retired-sam-{_today()}"
    assert got["files"] == "set_aside"
    assert ran[0] == ["zfs", "destroy", "-r", "--", "tank/homes/sam"]  # busy
    assert ran[1:3] == [
        ["zfs", "rename", "--", "tank/homes/sam", new],
        ["zfs", "rename", "-u", "--", "tank/homes/sam", new],
    ]
    assert ran[3][:3] == ["umount", "-l", "--"] and ran[3][3].endswith("/sam")
    assert ran[4:] == [["zfs", "mount", "--", new]]
    assert not (root / "sam").exists()


def test_a_link_put_in_place_of_a_busy_folder_is_never_set_aside(monkeypatch, door_homes_at, tmp_path):
    root = door_homes_at
    victim = tmp_path / "elsewhere"
    victim.mkdir()
    (root / "sam").mkdir()

    def busy_then_swapped(hfd, r, name):
        os.rmdir(root / "sam")
        os.symlink(victim, root / "sam")  # swapped for a link while it was being handled
        raise OSError(16, "busy")

    monkeypatch.setattr(door_homes, "_remove", busy_then_swapped)
    with pytest.raises(PermissionError):
        us.retire_in_door("sam", "delete", aside=True)
    assert (root / "sam").is_symlink() and victim.is_dir() and not list(root.glob(".retired-*"))
    with pytest.raises(PermissionError):
        door_homes.set_aside("sam")


def test_in_the_door_a_folder_left_by_a_removed_person_is_set_aside_first(monkeypatch, door_homes_at):
    from backend import owned
    from backend.services import smb_accounts

    root = door_homes_at
    (root / "ana").mkdir()
    (root / "ana" / "diary.txt").write_text("not yours")
    monkeypatch.setattr(us, "_serves_files", lambda: True)
    monkeypatch.setattr(owned, "to_person", lambda *a, **_kw: True)
    monkeypatch.setattr(owned, "grant_web_user", lambda *a, **_kw: True)
    monkeypatch.setattr(smb_accounts, "FIRST_UID", 0)
    monkeypatch.setattr(smb_accounts, "uid_of", lambda name: os.getuid() + 1)  # the new ana's number
    home, _made = us.make_home("ana")
    assert os.listdir(home) == []
    assert (root / f".retired-ana-{_today()}" / "diary.txt").read_text() == "not yours"
    monkeypatch.setattr(smb_accounts, "uid_of", lambda name: os.getuid())  # their own folder stays theirs
    (root / "ana" / "mine.txt").write_text("x")
    us.make_home("ana")
    assert os.listdir(root / "ana") == ["mine.txt"]


def test_outside_the_door_a_link_is_not_set_aside(quiet, tmp_path):
    homes, _let = quiet
    victim = tmp_path / "elsewhere"
    victim.mkdir()
    os.symlink(victim, homes / "sam")
    with pytest.raises(PermissionError):
        us.set_aside("sam", str(homes / "sam"))
    assert (homes / "sam").is_symlink() and victim.is_dir()


def test_let_go_ends_only_their_smb_sessions_and_restarts_sftp(monkeypatch):
    from backend.services import file_sign_ins, smb_sessions

    sessions = [
        {"pid": 11, "username": "WORKGROUP\\Sam"},
        {"pid": 12, "username": "ben"},
        {"pid": 13, "username": "sam"},
    ]
    monkeypatch.setattr(smb_sessions, "list_sessions", lambda: {"supported": True, "sessions": sessions})
    ended = []
    monkeypatch.setattr(smb_sessions, "disconnect_session", lambda pid: ended.append(pid) or {})
    monkeypatch.setattr(file_sign_ins, "again", lambda: ["sftp"])
    assert person_sessions.let_go("sam") == {"smb": 2, "restarted": ["sftp"]}
    assert ended == [11, 13]

    def no_samba():
        raise RuntimeError("smbstatus failed")

    monkeypatch.setattr(smb_sessions, "list_sessions", no_samba)
    assert person_sessions.let_go("sam") == {"smb": 0, "restarted": ["sftp"]}  # the folder is tried again either way


def test_a_folder_left_by_a_removed_person_is_set_aside_before_a_new_person_gets_it(monkeypatch, quiet):
    from backend import owned
    from backend.services import smb_accounts

    homes, _let = quiet
    old = homes / "sam"
    old.mkdir()
    (old / "diary.txt").write_text("not yours")
    monkeypatch.setattr(us, "_serves_files", lambda: True)
    monkeypatch.setattr(owned, "to_person", lambda *a, **_kw: True)
    monkeypatch.setattr(owned, "grant_web_user", lambda *a, **_kw: True)
    monkeypatch.setattr(smb_accounts, "FIRST_UID", 0)  # the test's own number counts as one of Kiboto's
    monkeypatch.setattr(smb_accounts, "uid_of", lambda name: os.getuid() + 1)  # the new sam's number
    home, _made = us.make_home("sam")
    assert os.listdir(home) == []
    assert (homes / f".retired-sam-{_today()}" / "diary.txt").read_text() == "not yours"
    monkeypatch.setattr(smb_accounts, "uid_of", lambda name: os.getuid())  # their own folder stays theirs
    (old / "mine.txt").write_text("x")
    us.make_home("sam")
    assert os.listdir(old) == ["mine.txt"]


def test_the_delete_route_hands_the_session_closer_in(monkeypatch):
    from backend.api import auth

    got = []
    monkeypatch.setattr(
        "backend.services.user_spaces.retire_home", lambda *a, **kw: got.append(kw["let_go"]) or {"files": "none"}
    )
    assert auth._retire_files({"username": "sam"}, "delete", "", "/x/homes/sam") == {"files": "none"}
    assert got == [person_sessions.let_go]


def test_without_a_session_closer_it_is_still_tried_again_and_set_aside(monkeypatch, quiet):
    homes, let = quiet
    (homes / "sam").mkdir()
    monkeypatch.setattr(us, "_remove", lambda path: (_ for _ in ()).throw(OSError(16, "busy")))
    assert RETIRE("sam", "delete")["files"] == "set_aside" and let == []


def test_the_delete_route_answers_when_the_door_went_away(monkeypatch):
    from backend import door
    from backend.api import auth

    monkeypatch.setattr(
        "backend.services.user_spaces.retire_home",
        lambda *a, **_kw: (_ for _ in ()).throw(door.DoorLost("the door did not finish answering")),
    )
    got = auth._retire_files({"username": "sam"}, "delete", "", "/x/homes/sam")
    assert got["files"] == "error"
