"""ADR 0022: a disc image opens as a read-only folder with no mount and no root. The directory
is read by pycdlib in a child process with limits; a file inside is served as byte ranges of the
image; copying out is a transfer task; access is the image file's own."""

import calendar
import errno
import io
import json
import os
import secrets
import shutil
import subprocess
import time
from types import SimpleNamespace as NS

import pytest

from backend.services import disc_image
from backend.services import disc_image_reader as reader


@pytest.fixture(autouse=True)
def limits_recorded_not_set(monkeypatch):
    """reader.main() limits its own process; in a test that is the pytest worker, which a CPU limit
    would kill minutes later (xdist workers have used far more than CPU_SECONDS). Record instead."""
    resource = pytest.importorskip("resource")
    seen = []
    monkeypatch.setattr(resource, "setrlimit", lambda which, pair: seen.append((which, pair)))
    return seen


# ---------------------------------------------------------------- a stand-in for pycdlib's objects


class Rec:
    """An ISO 9660 / Joliet directory record as pycdlib gives it."""

    def __init__(self, ident, is_dir=False, size=0, extent=0, kids=None, rr=None, flags=0, date=None, dot=None):
        self._ident, self._dir, self._size, self._extent = ident, is_dir, size, extent
        self.children = kids
        self.rock_ridge = NS(name=lambda: rr) if rr else None
        self.file_flags = flags
        self.data_continuation = None
        self.date = date or NS(years_since_1900=124, month=5, day_of_month=6, hour=7, minute=8, second=9, gmtoffset=4)
        self._dot = dot

    def file_identifier(self):
        return self._ident

    def is_dir(self):
        return self._dir

    def is_dot(self):
        return self._dot == "."

    def is_dotdot(self):
        return self._dot == ".."

    def get_data_length(self):
        return self._size

    def extent_location(self):
        return self._extent


class UdfEntry:
    def __init__(self, name, is_dir=False, size=0, start=None, ads=(), kids=(), encoding="latin-1"):
        self._name, self._dir, self._size = name, is_dir, size
        self.inode = NS(extent_location=lambda: start) if start is not None else None
        self.alloc_descs = list(ads)
        self.file_ident = NS(encoding=encoding)
        self.fi_descs = {b"..": NS(is_parent=lambda: True, file_entry=None)}
        self.fi_descs.update({i: NS(is_parent=lambda: False, file_entry=k) for i, k in enumerate(kids)})
        self.mod_time = NS(year=2023, month=1, day=2, hour=3, minute=4, second=5)

    def file_identifier(self):
        return self._name

    def is_dir(self):
        return self._dir

    def get_data_length(self):
        return self._size


def _fake_lib(root, ns="rr", label=b"MYDISC   ", open_error=None):
    class Iso:
        logical_block_size = 2048
        pvd = NS(volume_identifier=label)

        def open(self, path):
            if open_error:
                raise open_error

        def close(self):
            pass

        def has_udf(self):
            return ns == "udf"

        def has_rock_ridge(self):
            return ns == "rr"

        def has_joliet(self):
            return ns == "joliet"

        def get_record(self, **kw):
            return root

        def list_children(self, **kw):
            (path,) = kw.values()
            here = root
            for part in [p for p in path.split("/") if p]:
                here = next(k for k in here.children if reader.entry_name(k, ns) == part)
            return list(here.children)

    return NS(PyCdlib=Iso)


def _bytes(path):
    with open(path, "rb") as f:
        return f.read()


@pytest.fixture
def image(tmp_path):
    p = tmp_path / "disc.iso"
    p.write_bytes(bytes(range(256)) * 64)  # 16 KiB
    return str(p)


def test_rock_ridge_names_folders_and_extents(image):
    sub = Rec(
        b"SUB",
        is_dir=True,
        kids=[Rec(b"\x00", dot="."), Rec(b"\x01", dot=".."), Rec(b"B.TXT;1", size=10, extent=3, rr=b"b.txt")],
    )
    root = Rec(
        b"\x00", is_dir=True, kids=[Rec(b"\x00", dot="."), Rec(b"A.TXT;1", size=5, extent=2, rr="Readme.txt"), sub]
    )
    out = reader.read_image(image, _fake_lib(root))
    assert out["format"] == "iso9660" and out["names"] == "rr" and out["label"] == "MYDISC" and out["hybrid"] is False
    names = {r["name"]: r for r in out["dirs"]["/"]}
    assert names["Readme.txt"]["extents"] == [[4096, 5]] and names["SUB"]["is_dir"]
    assert out["dirs"]["/SUB"][0]["name"] == "b.txt" and out["dirs"]["/SUB"][0]["extents"] == [[6144, 10]]
    assert names["Readme.txt"]["mtime"] == calendar.timegm((2024, 5, 6, 7, 8, 9, 0, 0, 0)) - 4 * 15 * 60


