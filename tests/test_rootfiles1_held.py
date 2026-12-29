"""What root reads and writes in Kiboto's data folder, which belongs to the web process: never through a link
put there before, nor through one put there in the middle of it."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from backend import config, door, fsutil, held_files
from backend.hardware.pal import pool_registry
from backend.services import native_update, nfs_engine, self_updater, shared_keys, web_user

WEB = (4321, 4322)  # made-up numbers: no real user is looked up
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def data(tmp_path, monkeypatch):
    """The web user's data folder and, beside it, a folder of root's; this process stands for root."""
    data, other = tmp_path / "data", tmp_path / "other"
    data.mkdir()
    other.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(pool_registry, "_file", lambda: str(data / "storage" / "pools.json"))
    monkeypatch.setattr(fsutil, "others_folder", lambda folder: WEB if folder == str(data) else None)
    monkeypatch.setattr(web_user, "_web_uid", lambda: WEB[0])
    monkeypatch.setattr(web_user, "_web_gid", lambda: WEB[1])
    return data


@pytest.fixture
def given(monkeypatch):
    """What was handed over, by its inode: by an open file only."""
    seen = []

    def by_name(path, *_a, **_k):
        raise AssertionError(f"{path} was handed over by its name")

    monkeypatch.setattr(os, "chown", by_name)
    monkeypatch.setattr(os, "lchown", by_name)
    monkeypatch.setattr(os, "fchown", lambda fd, *who: seen.append((os.fstat(fd).st_ino, *who)))
    return seen


def door_writes(path):
    fsutil.atomic_write_json(str(path), {"a": 1})


WRITERS = {
    "the pool list": lambda data: pool_registry.record("tank", "zfs", "mirror", "1", ["/dev/vdb"], "/mnt/storage/tank"),
    "the note about keys": lambda data: shared_keys.note_refused(str(data), {"tank": "x"}, 1.0),
    "a settings file": lambda data: door_writes(data / "storage" / "x.json"),
    "a text file": lambda data: fsutil.atomic_write_text(str(data / "storage" / "x.conf"), "x", mode=0o644),
    "a folder": lambda data: fsutil.make_dirs(str(data / "storage" / "sub")),
}


@pytest.fixture(params=list(WRITERS))
def writer(request, monkeypatch, data):
    monkeypatch.setattr(fsutil, "NEW_FILE_OWNER", web_user.data_file_owner)
    return lambda: WRITERS[request.param](data)


def test_a_folder_that_is_a_link_is_never_written_through(data, given, writer):
    other = data.parent / "other"
    (data / "storage").symlink_to(other)
    with pytest.raises(OSError):
        writer()
    assert list(other.iterdir()) == [] and given == []


def test_a_folder_swapped_in_the_middle_is_the_one_opened_or_none(data, given, writer, monkeypatch):
    """The web user puts a link in the folder's place right after it was opened to be written in."""
    other, aside = data.parent / "other", data.parent / "aside"
    (data / "storage").mkdir()
    real, swapped = held_files.open_folder, []

    def then_swapped(*a, **k):
        fd = real(*a, **k)
        if len(a) > 2 and not swapped:
            swapped.append(1)
            (data / "storage").rename(aside)
            (data / "storage").symlink_to(other)
        return fd

    monkeypatch.setattr(held_files, "open_folder", then_swapped)
    writer()
    assert swapped and list(other.iterdir()) == []
    assert len(list(aside.iterdir())) == 1
    assert other.stat().st_ino not in [g[0] for g in given]


def test_a_link_in_the_files_place_is_replaced_and_its_target_left_alone(data, given, monkeypatch):
    monkeypatch.setattr(fsutil, "NEW_FILE_OWNER", web_user.data_file_owner)
    target = data.parent / "other" / "shadow"
    target.write_text("root's")
    (data / "x.json").symlink_to(target)
    (data / self_updater.RESULT_FILE).symlink_to(target)
    door_writes(data / "x.json")
    native_update._record(str(data), "updated")
    assert target.read_text() == "root's" and target.stat().st_ino not in [g[0] for g in given]
    for name in ("x.json", self_updater.RESULT_FILE):
        made = data / name
        assert not made.is_symlink() and (made.stat().st_ino, *WEB) in given
        assert made.stat().st_mode & 0o777 == 0o600


