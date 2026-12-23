"""Photos' "Keep my edits in a file beside each photo" (later-xmp): a title (dc:title) beside the other
marks, an edit's crop and quarter turns in the standard fields (crs:, tiff:Orientation), edits kept in
Kiboto for a folder the person can't change, and Kib's index reading the sidecars other apps write."""

import os

import pytest

from backend.api.files import photos as photos_api
from backend.services import (
    photo_edits_beside,
    photo_library,
    photo_rotate,
    photo_settings,
    photo_sidecar_index,
    photo_xmp,
)
from tests import photo_samples as ps
from tests.test_photos_app import _person, lib, places, private_is_hidden  # noqa: F401 (fixtures)

SYSTEM = None


@pytest.fixture
def pic(tmp_path):
    p = tmp_path / "IMG_2.jpg"
    p.write_bytes(ps.jpeg())
    return str(p)


@pytest.fixture
def own_store(tmp_path, monkeypatch):
    monkeypatch.setattr(photo_edits_beside, "_file", lambda: str(tmp_path / "photo_my_marks.json"))


@pytest.fixture
def nobody_keeps():
    yield
    for who in ("ann", "sam"):
        photo_settings.save_prefs(who, {"sidecar": False})


# ---------- the sidecar's fields ----------


def test_a_title_is_kept_in_dc_title_with_the_other_marks(pic):
    assert "title" in photo_xmp.MARKS and photo_xmp.read(pic)["title"] == ""
    state = photo_xmp.write(pic, {"title": "Den at the lake", "rating": 3})
    assert state["title"] == "Den at the lake" and state["rating"] == 3
    raw = ps.read_text(pic + ".xmp")
    assert "<dc:title>" in raw and 'xml:lang="x-default"' in raw
    assert photo_xmp.write(pic, {"title": ""})["title"] == "" and "<dc:title>" not in ps.read_text(pic + ".xmp")
    assert ps.read(pic) == ps.jpeg()  # the photo itself is never written


def test_sidecar_fields_read_the_sidecars_alone(tmp_path):
    p = tmp_path / "DSC_9.jpg"
    p.write_bytes(b"not even a picture")  # never opened
    assert photo_xmp.sidecar_fields(str(p)) == {}
    (tmp_path / "DSC_9.xmp").write_text(
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="2" xmp:Label="Blue"/>'
        "</rdf:RDF></x:xmpmeta>"
    )
    photo_xmp.write(str(p), {"rating": 5})  # the file's own sidecar wins where both say
    found = photo_xmp.sidecar_fields(str(p))
    assert found["rating"] == 5 and found["label"] == "blue"


# ---------- an edit's standard fields ----------