def test_plain_names_lose_their_version(image):
    root = Rec(b"\x00", is_dir=True, kids=[Rec(b"SETUP.EXE;1", size=1, extent=1), Rec(b"NOEXT.;1", size=1, extent=1)])
    out = reader.read_image(image, _fake_lib(root, ns="iso9660"))
    assert [r["name"] for r in out["dirs"]["/"]] == ["SETUP.EXE", "NOEXT"]


def test_joliet_names_are_utf16(image):
    root = Rec(b"\x00", is_dir=True, kids=[Rec("Fotos é.jpg".encode("utf-16-be"), size=1, extent=1)])
    out = reader.read_image(image, _fake_lib(root, ns="joliet"))
    assert out["dirs"]["/"][0]["name"] == "Fotos é.jpg"


def test_udf_files_in_pieces_and_files_that_cant_be_read(image):
    ads = [NS(log_block_num=10, extent_length=3000), NS(log_block_num=13, extent_length=1000 | (1 << 30))]
    big = UdfEntry(b"install.wim", size=4000, start=2, ads=ads)  # the inode says block 2: the partition starts at -8
    lost = UdfEntry("nowhere.bin", size=5, start=None)
    inline = UdfEntry(
        b"tiny.inf", size=5, start=3, ads=[type("UDFInlineAD", (), {"log_block_num": 0, "extent_length": 5})()]
    )
    chinese = UdfEntry(
        "照片.jpg".encode("utf-16-be"),
        size=5,
        start=3,
        ads=[NS(log_block_num=0, extent_length=5)],
        encoding="utf-16_be",
    )
    outside = UdfEntry(b"far.bin", size=5, start=10_000)
    folder = UdfEntry(b"sources", is_dir=True, kids=[big, lost, outside, inline, chinese])
    root = UdfEntry(b"/", is_dir=True, kids=[folder])
    out = reader.read_image(image, _fake_lib(root, ns="udf"))
    assert out["format"] == "udf"
    rows = {r["name"]: r for r in out["dirs"]["/sources"]}
    assert rows["install.wim"]["extents"] == [[2 * 2048, 3000], [5 * 2048, 1000]]
    assert rows["nowhere.bin"]["extents"] is None and rows["far.bin"]["extents"] is None
    assert rows["tiny.inf"]["extents"] is None and rows["照片.jpg"]["extents"] == [[3 * 2048, 5]]
    assert rows["install.wim"]["mtime"] == calendar.timegm((2023, 1, 2, 3, 4, 5, 0, 0, 0))


def test_a_file_over_4_gb_is_one_entry(image):
    a = Rec("big.mkv".encode("utf-16-be"), size=100, extent=1, flags=0x80)
    b = Rec("big.mkv".encode("utf-16-be"), size=50, extent=3)
    a.data_continuation = b
    root = Rec(b"\x00", is_dir=True, kids=[a, b])
    out = reader.read_image(image, _fake_lib(root, ns="joliet"))
    assert out["dirs"]["/"] == [
        {
            "name": "big.mkv",
            "is_dir": False,
            "size": 150,
            "mtime": out["dirs"]["/"][0]["mtime"],
            "extents": [[2048, 100], [6144, 50]],
        }
    ]


def test_loops_and_huge_images_are_refused(image, monkeypatch):
    loop = Rec(b"LOOP", is_dir=True)
    loop.children = [loop]
    with pytest.raises(reader.TooComplex):
        reader.read_image(image, _fake_lib(Rec(b"\x00", is_dir=True, kids=[loop]), ns="iso9660"))
    monkeypatch.setattr(reader, "MAX_ENTRIES", 2)
    many = Rec(b"\x00", is_dir=True, kids=[Rec(f"F{i};1".encode(), size=1, extent=1) for i in range(3)])
    with pytest.raises(reader.TooComplex):
        reader.read_image(image, _fake_lib(many, ns="iso9660"))


