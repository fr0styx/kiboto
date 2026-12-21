"""crypttidy-1: the host door's crypt.tidy. A making of an encrypted shared folder that failed leaves
its hidden folder for the files, <parent>/.kiboto-crypt/<name>, which only root may remove on Kiboto
OS. The door removes only that folder, only while it is empty or holds only gocryptfs's first files
of that making, nothing is mounted there and no record names a folder there; it refuses anything
else with a plain reason, never removes a tree and never follows a link. The web process asks it
right after a failed making was taken off."""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import uuid
from pathlib import Path

import pytest

from backend import config, door, encrypted_places
from backend.services import encrypted_share_state as st
from backend.services import encrypted_shares as es
from backend.services import host_door

PASSWORD = "correct horse battery staple"


@pytest.fixture
def top(tmp_path, monkeypatch):
    """A folder inside the storage, the record, the places and the mounts all in test files."""
    where = Path(os.path.realpath(config.POOL_PATH)) / f"tidy-{uuid.uuid4().hex[:8]}"
    where.mkdir(parents=True)
    monkeypatch.setattr(st, "RECORD_FILE", str(tmp_path / "encrypted_shares.json"))
    monkeypatch.setattr(st, "MOUNTINFO", str(tmp_path / "mountinfo"))
    (tmp_path / "mountinfo").write_text("")
    monkeypatch.setattr(encrypted_places, "PLACES_FILE", str(tmp_path / "encrypted_places.json"))
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    yield where
    shutil.rmtree(where, ignore_errors=True)


def _left(top: Path, name: str = "Broken", first_files: bool = False) -> tuple[str, Path]:
    """What a failed making left: the shared folder's path and its hidden folder."""
    path = str(top / name)
    place = Path(st.cipher_root(path))
    place.mkdir(parents=True)
    if first_files:
        (place / st.DATA).mkdir()
        (place / st.DATA / "gocryptfs.conf").write_text("{}")
        (place / st.DATA / "gocryptfs.diriv").write_bytes(b"0" * 16)
    return path, place


def _mounted(tmp_path: Path, point: str) -> None:
    with open(tmp_path / "mountinfo", "a") as f:
        f.write(f"36 35 0:50 / {point.replace(' ', chr(92) + '040')} rw - fuse.gocryptfs /x rw\n")


def test_an_empty_hidden_folder_is_removed_and_only_it(top):
    path, place = _left(top)
    keep = place.parent / "Other"
    keep.mkdir()
    assert es.tidy_in_door(path) is True
    assert not place.exists() and keep.is_dir() and place.parent.is_dir()  # .kiboto-crypt and others stay
    assert es.tidy_in_door(path) is False  # nothing there any more


def test_gocryptfs_first_files_of_the_failed_making_go_with_it(top):
    path, place = _left(top, first_files=True)
    assert es.tidy_in_door(path) is True and not place.exists()


def test_a_name_with_spaces_and_letters_of_any_language(top):
    path, place = _left(top, "Fotos Großeltern")
    assert es.tidy_in_door(path) is True and not place.exists()


@pytest.mark.parametrize(
    "what",
    ["a file of someone's", "a key box", "a folder in data", "a large conf", "a file beside data", "data a file"],
)
def test_real_data_keeps_it(top, what):
    path, place = _left(top, first_files=True)
    data = place / st.DATA
    if what == "a file of someone's":
        (data / "Qx9-encrypted-name").write_bytes(b"secret")
    elif what == "a key box":
        (place / st.BOX).write_bytes(b"box")
    elif what == "a folder in data":
        (data / "gocryptfs.diriv").unlink()
        (data / "gocryptfs.diriv").mkdir()
    elif what == "a large conf":
        (data / "gocryptfs.conf").write_bytes(b"x" * (64 * 1024 + 1))
    elif what == "a file beside data":
        (place / "notes.txt").write_text("mine")
    elif what == "data a file":
        shutil.rmtree(data)
        data.write_text("x")
    before = sorted(str(p) for p in place.rglob("*"))
    with pytest.raises(ValueError, match="holds more than"):
        es.tidy_in_door(path)
    assert sorted(str(p) for p in place.rglob("*")) == before  # nothing removed, not even the first files