def test_the_crop_is_measured_on_the_picture_as_the_file_stores_it():
    crop = {"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.6}
    assert photo_rotate.matrix(1) == ((1, 0), (0, 1)) and photo_rotate.matrix(99) == photo_rotate.matrix(1)
    plain = photo_xmp.stored_crop(crop, 1)
    assert plain == pytest.approx({"top": 0.2, "left": 0.1, "bottom": 0.8, "right": 0.6})
    # stored on its side and shown turned a quarter clockwise (6): shown x runs down the stored rows
    turned = photo_xmp.stored_crop(crop, 6)
    assert turned == pytest.approx({"top": 0.4, "left": 0.2, "bottom": 0.9, "right": 0.8})


def test_standard_values_follow_the_edit_and_take_out_what_kiboto_wrote_before():
    assert photo_xmp.standard_values({"rotate": 90}, None, 1) == {"orientation": 6}
    assert photo_xmp.standard_values({"rotate": 90}, None, 6)["orientation"] == 3  # on top of the file's turn
    assert photo_xmp.standard_values(None, {"rotate": 90, "crop": {"x": 0}}, 1) == {"orientation": None, "crop": None}
    assert photo_xmp.standard_values({}, None, 1) == {}  # nothing before, nothing now: nothing touched
    straight = {"crop": {"x": 0, "y": 0, "w": 0.5, "h": 1}, "straighten": 3}
    assert "crop" not in photo_xmp.standard_values(straight, None, 1)  # crs: can't say a straightened crop
    assert photo_xmp.standard_values(straight, {"crop": {"x": 0}}, 1) == {"crop": None}


def test_the_standard_fields_go_in_the_sidecar_and_come_out_again(pic):
    edit = {"rotate": 90, "crop": {"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.6}}
    photo_xmp.write(pic, {"edit": edit, "rating": 2})
    assert photo_edits_beside.mirror_edit(pic, edit, None) is True
    raw = ps.read(pic + ".xmp")
    assert photo_xmp.orientation_in(raw) == 6
    box = photo_xmp.adjustments_in(raw)["crop"]
    assert box == pytest.approx(photo_xmp.stored_crop(edit["crop"], 6), abs=1e-5)
    assert photo_xmp.read(pic)["edit"]["rotate"] == 90 and photo_xmp.read(pic)["rating"] == 2  # the rest stays
    photo_xmp.write(pic, {"edit": None})
    assert photo_edits_beside.mirror_edit(pic, None, edit) is True
    raw = ps.read(pic + ".xmp")
    assert photo_xmp.orientation_in(raw) is None and photo_xmp.adjustments_in(raw)["crop"] is None
    assert b"crs:HasCrop" not in raw and photo_xmp.read(pic)["rating"] == 2
    assert ps.read(pic) == ps.jpeg()


def test_a_turned_photo_and_odd_files_are_handled(tmp_path):
    turned = tmp_path / "turned.jpg"
    turned.write_bytes(ps.jpeg(orientation=6))
    photo_xmp.write(str(turned), {"edit": {"rotate": 90}})
    assert photo_edits_beside.mirror_edit(str(turned), {"rotate": 90}, None) is True
    assert photo_xmp.orientation_in(ps.read(str(turned) + ".xmp")) == 3
    raw_file = tmp_path / "IMG_3.CR2"
    raw_file.write_bytes(b"raw")
    assert photo_edits_beside.mirror_edit(str(raw_file), {"rotate": 90}, None) is True  # its turn goes elsewhere
    assert not os.path.exists(str(raw_file) + ".xmp")
    lone = tmp_path / "lone.jpg"
    lone.write_bytes(ps.jpeg())
    assert photo_edits_beside.mirror_edit(str(lone), {"rotate": 90}, None) is True  # no sidecar: nothing made
    assert not os.path.exists(str(lone) + ".xmp")
    (tmp_path / "lone.jpg.xmp").write_bytes(b"<not xmp")
    assert photo_edits_beside.mirror_edit(str(lone), {"rotate": 90}, None) is False  # left as it was
    assert ps.read(str(lone) + ".xmp") == b"<not xmp"


# ---------- the setting and edits kept in Kiboto ----------


def test_the_setting_is_off_until_turned_on(nobody_keeps):
    assert photo_settings.prefs("sam")["sidecar"] is False and photo_edits_beside.keeps("sam") is False
    assert photo_settings.anyone_keeps_sidecars() is False
    photo_settings.save_prefs("sam", {"sidecar": True})
    assert photo_edits_beside.keeps("sam") is True and photo_settings.anyone_keeps_sidecars() is True
    assert photo_edits_beside.keeps("") is False


def test_edits_kept_in_kiboto_are_each_persons_own(own_store, monkeypatch):
    monkeypatch.setattr(photo_edits_beside, "MAX_KEPT", 2)
    assert photo_edits_beside.kept("sam", "/p/a.jpg") == {}
    assert photo_edits_beside.keep("Sam", "/p/a.jpg", {"rating": 4, "nope": 1}) == {"rating": 4}
    photo_edits_beside.keep("sam", "/p/a.jpg", {"label": "red"})
    assert photo_edits_beside.kept("sam", "/p/a.jpg") == {"rating": 4, "label": "red"}
    assert photo_edits_beside.kept("alex", "/p/a.jpg") == {}
    photo_edits_beside.keep("sam", "/p/b.jpg", {"rating": 1})
    photo_edits_beside.keep("sam", "/p/c.jpg", {"rating": 2})
    assert photo_edits_beside.kept("sam", "/p/a.jpg") == {}  # the oldest goes past MAX_KEPT
    photo_edits_beside.drop("sam", "/p/b.jpg")
    assert photo_edits_beside.kept("sam", "/p/b.jpg") == {} and photo_edits_beside.kept("sam", "/p/c.jpg")
    photo_edits_beside.drop("sam", "/p/c.jpg")
    photo_edits_beside.drop("nobody", "/p/c.jpg")
    photo_edits_beside.keep("alex", "/p/a.jpg", {"favourite": True})
    photo_edits_beside.forget_person("alex")
    photo_edits_beside.forget_person("alex")
    assert photo_edits_beside.kept("alex", "/p/a.jpg") == {}


def test_the_view_says_where_edits_go(own_store, monkeypatch):
    base = {"rating": 1, "favourite": False, "favourite_from": "sidecar"}
    off = photo_edits_beside.view(base, "sam", "/p/a.jpg", True)
    assert off["keeps"] is False and off["kept_in"] == "file" and off["title"] == "" and off["may_write"] is True
    monkeypatch.setattr(photo_edits_beside, "keeps", lambda who: True)
    photo_edits_beside.keep("sam", "/p/a.jpg", {"rating": 5, "favourite": True})
    on = photo_edits_beside.view(base, "sam", "/p/a.jpg", False)
    assert on["kept_in"] == "kiboto" and on["rating"] == 5 and on["favourite"] is True
    assert on["favourite_from"] == "kiboto"


# ---------- Kib's index reads the sidecars ----------


def _sidecar_rows(engine):
    conn = engine._get_conn(readonly=True)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'photo_sidecar_marks'").fetchone():
            return None
        return {
            int(r[0]): tuple(r[1:])
            for r in conn.execute("SELECT file_id, rating, label, favourite, words FROM photo_sidecar_marks")
        }
    finally:
        conn.close()


def test_the_index_reads_sidecars_only_while_someone_keeps_edits_beside_photos(lib, private_is_hidden, nobody_keeps):
    engine, root = lib
    rome = str(root / "rome.jpg")
    photo_xmp.write(rome, {"rating": 4, "label": "red", "tags": ["lakeside"], "title": "Evening", "favourite": True})
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    assert _sidecar_rows(engine) is None  # nobody turned it on: nothing read
    assert photo_edits_beside.search_clause(_person("ann")) == ""
    assert photo_edits_beside.sidecar_favourites(_person("ann")) == []

    photo_settings.save_prefs("ann", {"sidecar": True})
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    rows = _sidecar_rows(engine)
    assert list(rows.values()) == [(4, "red", 1, "Evening lakeside")]
    assert photo_edits_beside.sidecar_favourites(_person("ann")) == [rome]
    assert photo_edits_beside.sidecar_favourites(_person("ben")) == []  # ben doesn't keep them
    found = [r["canonical_path"] for r in photo_library.search_rows(_person("ann"), "lakeside")[1]]
    assert found == [rome]
    assert photo_library.search_rows(_person("ben"), "lakeside")[1] == []
    assert rome in [i["path"] for d in photo_library.favourites(_person("ann"))["days"] for i in d["items"]]

    photo_xmp.write(rome, {"rating": 1})  # Kiboto's own write is noted at once
    photo_edits_beside.note(rome)
    assert list(_sidecar_rows(engine).values())[0][0] == 1
    photo_edits_beside.note(str(root / "not indexed.jpg"))  # nothing to note
    os.remove(rome + ".xmp")
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    assert _sidecar_rows(engine) == {}  # the sidecar went: so did its row


def test_a_sidecar_matches_its_photo_by_name_or_stem():
    class E:
        def __init__(self, name):
            self.name = name

    here = {"/d/a.jpg": {}, "/d/a.cr2": {}, "/d/b.jpg": {}}
    found = photo_sidecar_index._sidecars_by_photo([E("a.xmp"), E("b.jpg.xmp"), E("c.xmp"), E("a.jpg")], here)
    assert sorted(found) == ["/d/a.cr2", "/d/a.jpg", "/d/b.jpg"]
    assert [e.name for e in found["/d/b.jpg"]] == ["b.jpg.xmp"]
    assert photo_sidecar_index.row_of({"tags": ["x"] * 3, "caption": " hi  there "}) == (0, "", 0, "x x x hi there")


# ---------- the viewer's routes ----------


class TestRoutes:
    def _photo(self, pool_tree, name):
        p = os.path.realpath(os.path.join(pool_tree, "media", "photos", name))
        with open(p, "wb") as f:
            f.write(ps.jpeg())
        return p

    def _off(self, client, auth_headers):
        client.put("/api/photos/settings/me", json={"sidecar": False}, headers=auth_headers)

    def test_with_the_setting_off_marks_work_as_before_with_a_title(self, client, auth_headers, pool_tree):
        p = self._photo(pool_tree, "marks.jpg")
        try:
            body = client.get("/api/fs/photo/marks", params={"path": p}, headers=auth_headers).json()
            assert body["keeps"] is False and body["kept_in"] == "file" and body["title"] == ""
            r = client.put(
                "/api/fs/photo/marks", params={"path": p}, json={"title": "Jo", "rating": 2}, headers=auth_headers
            )
            assert r.status_code == 200, r.text
            assert r.json()["title"] == "Jo" and photo_xmp.read(p)["title"] == "Jo"
            assert (
                client.put("/api/fs/photo/marks", params={"path": p}, json={}, headers=auth_headers).status_code == 400
            )
            edit = client.put("/api/fs/photo/edit", params={"path": p}, json={"rotate": 90}, headers=auth_headers)
            assert "standard" not in edit.json()  # off: Kiboto's own fields only, as before
            assert photo_xmp.orientation_in(ps.read(p + ".xmp")) is None
        finally:
            for f in (p, p + ".xmp"):
                os.path.exists(f) and os.remove(f)

    def test_with_the_setting_on(self, client, auth_headers, pool_tree, monkeypatch):
        p = self._photo(pool_tree, "beside.jpg")
        try:
            r = client.put("/api/photos/settings/me", json={"sidecar": True}, headers=auth_headers)
            assert r.status_code == 200 and r.json()["me"]["sidecar"] is True
            edit = client.put("/api/fs/photo/edit", params={"path": p}, json={"rotate": 90}, headers=auth_headers)
            assert edit.json()["standard"] is True and photo_xmp.orientation_in(ps.read(p + ".xmp")) == 6
            monkeypatch.setattr(photos_api, "_may_write", lambda target, principal: False)
            kept = client.put(
                "/api/fs/photo/marks", params={"path": p}, json={"rating": 5, "favourite": True}, headers=auth_headers
            )
            assert kept.status_code == 200, kept.text
            body = kept.json()
            assert body["kept_in"] == "kiboto" and body["rating"] == 5 and body["favourite_from"] == "kiboto"
            assert photo_xmp.read(p)["rating"] == 0  # the file is not changed
            monkeypatch.setattr(photos_api, "_may_write", lambda target, principal: True)
            back = client.put("/api/fs/photo/marks", params={"path": p}, json={"rating": 3}, headers=auth_headers)
            assert back.json()["kept_in"] == "file" and photo_xmp.read(p)["rating"] == 3
            again = client.get("/api/fs/photo/marks", params={"path": p}, headers=auth_headers).json()
            assert again["rating"] == 3 and again["favourite_from"] != "kiboto"  # the copy in Kiboto went
        finally:
            self._off(client, auth_headers)
            for f in (p, p + ".xmp"):
                os.path.exists(f) and os.remove(f)