def test_what_isnt_an_image_says_so(image, capsys, monkeypatch):
    class Broken(Exception):
        pass

    lib = _fake_lib(None, open_error=OSError("not iso"))
    with pytest.raises(reader.NotAnImage):
        reader.read_image(image, lib)
    monkeypatch.setattr(reader, "read_image", lambda p: (_ for _ in ()).throw(reader.NotAnImage("bad")))
    assert reader.main(["x", image]) == 4 and json.loads(capsys.readouterr().out)["error"] == "not_an_image"
    monkeypatch.setattr(reader, "read_image", lambda p: (_ for _ in ()).throw(reader.TooComplex("deep")))
    assert reader.main(["x", image]) == 3 and json.loads(capsys.readouterr().out)["error"] == "too_complex"
    monkeypatch.setattr(reader, "read_image", lambda p: (_ for _ in ()).throw(ImportError("pycdlib")))
    assert reader.main(["x", image]) == 5 and json.loads(capsys.readouterr().out)["error"] == "no_reader"
    monkeypatch.setattr(reader, "read_image", lambda p: (_ for _ in ()).throw(MemoryError()))
    assert reader.main(["x", image]) == 3 and json.loads(capsys.readouterr().out)["error"] == "too_complex"
    monkeypatch.setattr(reader, "read_image", lambda p: {"dirs": {"/": []}})
    assert reader.main(["x", image]) == 0 and json.loads(capsys.readouterr().out) == {"dirs": {"/": []}}
    own = NS(pycdlibexception=NS(PyCdlibException=Broken))
    assert Broken in reader.lib_errors(own) and OSError in reader.lib_errors(NS())


def test_a_hybrid_image_is_noticed(tmp_path):
    p = tmp_path / "live.iso"
    head = bytearray(2048)
    head[446] = 0x80
    head[510:512] = b"\x55\xaa"
    p.write_bytes(bytes(head))
    assert reader.has_partition_table(str(p))
    gpt = bytearray(2048)
    gpt[512:520] = b"EFI PART"
    p.write_bytes(bytes(gpt))
    assert reader.has_partition_table(str(p))
    p.write_bytes(bytes(2048))
    assert not reader.has_partition_table(str(p))


def test_the_root_is_asked_for_by_path_when_its_record_is_missing(image):
    class Iso:
        def get_record(self, **kw):
            raise ValueError("no record")

        def list_children(self, **kw):
            assert kw == {"iso_path": "/"}
            return [None, Rec(b"A;1", size=1, extent=1)]

    assert reader._root(Iso(), "iso9660", (ValueError,)) is None
    assert [r.file_identifier() for r in reader.children(Iso(), "iso9660", None, "/")] == [b"A;1"]
    assert reader.entry_time(NS(date=None), "iso9660") is None and reader.entry_time(NS(), "udf") is None


# ---------------------------------------------------------------- the service: cache, ranges, copying out


def _directory(image_path):
    return {
        "format": "iso9660",
        "label": "DISC",
        "hybrid": False,
        "dirs": {
            "/": [
                {"name": "docs", "is_dir": True, "size": 0, "mtime": 1.0},
                {"name": "a.txt", "is_dir": False, "size": 4, "mtime": 2.0, "extents": [[10, 4]]},
                {"name": "film.mkv", "is_dir": False, "size": 6, "mtime": 3.0, "extents": [[100, 2], [200, 4]]},
                {"name": "lost.bin", "is_dir": False, "size": 3, "mtime": 3.0, "extents": None},
            ],
            "/docs": [{"name": "b.txt", "is_dir": False, "size": 3, "mtime": 4.0, "extents": [[20, 3]]}],
        },
    }


@pytest.fixture
def known(image, monkeypatch):
    calls = []
    disc_image.forget_all()
    monkeypatch.setattr(disc_image, "_run_reader", lambda p: calls.append(p) or _directory(p))
    yield calls
    disc_image.forget_all()