def test_a_mount_keeps_it(top, tmp_path):
    path, place = _left(top, first_files=True)
    for point in (path, str(place), str(place / st.DATA)):
        (tmp_path / "mountinfo").write_text("")
        _mounted(tmp_path, point)
        with pytest.raises(ValueError, match="mounted"):
            es.tidy_in_door(path)
    (tmp_path / "mountinfo").unlink()  # a mount table that cannot be read counts as mounted
    with pytest.raises(ValueError, match="mounted"):
        es.tidy_in_door(path)
    assert place.is_dir()


def test_links_are_never_followed(top, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "gocryptfs.conf").write_text("{}")
    # the hidden folder itself a link
    path = str(top / "Linked")
    Path(st.cipher_root(path)).parent.mkdir(parents=True, exist_ok=True)
    os.symlink(elsewhere, st.cipher_root(path))
    with pytest.raises(ValueError, match="link"):
        es.tidy_in_door(path)
    # data a link, and a first file a link
    path2, place2 = _left(top, "Data link")
    os.symlink(elsewhere, place2 / st.DATA)
    with pytest.raises(ValueError, match="holds more than"):
        es.tidy_in_door(path2)
    path3, place3 = _left(top, "Conf link")
    (place3 / st.DATA).mkdir()
    os.symlink(elsewhere / "gocryptfs.conf", place3 / st.DATA / "gocryptfs.conf")
    with pytest.raises(ValueError, match="holds more than"):
        es.tidy_in_door(path3)
    # the shared folder's place reached through a link
    os.symlink(top, tmp_path / "via")
    with pytest.raises(ValueError, match="through no link"):
        es.tidy_in_door(str(tmp_path / "via" / "Data link"))
    # .kiboto-crypt itself a link
    other = top / "sub"
    other.mkdir()
    os.symlink(elsewhere, other / st.HIDDEN)
    with pytest.raises(ValueError, match="inside"):  # it leads out of the storage
        es.tidy_in_door(str(other / "x"))
    # .kiboto-crypt a file
    flat = top / "flat"
    flat.mkdir()
    (flat / st.HIDDEN).write_text("x")
    with pytest.raises(ValueError, match="link or a file"):
        es.tidy_in_door(str(flat / "x"))
    assert (elsewhere / "gocryptfs.conf").is_file() and os.path.islink(st.cipher_root(path))
    assert os.path.islink(place2 / st.DATA) and os.path.islink(place3 / st.DATA / "gocryptfs.conf")


def test_a_path_outside_the_rules_is_refused(top):
    for bad in (
        "",
        "relative/Broken",
        f"{top}/../Broken",
        f"{top}/Bro\x00ken",
        "/etc/passwd",
        f"{top}/.hidden",
        f"{top}/{st.HIDDEN}",
        f"{top}/{st.HIDDEN}/Broken",
        os.path.realpath(config.POOL_PATH),  # the storage root has no hidden folder beside it
    ):
        with pytest.raises(ValueError):
            es.tidy_in_door(bad)


def test_a_recorded_folder_keeps_it(top):
    path, place = _left(top)
    es.prepare("Broken", path, ["sam"])  # recorded (and registered) while it is being made
    with pytest.raises(ValueError, match="recorded"):
        es.tidy_in_door(path)
    st_record = json.loads(Path(st.RECORD_FILE).read_text())
    st_record["shares"] = {}
    Path(st.RECORD_FILE).write_text(json.dumps(st_record))  # the record gone, the place still registered
    with pytest.raises(ValueError, match="registered"):
        es.tidy_in_door(path)
    assert place.is_dir()


