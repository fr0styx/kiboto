"""Picture viewer: favourite, stars, label, tags, caption and edits in XMP sidecars."""

import os

import pytest

from backend.services import kib_favorites, photo_xmp
from tests import photo_samples as ps

DARKTABLE = """<?xml version="1.0" encoding="UTF-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="XMP Core 4.4.0-Exiv2">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:darktable="http://darktable.sf.net/"
    xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/"
    xmp:Rating="2"
    xmpMM:DerivedFrom="IMG_1.CR2"
    darktable:xmp_version="5">
   <darktable:colorlabels><rdf:Seq><rdf:li>3</rdf:li></rdf:Seq></darktable:colorlabels>
   <darktable:history><rdf:Seq><rdf:li darktable:operation="exposure" darktable:params="0000"/></rdf:Seq></darktable:history>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
"""


@pytest.fixture
def pic(tmp_path):
    p = tmp_path / "IMG_1.jpg"
    p.write_bytes(ps.jpeg())
    return str(p)


def test_a_new_sidecar_round_trips_every_field(pic):
    state = photo_xmp.write(
        pic, {"favourite": True, "rating": 4, "label": "red", "tags": ["beach", "Ana & Tom"], "caption": "Sunset <3"}
    )
    assert os.path.exists(pic + ".xmp")
    assert {k: state[k] for k in ("favourite", "rating", "label", "tags", "caption")} == {
        "favourite": True,
        "rating": 4,
        "label": "red",
        "tags": ["beach", "Ana & Tom"],
        "caption": "Sunset <3",
    }
    raw = ps.read_text(pic + ".xmp")
    assert 'xmp:Rating="4"' in raw and 'xmp:Label="Red"' in raw and "<dc:subject>" in raw
    assert 'xml:lang="x-default"' in raw and 'kiboto:Favourite="True"' in raw
    assert raw.startswith("<?xpacket begin=") and photo_samples_untouched(pic)
    cleared = photo_xmp.write(pic, {"label": None, "tags": [], "caption": "", "favourite": False})
    assert cleared["label"] is None and cleared["tags"] == [] and cleared["caption"] == ""
    assert cleared["favourite"] is False and cleared["rating"] == 4


def photo_samples_untouched(pic):
    return ps.read(pic) == ps.jpeg()


def test_a_darktable_sidecar_keeps_its_history_and_prefixes(pic):
    with open(pic + ".xmp", "w", encoding="utf-8") as f:
        f.write(DARKTABLE)
    before = photo_xmp.read(pic)
    assert before["rating"] == 2 and before["label"] == "blue"  # darktable's colour 3
    photo_xmp.write(pic, {"rating": 5, "tags": ["trip"]})
    raw = ps.read_text(pic + ".xmp")
    assert "darktable:history" in raw and 'darktable:operation="exposure"' in raw
    assert 'xmpMM:DerivedFrom="IMG_1.CR2"' in raw and "ns0:" not in raw
    after = photo_xmp.read(pic)
    assert after["rating"] == 5 and after["tags"] == ["trip"] and after["label"] == "blue"
    photo_xmp.write(pic, {"label": "green"})  # one label: darktable's own goes
    assert photo_xmp.read(pic)["label"] == "green" and "colorlabels" not in ps.read_text(pic + ".xmp")


def test_lightrooms_stem_sidecar_is_read_and_carried_over(tmp_path):
    raw_file = tmp_path / "IMG_2.CR2"
    raw_file.write_bytes(b"II*\0")
    (tmp_path / "IMG_2.xmp").write_text(
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"'
        ' xmp:Rating="3" xmp:Label="Purple" crs:Exposure2012="+0.50"/></rdf:RDF></x:xmpmeta>'
    )
    state = photo_xmp.read(str(raw_file))
    assert state["rating"] == 3 and state["label"] == "purple" and state["sources"] == ["stem_sidecar"]
    photo_xmp.write(str(raw_file), {"favourite": True})
    written = (tmp_path / "IMG_2.CR2.xmp").read_text()
    assert 'crs:Exposure2012="+0.50"' in written and 'xmp:Rating="3"' in written
    assert (tmp_path / "IMG_2.xmp").read_text().count("Rating") == 1  # Lightroom's file is left alone


def test_embedded_xmp_is_read_and_a_sidecar_wins(tmp_path):
    body = (
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/"'
        b' xmp:Rating="1"><dc:subject><rdf:Bag><rdf:li>camera</rdf:li></rdf:Bag></dc:subject>'
        b"</rdf:Description></rdf:RDF></x:xmpmeta>"
    )
    data = ps.jpeg()
    seg = b"\xff\xe1" + (len(body) + 31).to_bytes(2, "big") + b"http://ns.adobe.com/xap/1.0/\0" + body
    p = tmp_path / "e.jpg"
    p.write_bytes(data[:2] + seg + data[2:])
    assert photo_xmp.read(str(p))["rating"] == 1 and photo_xmp.read(str(p))["sources"] == ["embedded"]
    photo_xmp.write(str(p), {"rating": 4})
    state = photo_xmp.read(str(p))
    assert state["rating"] == 4 and state["tags"] == ["camera"] and state["sources"] == ["embedded", "sidecar"]