def test_browse_pages_and_the_cache(image, known):
    out = disc_image.browse(image, "/", 0, 2)
    assert [e["name"] for e in out["entries"]] == ["docs", "a.txt"] and out["total"] == 4
    assert out["label"] == "DISC" and out["files_bytes"] == 16
    assert disc_image.browse(image, "docs/../docs")["entries"][0]["inner"] == "/docs/b.txt"
    lost = [e for e in disc_image.browse(image, "/")["entries"] if e["name"] == "lost.bin"][0]
    assert lost["readable"] is False
    assert known == [image]  # read once
    assert disc_image.is_cached(image) and not disc_image.is_cached(image, now=time.time() + 601)
    with pytest.raises(disc_image.ImageError) as e:
        disc_image.browse(image, "/nope")
    assert e.value.status == 404
    assert disc_image.inner_path("../../etc") == "/etc"
    with pytest.raises(disc_image.ImageError):
        disc_image.inner_path("a\x00b")


def test_the_cache_keeps_sixteen_images(tmp_path, known, monkeypatch):
    monkeypatch.setattr(disc_image, "CACHE_MAX", 2)
    paths = []
    for i in range(3):
        p = tmp_path / f"{i}.iso"
        p.write_bytes(b"x")
        paths.append(str(p))
        disc_image.directory(str(p))
    assert not disc_image.is_cached(paths[0]) and disc_image.is_cached(paths[2])
    assert not disc_image.is_cached(str(tmp_path / "missing.iso"))


def test_a_file_is_read_as_ranges_of_the_image(image, known):
    data = _bytes(image)
    row, extents = disc_image.readable_file(image, "/film.mkv")
    whole = b"".join(disc_image.read_span(image, extents, 0, 6))
    assert whole == data[100:102] + data[200:204]
    assert b"".join(disc_image.read_span(image, extents, 1, 3)) == data[101:102] + data[200:202]
    assert b"".join(disc_image.read_span(image, extents, 3, 10)) == data[201:204]
    for inner, status in (("/docs", 400), ("/lost.bin", 422), ("/none", 404)):
        with pytest.raises(disc_image.ImageError) as e:
            disc_image.readable_file(image, inner)
        assert e.value.status == status
    assert disc_image.lookup(image, "/")["is_dir"]


class Progress:
    def __init__(self):
        self.bytes = 0
        self.files = 0

    def checkpoint(self):
        pass

    def current(self, path):
        self.where = path

    def add_bytes(self, n):
        self.bytes += n

    def file_done(self):
        self.files += 1


def test_copying_out_keeps_both_or_skips(image, known, tmp_path):
    data = _bytes(image)
    dest = tmp_path / "out"
    dest.mkdir()
    plan = disc_image.plan_extract(image, ["/docs", "/a.txt", "/lost.bin"])
    prog = Progress()
    done = disc_image.copy_out(image, plan, str(dest), "keep_both", prog)
    assert done == {"files": 2, "skipped": 1} and prog.bytes == 7
    assert (dest / "docs" / "b.txt").read_bytes() == data[20:23] and (dest / "a.txt").read_bytes() == data[10:14]
    again = disc_image.copy_out(
        image, disc_image.plan_extract(image, ["/docs", "/a.txt"]), str(dest), "keep_both", prog
    )
    assert again["files"] == 2 and (dest / "docs (2)" / "b.txt").exists() and (dest / "a.txt (2)").exists() is False
    assert (dest / "a (2).txt").read_bytes() == data[10:14]
    skipped = disc_image.copy_out(image, disc_image.plan_extract(image, ["/docs"]), str(dest), "skip", prog)
    assert skipped == {"files": 0, "skipped": 1}
    top = disc_image.plan_extract(image, ["/"])
    assert top[0][0] == "disc" and len(top) == 6