def test_a_removal_that_fails_says_so(top, monkeypatch):
    path, place = _left(top, first_files=True)
    real = os.rmdir

    def busy(p, *a, **kw):
        if p == os.path.basename(place):
            raise OSError(errno.EBUSY, "Device or resource busy")
        return real(p, *a, **kw)

    with monkeypatch.context() as m:
        m.setattr(es.os, "rmdir", busy)
        with pytest.raises(RuntimeError, match="could not be removed"):
            es.tidy_in_door(path)

    def full(p, *a, **kw):
        raise OSError(errno.ENOTEMPTY, "Directory not empty")

    path2, _ = _left(top, "Again", first_files=True)
    with monkeypatch.context() as m:
        m.setattr(es.os, "rmdir", full)
        with pytest.raises(RuntimeError, match="could not be emptied"):
            es.tidy_in_door(path2)

    def denied(p, *a, **kw):
        raise OSError(errno.EPERM, "Operation not permitted")

    path3, _ = _left(top, "Third", first_files=True)
    with monkeypatch.context() as m:
        m.setattr(es.os, "unlink", denied)
        with pytest.raises(RuntimeError, match="first files"):
            es.tidy_in_door(path3)


def test_the_door_takes_exactly_a_path_and_logs_it(top):
    path, place = _left(top)
    reply = host_door.handle({"op": "crypt.tidy", "args": {"path": path}}, 0)
    assert reply == {"ok": True, "result": True} and not place.exists()
    for bad in ({"path": path, "name": "Broken"}, {"name": "Broken"}, {"path": 1}, {"path": "x" * 4097}):
        assert host_door.handle({"op": "crypt.tidy", "args": bad}, 0)["ok"] is False
    refused = host_door.handle({"op": "crypt.tidy", "args": {"path": "/etc/passwd"}}, 0)
    assert refused["ok"] is False and refused["kind"] == "value"
    lines = [json.loads(x) for x in Path(host_door.AUDIT).read_text().splitlines()]
    assert [x["op"] for x in lines] == ["crypt.tidy"] * 6
    assert [x["outcome"] for x in lines] == ["done"] + ["refused"] * 4 + ["failed"]  # its own refusal


def test_a_failed_making_asks_the_door_right_after_it_is_taken_off(top, monkeypatch, caplog):
    path, place = _left(top, first_files=True)
    es.prepare("Broken", path, None)
    asked = []

    def call(op, **kw):
        asked.append((op, kw))
        return es.tidy_in_door(**kw)  # the record is gone by now, or the door would refuse

    monkeypatch.setattr(es, "_through_door", lambda: True)
    monkeypatch.setattr(door, "call", call)
    with caplog.at_level(logging.INFO, logger="Kiboto"):
        es.abandon("Broken")
    assert asked == [("crypt.tidy", {"path": path})] and not place.exists()
    assert "Broken" not in st.record() and "a failed making of Broken left was removed" in caplog.text
    es.abandon("Broken")  # nothing left: the door is not asked again
    assert len(asked) == 1


def test_a_refusal_or_an_absent_door_is_logged_and_the_folder_stays(top, monkeypatch, caplog):
    path, place = _left(top)
    monkeypatch.setattr(es, "_through_door", lambda: True)

    def refuse(op, **kw):
        raise door.DoorError("no such operation: crypt.tidy")

    monkeypatch.setattr(door, "call", refuse)
    with caplog.at_level(logging.WARNING, logger="Kiboto"):
        assert es.tidy_place(path) is False
    assert "left stays: no such operation" in caplog.text and place.is_dir()
    monkeypatch.setattr(door, "call", lambda op, **kw: False)
    assert es.tidy_place(path) is False
    monkeypatch.setattr(es, "_through_door", lambda: False)  # root without a door: _tidy_failed did it
    assert es.tidy_place(path) is False and place.is_dir()
