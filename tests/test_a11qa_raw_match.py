"""A11-QA-20: a search (or the Map, or On this day) that matches only a pair's RAW file finds the
photo, shown as its JPEG, instead of losing it."""

from backend.services import photo_library
from tests.test_rawcv_a_raw_pairs import SYSTEM, _id, _items, lib, places  # noqa: F401 (fixtures)


def _caption(engine, path, words):
    with engine._write_lock:
        conn = engine._get_conn()
        conn.execute("UPDATE photo_assets SET caption_text = ? WHERE file_id = ?", (words, _id(engine, path)))
        conn.commit()
        conn.close()


def test_a_caption_only_the_raw_has_finds_the_pair_as_its_jpeg(lib):  # noqa: F811
    engine, root = lib
    shot, raw = str(root / "shot.JPG"), str(root / "shot.NEF")
    _caption(engine, raw, "lighthouse at dusk")
    found = _items(photo_library.search(SYSTEM, "lighthouse"))
    assert [i["path"] for i in found] == [shot]  # the pair, once, led by its JPEG
    assert found[0]["raw"]["path"] == raw


def test_a_match_on_both_files_still_shows_the_pair_once(lib):  # noqa: F811
    engine, root = lib
    for name in ("shot.JPG", "shot.NEF"):
        _caption(engine, str(root / name), "lighthouse")
    assert [i["path"] for i in _items(photo_library.search(SYSTEM, "lighthouse"))] == [str(root / "shot.JPG")]


def test_a_raw_on_its_own_is_found_as_itself(lib):  # noqa: F811
    engine, root = lib
    _caption(engine, str(root / "solo.nef"), "lighthouse")
    assert [i["path"] for i in _items(photo_library.search(SYSTEM, "lighthouse"))] == [str(root / "solo.nef")]