def test_what_root_makes_on_the_way_is_handed_over_and_samba_s_private_folder_is_not(data, given, monkeypatch):
    monkeypatch.setattr(fsutil, "NEW_FILE_OWNER", web_user.data_file_owner)
    door_writes(data / "samba" / "private" / "x.json")
    assert given == [((data / "samba").stat().st_ino, *WEB)]
    assert json.loads((data / "samba" / "private" / "x.json").read_text()) == {"a": 1}
    assert fsutil.read_json_cached(str(data / "samba" / "private" / "x.json")) == {"a": 1}
    assert [p.name for p in (data / "samba" / "private").iterdir()] == ["x.json"]  # no half file left


def test_a_write_that_fails_leaves_nothing_behind(data, given, monkeypatch):
    monkeypatch.setattr(fsutil, "NEW_FILE_OWNER", web_user.data_file_owner)

    def refuse(*_a, **_k):
        raise OSError("full")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(OSError):
        door_writes(data / "x.json")
    assert list(data.iterdir()) == []


def test_no_way_up_and_no_other_folder(data):
    with pytest.raises(PermissionError):
        held_files.open_folder(str(data), "../other")
    assert held_files.rest_of(str(data / "a" / ".." / ".." / "other"), str(data)) is None
    assert held_files.rest_of(str(data), str(data)) is None
    link = data.parent / "link"
    link.symlink_to(data)  # the data folder itself may be reached through a link: root set it up
    assert held_files.rest_of(str(data.resolve() / "a.json"), str(link)) == "a.json"


# --- reading ---------------------------------------------------------------------------------------
ROW = [{"name": "tank", "fs_type": "zfs"}]


def test_root_reads_the_pool_list_through_no_link(data):
    other = data.parent / "other"
    (other / "pools.json").write_text(json.dumps(ROW))
    (data / "storage").symlink_to(other)
    assert pool_registry.load() == []
    with pytest.raises(OSError):
        pool_registry.load(strict=True)
    (data / "storage").unlink()
    (data / "storage").mkdir()
    (data / "storage" / "pools.json").symlink_to(other / "pools.json")
    assert pool_registry.load() == []
    (data / "storage" / "pools.json").unlink()
    (data / "storage" / "pools.json").write_text(json.dumps(ROW))
    assert pool_registry.load() == ROW


@pytest.mark.parametrize("as_root", [True, False])
def test_a_pipe_or_a_huge_file_in_its_place_holds_nobody_up(data, monkeypatch, as_root):
    if not as_root:
        monkeypatch.setattr(fsutil, "others_folder", lambda folder: None)
    path = data / "storage" / "pools.json"
    path.parent.mkdir()
    os.mkfifo(path)
    assert pool_registry.load() == []
    with pytest.raises(ValueError):
        pool_registry.load(strict=True)
    path.unlink()
    monkeypatch.setattr(pool_registry, "_LARGEST", 10)
    path.write_text(json.dumps(ROW))
    assert pool_registry.load() == []


def test_the_root_service_makes_no_folder_for_nfs_and_reads_through_no_link(data, monkeypatch):
    other = data.parent / "other"
    monkeypatch.setattr(nfs_engine, "NFS_DIR", str(data / "nfs"))
    monkeypatch.setattr(nfs_engine, "NFS_EXPORTS_FILE", str(data / "nfs" / "exports.json"))
    monkeypatch.setenv(door.IN_DOOR, "1")
    assert nfs_engine.NfsEngine().list_exports() == [] and not (data / "nfs").exists()
    rule = {"name": "docs", "path": "/mnt/storage/docs", "clients": "192.0.2.0/24"}
    (other / "exports.json").write_text(json.dumps([rule]))
    (data / "nfs").symlink_to(other)
    assert nfs_engine.NfsEngine().list_exports() == []
    (data / "nfs").unlink()
    other.rename(data / "nfs")
    assert [r.name for r in nfs_engine.NfsEngine().list_exports()] == ["docs"]


def test_only_root_in_another_owners_folder_hands_over(tmp_path, monkeypatch):
    st = tmp_path.stat()
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    assert fsutil.others_folder(str(tmp_path)) is None
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    assert fsutil.others_folder(str(tmp_path)) == (None if st.st_uid == 0 else (st.st_uid, st.st_gid))
    assert fsutil.others_folder(str(tmp_path / "missing")) is None


