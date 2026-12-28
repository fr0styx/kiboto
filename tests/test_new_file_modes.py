"""A new file or folder is asked for with the mode it ends up with. ZFS notes the mode that was
asked for and makes the file again with it after a power cut, without the umask or the folder's
access list, so what was asked for wide came back open to everyone (OpenZFS issue 19958).

`unmasked`: this process has no umask, as at such a replay, while the helper reads the usual 022.
What is asked for too wide then stays too wide, on any file system."""

import asyncio
import os
import stat
import struct
import sys
import types

import pytest

from backend import fsutil, owned


@pytest.fixture
def unmasked(monkeypatch):
    monkeypatch.setattr(fsutil, "_umask", lambda: 0o022, raising=False)
    monkeypatch.setattr(owned, "like_folder", lambda path: False)  # it only ever adds rights
    before = os.umask(0)
    yield
    os.umask(before)


def _mode(path):
    return oct(stat.S_IMODE(os.stat(path).st_mode))


def _acl(owner=7, group=5, other=0, mask=None, user=None):
    rows = [(1, owner, 0xFFFFFFFF), (4, group, 0xFFFFFFFF), (0x20, other, 0xFFFFFFFF)]
    if user is not None:
        rows.insert(1, (2, user, 999))
    if mask is not None:
        rows.insert(-1, (0x10, mask, 0xFFFFFFFF))
    return struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *r) for r in rows)


def test_folders_kiboto_makes(unmasked, tmp_path):
    fsutil.make_dirs(str(tmp_path / "a" / "b"))
    owned.make_dirs(str(tmp_path / "c" / "d"))
    assert [_mode(tmp_path / n) for n in ("a", "a/b", "c", "c/d")] == ["0o755"] * 4
    fsutil.make_dirs(str(tmp_path / "e" / "f"), 0o700)
    assert (_mode(tmp_path / "e"), _mode(tmp_path / "e" / "f")) == ("0o755", "0o700")


def test_files_people_put_on_the_nas(unmasked, tmp_path, monkeypatch):
    from backend.api.files import uploads
    from backend.services import disc_image, opensubtitles, photo_import, vm_copy_out

    class Entry:
        def open(self):
            return open(__file__, "rb")

    part, _, _ = photo_import._copy_in(Entry(), str(tmp_path / "photos"))

    piece = tmp_path / "piece"
    piece.write_bytes(b"x")
    uploads._assemble([str(piece)], str(tmp_path / "whole"))

    async def stream():
        yield b"x"

    request = types.SimpleNamespace(stream=stream, headers={})
    asyncio.run(uploads._receive_piece(request, str(tmp_path / "0"), 10))
    monkeypatch.setattr(disc_image, "read_span", lambda *a: [b"x"])
    progress = types.SimpleNamespace(checkpoint=lambda: None, add_bytes=lambda n: None)
    disc_image._copy_one("disc", {"extents": [], "size": 1}, str(tmp_path / "from-disc"), progress)
    name = opensubtitles._keep(str(tmp_path / "subs"), "film.mkv", b"x", "en")
    monkeypatch.setattr(vm_copy_out, "_open", lambda *a: 1)
    monkeypatch.setattr(vm_copy_out, "_call", lambda *a: {})
    monkeypatch.setattr(vm_copy_out, "_decoded", lambda *a: (b"x", True))
    entry = types.SimpleNamespace(guest="/x", size=1)
    budget = types.SimpleNamespace(spend=lambda n: None)
    vm_copy_out.copy_file("vm", entry, str(tmp_path / "from-vm"), budget, lambda n: None, lambda: False)

    pieces = [n for n in os.listdir(tmp_path) if n == "0" or n.startswith("0.")]
    made = [part, "whole", "from-disc", "from-vm", f"subs/{name}", *pieces]
    assert pieces and {n: _mode(tmp_path / n) for n in made} == dict.fromkeys(made, "0o644")
    assert _mode(tmp_path / "photos") == _mode(tmp_path / "subs") == "0o755"


def test_an_apps_folder_and_starter_files(unmasked, tmp_path, monkeypatch):
    from backend.services import app_catalog

    monkeypatch.setattr(app_catalog, "hw_transcoding_seed", lambda app: {})
    monkeypatch.setattr(app_catalog, "media_library_bind", lambda app: "")
    app = {"volumes": {"config": "/config"}, "seed_files": {"config": {"sub/Caddyfile": "x"}}}
    app_catalog.app_binds(app, str(tmp_path / "app"), {})
    app_catalog._write_seed_files(app, str(tmp_path / "app"))
    assert [_mode(tmp_path / "app" / n) for n in ("", "config", "config/sub")] == ["0o755"] * 3
    assert _mode(tmp_path / "app/config/sub/Caddyfile") == "0o644"


def test_the_folders_access_list_decides_instead_of_the_umask(monkeypatch):
    monkeypatch.setattr(fsutil, "_umask", lambda: 0o022)
    given = {"raw": _acl(group=5, other=0)}
    monkeypatch.setattr(fsutil, "_default_acl", lambda folder: given["raw"])
    assert oct(fsutil.settled_mode("/x", 0o666)) == "0o640" and oct(fsutil.settled_mode("/x", 0o777)) == "0o750"
    # with a mask it is the mask that shows as the group's rights: a group that may write keeps it
    given["raw"] = _acl(group=0, other=0, mask=7, user=7)
    assert oct(fsutil.settled_mode("/x", 0o666)) == "0o660" and oct(fsutil.settled_mode("/x", 0o2777)) == "0o2770"
    assert oct(fsutil.settled_mode("/x", 0o600)) == "0o600"  # never more than was asked for
    for unknown in (None, b"\x02\0\0\0", b"\x02"):  # what can't be read is the kernel's to decide, as before
        given["raw"] = unknown
        assert oct(fsutil.settled_mode("/x", 0o666)) == "0o666"
    given["raw"] = b""
    assert oct(fsutil.settled_mode("/x", 0o666)) == "0o644"


def test_new_folders_is_makedirs(tmp_path):
    fsutil.new_folders(str(tmp_path / "a" / "b") + "/")
    fsutil.new_folders(str(tmp_path / "a" / "b"))  # there already
    assert (tmp_path / "a" / "b").is_dir()
    (tmp_path / "file").write_text("x")
    for wrong in ("file", "file/x"):
        with pytest.raises(OSError):
            fsutil.new_folders(str(tmp_path / wrong))
    os.symlink(tmp_path / "nowhere", tmp_path / "link")
    with pytest.raises(FileExistsError):
        fsutil.new_folders(str(tmp_path / "link"))
    assert not (tmp_path / "nowhere").exists()


def test_a_file_that_is_there_keeps_its_mode(tmp_path):
    path = tmp_path / "f"
    path.write_text("old")
    path.chmod(0o600)
    with open(path, "w", encoding="utf-8", opener=fsutil.new_file) as f:
        f.write("new")
    assert path.read_text() == "new" and _mode(path) == "0o600"


@pytest.mark.skipif(sys.platform != "linux", reason="Linux says a process its umask")
def test_the_umask_is_read_without_changing_it():
    before = os.umask(0o027)
    try:
        assert fsutil._umask() == 0o027 and os.umask(0o027) == 0o027
    finally:
        os.umask(before)
