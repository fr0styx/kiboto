"""A11-SEC-2: a RAW photo's turn (and its undo) reads the XMP sidecar without following a link.
Someone who may make links in a shared folder swaps the sidecar for a link to another person's
private sidecar between Kiboto's look and its read; the turn must never copy that file's text
into a plain sidecar everyone with the folder can read."""

import os

import pytest

from backend.services import photo_rotate, photo_sidecar_turn, photo_xmp

SECRET = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    b'<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/" dc:description="PRIVATE CAPTION"/>'
    b"</rdf:RDF></x:xmpmeta>"
)
PLAIN = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    b'<rdf:Description rdf:about=""/></rdf:RDF></x:xmpmeta>'
)


@pytest.fixture
def share(tmp_path, monkeypatch):
    monkeypatch.setattr(photo_rotate.config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(photo_sidecar_turn, "follow_in_index", lambda *a, **_kw: False)
    monkeypatch.setattr(photo_sidecar_turn, "shown", lambda *_a, **_kw: 1)
    secret = tmp_path / "homes" / "bob" / "IMG_1.xmp"
    secret.parent.mkdir(parents=True)
    secret.write_bytes(SECRET)
    folder = tmp_path / "share"
    folder.mkdir()
    raw = folder / "a.dng"
    raw.write_bytes(b"x")
    side = folder / "a.xmp"
    side.write_bytes(PLAIN)
    return str(raw), str(side), str(secret)


def _swap(side, secret):
    os.remove(side)
    os.symlink(secret, side)


def test_a_sidecar_swapped_for_a_link_after_the_look_is_not_read_through(share, monkeypatch):
    """The race of the audit's probe: the link lands after Kiboto looked at the sidecar."""
    raw, side, secret = share
    real_lstat = os.lstat
    looks = []

    def look_then_swap(p, *a, **k):
        st = real_lstat(p, *a, **k)
        if os.fspath(p) == side:
            looks.append(1)
            if len(looks) == 2:  # the look that decided "a plain file"
                _swap(side, secret)
        return st

    monkeypatch.setattr(photo_xmp.os, "lstat", look_then_swap)
    try:
        photo_xmp.write_orientation(raw, 6)
    except ValueError:
        pass  # refused: fine
    monkeypatch.setattr(photo_xmp.os, "lstat", real_lstat)
    assert b"PRIVATE CAPTION" not in _read_name(side)
    with open(secret, "rb") as f:
        assert f.read() == SECRET  # the other person's file is untouched


def _read_name(path):
    if os.path.islink(path):
        return b""
    with open(path, "rb") as f:
        return f.read()


def test_a_link_in_place_when_it_is_read_is_refused(share, monkeypatch):
    raw, side, secret = share
    chosen = photo_xmp.turn_sidecar(raw)
    _swap(side, secret)
    monkeypatch.setattr(photo_xmp, "turn_sidecar", lambda _p: chosen)
    with pytest.raises(ValueError, match="not a plain file"):
        photo_xmp.write_orientation(raw, 6)
    assert os.path.islink(side)


def test_a_fifo_or_folder_as_sidecar_is_refused_without_waiting(share):
    raw, side, _secret = share
    os.remove(side)
    os.mkfifo(side)
    with pytest.raises(ValueError, match="not a plain file"):
        photo_xmp.read_plain(side)
    os.remove(side)
    os.mkdir(side)
    with pytest.raises(ValueError, match="not a plain file"):
        photo_xmp.write_orientation(raw, 6)


def test_a_sidecar_larger_than_a_sidecar_is_refused(share):
    raw, side, _secret = share
    with open(side, "wb") as f:
        f.write(b" " * (photo_xmp.MAX_BYTES + 1))
    with pytest.raises(ValueError, match="larger"):
        photo_xmp.write_orientation(raw, 6)
    assert photo_xmp.read_plain(side + ".none") == (None, None)


def test_undo_never_reads_through_a_link(share, tmp_path):
    raw, side, _secret = share
    done = photo_sidecar_turn.turn(raw, 1, None, "ann")
    after = tmp_path / "homes" / "bob" / "after.xmp"
    with open(side, "rb") as f:
        after.write_bytes(f.read())  # the same bytes as the turn left, so only the link differs
    _swap(side, str(after))
    with pytest.raises(photo_rotate.Refused) as e:
        photo_sidecar_turn.undo(raw, done["undo"]["token"], "ann")
    assert e.value.key == "photo_undo_changed" and os.path.islink(side)