# --- install.sh --from <folder> ----------------------------------------------------------------------
STUBS = {
    # what only GNU's cp has is taken off, so this runs on a Mac too; the calls are looked at
    "cp": 'echo "$*" >> "$CALLS"\n[ "$2" = --no-preserve=ownership ] && { f=$1; shift 2; set -- "$f" "$@"; }\nexec /bin/cp "$@"',
    "python3": 'if [ "$1" = -m ]; then mkdir -p "$3/lib/python3.13/site-packages"; else echo 3.13; fi',
    "sha256sum": "echo 0123456789abcdef0123",
}


def test_the_code_from_a_folder_is_roots_and_nobody_else_writes_in_it(tmp_path):
    src, bin_, prefix, calls = (tmp_path / n for n in ("src", "bin", "opt", "calls"))
    for folder in ("backend", "static", "packaging", "site-packages/fastapi"):
        (src / folder).mkdir(parents=True)
    for name in (
        "backend/__init__.py",
        "static/index.html",
        "app.py",
        "requirements.lock",
        "site-packages/fastapi/a.py",
    ):
        (src / name).write_text('__version__ = "9.9.9"\n')
        (src / name).chmod(0o666)
    (src / "backend").chmod(0o777)
    bin_.mkdir()
    for name, body in STUBS.items():
        (bin_ / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_ / name).chmod(0o755)
    text = (ROOT / "packaging" / "install.sh").read_text(encoding="utf-8")
    parts = [
        text[text.index(f"{fn}() {{") : text.index("\n}\n", text.index(f"{fn}() {{")) + 3]
        for fn in ("copy_as_roots", "code")
    ]
    script = (
        f"set -eu; umask 022; PREFIX={prefix}; CODE_FROM=image; say() {{ :; }}; die() {{ exit 9; }}\n"
        + "".join(parts)
        + f"code {src}\n"
    )
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "CALLS": str(calls)}
    done = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    copied = calls.read_text().splitlines()
    assert len(copied) == 6 and all(c.startswith("-a --no-preserve=ownership ") for c in copied)
    made = [p for p in prefix.rglob("*") if not p.is_symlink()]
    assert (prefix / "current" / "backend" / "__init__.py").is_file()
    assert (prefix / "venvs" / "0123456789abcdef" / "lib/python3.13/site-packages/fastapi/a.py").is_file()
    assert [p for p in made if p.stat().st_mode & 0o022] == []


def test_a_new_pool_never_replaces_a_list_that_could_not_be_read(data):
    old = data.parent / "other" / "pools.json"
    old.write_text(json.dumps(ROW))
    folder = data / "storage"
    folder.mkdir()
    path = folder / "pools.json"
    path.symlink_to(old)
    with pytest.raises(OSError):
        pool_registry.record("new", "zfs", "", "42", [], "/mnt/storage/new")
    assert path.is_symlink() and json.loads(old.read_text()) == ROW
    path.unlink()
    path.write_text("not a list")
    with pytest.raises(ValueError):
        pool_registry.record("new", "zfs", "", "42", [], "/mnt/storage/new")
    assert path.read_text() == "not a list"


@pytest.mark.parametrize("problem", ["link", "damaged", "wrong_kind"])
def test_unreadable_rules_never_replace_saved_or_active_exports(data, monkeypatch, problem):
    folder = data / "nfs"
    folder.mkdir()
    saved = folder / "exports.json"
    active = data / "active"
    active.write_text("working rules")
    monkeypatch.setattr(nfs_engine, "NFS_DIR", str(folder))
    monkeypatch.setattr(nfs_engine, "NFS_EXPORTS_FILE", str(saved))
    if problem == "link":
        saved.symlink_to(active)
    else:
        saved.write_text("{" if problem == "damaged" else "{}")
    before = saved.read_bytes()
    engine = nfs_engine.NfsEngine(exports_d_path=str(active))
    assert not engine.apply_exports()
    with pytest.raises(RuntimeError, match="left unchanged"):
        engine._save_exports()
    assert active.read_text() == "working rules"
    assert saved.read_bytes() == before and saved.is_symlink() == (problem == "link")