def test_the_reader_runs_as_its_own_process(image, monkeypatch):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["timeout"] = cmd, kw["timeout"]
        return NS(returncode=0, stdout=json.dumps({"dirs": {"/": []}}), stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    assert disc_image._run_reader(image) == {"dirs": {"/": []}}
    assert seen["cmd"][1:] == ["-I", disc_image.READER, image] and seen["timeout"] == disc_image.TIME_LIMIT_S
    for out, code in ((json.dumps({"error": "too_complex"}), "too_complex"), ("garbage", "unsupported")):
        monkeypatch.setattr(subprocess, "run", lambda cmd, out=out, **kw: NS(returncode=3, stdout=out, stderr="x"))
        with pytest.raises(disc_image.ImageError) as e:
            disc_image._run_reader(image)
        assert e.value.code == code

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(disc_image.ImageError) as e:
        disc_image._run_reader(image)
    assert e.value.status == 422
    assert disc_image.is_image_name("WIN11.ISO") and not disc_image.is_image_name("a.img")
    assert isinstance(disc_image.available(), bool)


# ---------------------------------------------------------------- the routes


@pytest.fixture
def share(paths):
    d = os.path.join(paths["pool"], "isos-" + secrets.token_hex(3))
    os.makedirs(d)
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def pool_image(share, monkeypatch):
    p = os.path.join(share, "disc.iso")
    with open(p, "wb") as f:
        f.write(bytes(range(256)) * 64)
    disc_image.forget_all()
    monkeypatch.setattr(disc_image, "_run_reader", _directory)
    monkeypatch.setattr("backend.api.files.browse.folder_asleep", lambda path: False)
    yield p
    disc_image.forget_all()


def test_browse_route(client, auth_headers, pool_image):
    r = client.get("/api/fs/image/browse", params={"image": pool_image, "inner": "/docs"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["can_write"] is False and body["entries"][0]["name"] == "b.txt" and body["image"].endswith("disc.iso")
    folder = os.path.dirname(pool_image)
    assert client.get("/api/fs/image/browse", params={"image": folder}, headers=auth_headers).status_code == 409
    other = os.path.join(folder, "notes.txt")
    open(other, "w").close()
    r = client.get("/api/fs/image/browse", params={"image": other}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "not_an_image"
    r = client.get("/api/fs/image/browse", params={"image": pool_image, "inner": "/x"}, headers=auth_headers)
    assert r.status_code == 404 and r.json()["error"] == "not_found"


def test_an_image_on_a_sleeping_disk_asks_first(client, auth_headers, pool_image, monkeypatch):
    from backend import confirmations

    monkeypatch.setattr("backend.api.files.browse.folder_asleep", lambda path: True)
    asked = []

    def refuse(request, principal, action, target=""):
        asked.append((action, target))
        raise confirmations.ConfirmationRequired(action, target, "missing")

    monkeypatch.setattr(confirmations, "confirm_or_raise", refuse)
    r = client.get("/api/fs/image/browse", params={"image": pool_image}, headers=auth_headers)
    assert r.status_code == 428 and asked == [("folder.wake", os.path.dirname(os.path.realpath(pool_image)))]
    disc_image.directory(os.path.realpath(pool_image))  # once read, the folder is answered from memory
    assert client.get("/api/fs/image/browse", params={"image": pool_image}, headers=auth_headers).status_code == 200


def test_file_route_with_range_and_download(client, auth_headers, pool_image):
    data = _bytes(pool_image)
    q = {"image": pool_image, "inner": "/film.mkv"}
    whole = client.get("/api/fs/image/file", params=q, headers=auth_headers)
    assert whole.status_code == 200 and whole.content == data[100:102] + data[200:204]
    assert whole.headers["accept-ranges"] == "bytes" and whole.headers["content-type"].startswith("video/")
    part = client.get("/api/fs/image/file", params=q, headers={**auth_headers, "Range": "bytes=1-3"})
    assert part.status_code == 206 and part.content == data[101:102] + data[200:202]
    assert part.headers["content-range"] == "bytes 1-3/6"
    dl = client.get("/api/fs/image/file", params={**q, "download": "1"}, headers=auth_headers)
    assert "attachment" in dl.headers["content-disposition"] and "film.mkv" in dl.headers["content-disposition"]
    bad = client.get("/api/fs/image/file", params={**q, "inner": "/lost.bin"}, headers=auth_headers)
    assert bad.status_code == 422 and bad.json()["error"] == "unreadable"


def test_copy_out_route_starts_a_task(client, auth_headers, pool_image, share):
    data = _bytes(pool_image)
    dest = os.path.join(share, "out")
    os.makedirs(dest)
    body = {"image": pool_image, "inner_paths": ["/a.txt", "/docs"], "destination_dir": dest}
    r = client.post("/api/fs/image/extract", json=body, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["task"]["action"] == "archive_extract"
    for _ in range(100):
        if os.path.exists(os.path.join(dest, "docs", "b.txt")) and os.path.exists(os.path.join(dest, "a.txt")):
            break
        time.sleep(0.02)
    with open(os.path.join(dest, "a.txt"), "rb") as f:
        assert f.read() == data[10:14]
    r = client.post("/api/fs/image/extract", json={**body, "destination_dir": pool_image}, headers=auth_headers)
    assert r.status_code == 400
    r = client.post("/api/fs/image/extract", json={**body, "inner_paths": ["/none"]}, headers=auth_headers)
    assert r.status_code == 404


def test_the_task_records_a_failure(tmp_path):
    from backend.services.fs_transfer import TransferTaskStatus, transfer_manager

    def boom(task, progress):
        raise OSError(errno.ENOSPC, "No space left on device", "/mnt/pool/x.iso")

    task = transfer_manager.submit_work("archive_extract", ["/x.iso"], str(tmp_path), "admin", (1, 1), boom)
    for _ in range(1000):
        if task.status == TransferTaskStatus.FAILED:
            break
        time.sleep(0.01)
    # The page shows plain words, never the system's message with its path.
    assert task.status == TransferTaskStatus.FAILED and task.error == "The drive is full"


def test_a_kid_cannot_open_an_image_they_cannot_read(client, pool_image):
    from backend.users_db import create_user

    who = "isokid_" + secrets.token_hex(2)
    create_user(who, who, "GoodPass123!", role_id="kid")
    tok = client.post("/api/auth/login", json={"username": who, "password": "GoodPass123!"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert client.get("/api/fs/image/browse", params={"image": pool_image}, headers=h).status_code == 403
    q = {"image": pool_image, "inner": "/a.txt"}
    assert client.get("/api/fs/image/file", params=q, headers=h).status_code == 403


# ---------------------------------------------------------------- with the real pycdlib (CI has it)


def _make_iso(path, udf=False):
    pycdlib = pytest.importorskip("pycdlib")
    iso = pycdlib.PyCdlib()
    big = os.urandom(70_000)
    if udf:
        iso.new(udf="2.60")
        iso.add_directory(udf_path="/sources")
        iso.add_fp(io.BytesIO(b"hello"), 5, udf_path="/hello.txt")
        iso.add_fp(io.BytesIO(big), len(big), udf_path="/sources/big.bin")
    else:
        iso.new(interchange_level=3, joliet=3, rock_ridge="1.09", vol_ident="TESTDISC")
        iso.add_directory("/SOURCES", rr_name="sources", joliet_path="/sources")
        iso.add_fp(io.BytesIO(b"hello"), 5, "/HELLO.TXT;1", rr_name="Hello.txt", joliet_path="/Hello.txt")
        iso.add_fp(io.BytesIO(big), len(big), "/SOURCES/BIG.BIN;1", rr_name="big.bin", joliet_path="/sources/big.bin")
    iso.write(str(path))
    iso.close()
    return big


@pytest.mark.parametrize("udf", [False, True])
def test_a_real_image(tmp_path, udf):
    path = tmp_path / "real.iso"
    big = _make_iso(path, udf=udf)
    out = reader.read_image(str(path))
    assert out["format"] == ("udf" if udf else "iso9660")
    top = {r["name"]: r for r in out["dirs"]["/"]}
    hello = top["Hello.txt" if not udf else "hello.txt"]
    assert b"".join(disc_image.read_span(str(path), hello["extents"], 0, 5)) == b"hello"
    inner = out["dirs"]["/sources"][0]
    assert inner["name"] == "big.bin" and inner["size"] == len(big)
    assert b"".join(disc_image.read_span(str(path), inner["extents"], 0, len(big))) == big
    if not udf:
        assert out["label"] == "TESTDISC"


def test_the_real_reader_process(tmp_path):
    path = tmp_path / "real.iso"
    _make_iso(path)
    disc_image.forget_all()
    out = disc_image.browse(str(path), "/sources")
    assert out["entries"][0]["name"] == "big.bin"
    disc_image.forget_all()


def test_the_reader_limits_memory_and_time(limits_recorded_not_set, monkeypatch, capsys):
    import resource

    reader.limit_resources()
    assert limits_recorded_not_set == [
        (resource.RLIMIT_AS, (reader.MEMORY_LIMIT, reader.MEMORY_LIMIT)),
        (resource.RLIMIT_CPU, (reader.CPU_SECONDS, reader.CPU_SECONDS)),
    ]

    def refuse(which, pair):
        raise ValueError("not here")

    monkeypatch.setattr(resource, "setrlimit", refuse)
    reader.limit_resources()  # never raises where a limit can't be set
    assert "limits not set" in capsys.readouterr().err
