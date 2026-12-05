"""OS9-FILESMEDIA-3: an imported photo gets its date, and a turned photo its newer time, before the
file is handed to the folder's owner; setting times on a file the web process no longer owns is
refused on Kiboto OS."""

import io
import os

import pytest

from backend import owned
from backend.services import photo_import, photo_rotate
from tests import photo_samples as ps


@pytest.fixture
def given_away(monkeypatch):
    """Files handed to another owner: their times can no longer be set."""
    away: set[str] = set()
    real_utime = os.utime

    def utime(path, *a, **k):
        if os.path.realpath(path) in away:
            raise PermissionError(1, "Operation not permitted", path)
        return real_utime(path, *a, **k)

    def give(path, *_a, **_k):
        away.add(os.path.realpath(path))

    monkeypatch.setattr(os, "utime", utime)
    monkeypatch.setattr(owned, "like_folder", give)
    monkeypatch.setattr(owned, "like_before", give)
    return away


def _entry(name, data, mtime):
    return photo_import.Entry(path=f"Takeout/{name}", size=len(data), mtime=mtime, open=lambda: io.BytesIO(data))


def test_an_import_is_dated_before_it_is_handed_over(tmp_path, given_away):
    when = 1_500_000_000.0  # July 2017
    known: set[str] = set()
    assert photo_import.file_entry(
        _entry("clip.mp4", b"\0\0\0\x18ftypmp42" + b"0" * 64, when), None, str(tmp_path), known
    )
    placed = [os.path.join(d, n) for d, _s, files in os.walk(tmp_path) for n in files if not n.startswith(".")]
    assert len(placed) == 1 and os.path.realpath(placed[0]) in given_away
    assert os.stat(placed[0]).st_mtime == when
    assert not photo_import.file_entry(
        _entry("again.mp4", b"\0\0\0\x18ftypmp42" + b"0" * 64, when), None, str(tmp_path), known
    )


def test_a_turned_photo_with_a_future_time_gets_a_newer_one_before_it_is_handed_back(tmp_path, given_away):
    p = tmp_path / "a.jpg"
    p.write_bytes(ps.jpeg())
    st = os.stat(p)
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 10**12))  # a clock in the future
    before = os.stat(p)
    after = photo_rotate.replace_file(str(p), ps.jpeg(orientation=6), before)
    assert after.st_mtime_ns > before.st_mtime_ns and str(p) in given_away


def test_a_carried_sidecar_gets_the_owner_its_photo_would(tmp_path, monkeypatch):
    """OS9-FILESMEDIA-19: a copied sidecar is like its new folder, a moved one keeps its owner."""
    from backend.services import photo_sidecars

    calls = []
    monkeypatch.setattr(owned, "like_before", lambda path, before: calls.append((os.path.basename(path), before)))
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "p.jpg.xmp").write_text("<x/>")
    found = [(str(tmp_path / "a" / "p.jpg.xmp"), ".jpg.xmp")]
    monkeypatch.setattr(photo_sidecars, "name_for", lambda photo, kind: photo + ".xmp")
    photo_sidecars.carry(found, str(tmp_path / "b" / "copy.jpg"), copy=True)
    photo_sidecars.carry(found, str(tmp_path / "b" / "moved.jpg"))
    assert calls[0] == ("copy.jpg.xmp", None)  # None: like the folder it is in
    assert calls[1][0] == "moved.jpg.xmp" and calls[1][1].st_size == 4

    def refused(path, before):
        raise RuntimeError("the door refused it")

    monkeypatch.setattr(owned, "like_before", refused)
    (tmp_path / "a" / "q.jpg.xmp").write_text("<y/>")
    done = photo_sidecars.carry([(str(tmp_path / "a" / "q.jpg.xmp"), "")], str(tmp_path / "b" / "q2.jpg"))
    assert len(done) == 1  # it followed its photo all the same