def test_hostile_or_odd_sidecars_are_not_followed(pic, tmp_path):
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;">]>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/" dc:description="&b;"/></rdf:RDF></x:xmpmeta>'
    )
    with open(pic + ".xmp", "w") as f:
        f.write(bomb)
    assert photo_xmp.read(pic)["caption"] == ""
    with pytest.raises(ValueError):  # an unreadable sidecar is never overwritten
        photo_xmp.write(pic, {"rating": 1})
    os.remove(pic + ".xmp")
    secret = tmp_path / "secret.xmp"
    secret.write_text(DARKTABLE)
    os.symlink(secret, pic + ".xmp")
    assert photo_xmp.read(pic)["rating"] == 0  # a sidecar that is a link is not read


def test_edits_are_kept_in_kibotos_namespace(pic):
    edit = {"crop": {"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.6}, "straighten": -2.5, "rotate": 90}
    state = photo_xmp.write(pic, {"edit": edit})
    assert state["edit"] == edit
    raw = ps.read_text(pic + ".xmp")
    assert 'kiboto:CropX="0.100000"' in raw and 'kiboto:Rotate="90"' in raw
    assert photo_xmp.write(pic, {"edit": None})["edit"] is None


class TestRoutes:
    def _photo(self, pool_tree, name="meta.jpg"):
        p = os.path.realpath(os.path.join(pool_tree, "media", "photos", name))
        with open(p, "wb") as f:
            f.write(ps.jpeg())
        return p

    def test_put_and_get_meta_keep_kib_favourites_in_step(self, client, auth_headers, pool_tree):
        p = self._photo(pool_tree)
        try:
            r = client.put(
                "/api/fs/photo/meta",
                params={"path": p},
                json={"favourite": True, "rating": 5, "tags": [" a ", "a", "b"]},
                headers=auth_headers,
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["favourite"] is True and body["favourite_from"] == "sidecar"
            assert body["rating"] == 5 and body["tags"] == ["a", "b"] and body["sidecar"] == p + ".xmp"
            me = client.get("/api/auth/me", headers=auth_headers).json()
            principal = type("P", (), {"username": (me.get("user") or me).get("username")})()
            assert p in kib_favorites.load(principal)
            client.put("/api/fs/photo/meta", params={"path": p}, json={"favourite": False}, headers=auth_headers)
            assert p not in kib_favorites.load(principal)
            assert (
                client.put("/api/fs/photo/meta", params={"path": p}, json={}, headers=auth_headers).status_code == 400
            )
            bad = client.put("/api/fs/photo/meta", params={"path": p}, json={"rating": 9}, headers=auth_headers)
            assert bad.status_code == 422
        finally:
            for f in (p, p + ".xmp"):
                os.path.exists(f) and os.remove(f)

    def test_an_old_kib_favourite_shows_until_the_sidecar_says(self, client, auth_headers, pool_tree):
        p = self._photo(pool_tree, "kibfav.jpg")
        try:
            assert client.post("/api/ai/favorites", json={"path": p}, headers=auth_headers).json()["is_favorite"]
            body = client.get("/api/fs/photo/meta", params={"path": p}, headers=auth_headers).json()
            assert body["favourite"] is True and body["favourite_from"] == "kib"
            assert not os.path.exists(p + ".xmp")  # reading writes nothing
        finally:
            os.remove(p)

    def test_edit_saved_drawn_and_reverted(self, client, auth_headers, pool_tree):
        p = self._photo(pool_tree, "edit.jpg")
        try:
            r = client.put(
                "/api/fs/photo/edit",
                params={"path": p},
                json={"rotate": 90, "crop": {"x": 0, "y": 0, "w": 0.5, "h": 1}},
                headers=auth_headers,
            )
            assert r.status_code == 200 and r.json()["edited_url"]
            img = client.get("/api/fs/image", params={"path": p, "edited": 1, "size": "full"}, headers=auth_headers)
            assert img.status_code == 200 and ps.size_of(img.content) == (24, 64)  # 64x48 turned, half kept
            dl = client.get("/api/fs/image", params={"path": p, "edited": 1, "download": 1}, headers=auth_headers)
            assert "attachment" in dl.headers["content-disposition"] and "edited" in dl.headers["content-disposition"]
            assert (
                client.put("/api/fs/photo/edit", params={"path": p}, json={}, headers=auth_headers).json()["edit"]
                is None
            )
            orig = client.get("/api/fs/image", params={"path": p, "edited": 1}, headers=auth_headers)
            assert orig.content == ps.jpeg()  # no edit: the file as it is
            bad = client.put(
                "/api/fs/photo/edit",
                params={"path": p},
                json={"crop": {"x": 0.8, "y": 0, "w": 0.5, "h": 1}},
                headers=auth_headers,
            )
            assert bad.status_code == 422
        finally:
            for f in (p, p + ".xmp"):
                os.path.exists(f) and os.remove(f)
