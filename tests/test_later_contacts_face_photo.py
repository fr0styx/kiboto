"""Contacts' "Use a photo from Photos" (later-contacts): the people in Photos' People a person may open
photos of, one person's faces, and a square contact photo cut around a face from the index's small
picture; the contact's optional link to that person (X-KIBOTO-PHOTOS-PERSON) is kept in its vCard."""

import base64
import io

import pytest
from PIL import Image

from backend.services import contact_face_photo as cfp
from backend.services import contacts_app as svc
from backend.services import photo_faces, photo_library, photo_settings
from tests.test_photos_app import (  # noqa: F401 (fixtures)
    _person,
    _run_all,
    lib,
    model,
    places,
    private_is_hidden,
)

SYSTEM = None


@pytest.fixture
def faces_on(lib, model, private_is_hidden, monkeypatch):
    monkeypatch.setattr(photo_faces, "start", lambda: False)  # batches are run here, not in a thread
    photo_faces.save_settings(True, None)
    _run_all(model)
    ids = {r["canonical_path"]: int(r["file_id"]) for r in photo_library.light(SYSTEM)}
    yield lib, ids
    photo_faces.forget_all()


def _jpeg(url):
    assert url.startswith("data:image/jpeg;base64,")
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))


def test_nothing_is_offered_while_people_grouping_is_off(lib):
    assert cfp.enabled() is False
    assert cfp.people(_person("ann")) == {"enabled": False, "people": []}
    assert cfp.faces(1, _person("ann")) == []
    with pytest.raises(cfp.NotOffered):
        cfp.photo(1, 1, _person("ann"))


def test_only_faces_in_photos_the_person_may_open_are_offered(faces_on):
    (_engine, root), ids = faces_on
    ann, ben = _person("ann"), _person("ben")
    found = cfp.people(ann)
    assert found["enabled"] is True and len(found["people"]) == 1
    pid = found["people"][0]["person_id"]
    diary = ids[str(root / "secret" / "diary.jpg")]
    assert diary in {f["file_id"] for f in cfp.faces(pid, ann)}
    ben_faces = {f["file_id"] for f in cfp.faces(pid, ben)}
    assert ben_faces and diary not in ben_faces  # not a photo ben may open
    with pytest.raises(cfp.NotOffered):
        cfp.photo(pid, diary, ben)
    with pytest.raises(cfp.NotOffered):
        cfp.photo(pid + 99, diary, ann)  # another person's face
    pic = _jpeg(cfp.photo(pid, diary, ann))
    assert pic.size[0] == pic.size[1] and cfp.MIN_EDGE <= pic.size[0] <= cfp.EDGE


def test_people_hidden_for_the_household_or_by_the_person_are_left_out(faces_on):
    _lib, _ids = faces_on
    ann = _person("ann")
    pid = cfp.people(ann)["people"][0]["person_id"]
    photo_settings.save_prefs("ann", {"hidden_people": [pid]})
    try:
        assert cfp.people(ann)["people"] == [] and cfp.faces(pid, ann) == []
        assert cfp.people(_person("ben"))["people"]  # their own choice: not ben's
    finally:
        photo_settings.save_prefs("ann", {"hidden_people": []})
    photo_faces.hide_person(pid, True)
    assert cfp.people(ann)["people"] == [] and cfp.faces(pid, ann) == []


def test_the_square_is_cut_around_the_face_and_kept_inside_the_picture():
    img = Image.new("RGB", (400, 200), (0, 0, 0))
    for x in range(300, 340):  # a white face near the right edge
        for y in range(80, 120):
            img.putpixel((x, y), (255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "WEBP")
    out = Image.open(io.BytesIO(cfp.square(buf.getvalue(), [0.75, 0.4, 0.1, 0.2]))).convert("L")
    assert out.size == (cfp.MIN_EDGE, cfp.MIN_EDGE)  # a 72 px square: made the smallest contact photo
    assert out.getpixel((out.size[0] // 2, out.size[1] // 2)) > 200  # the face in the middle
    big = Image.open(io.BytesIO(cfp.square(buf.getvalue(), [0.0, 0.0, 1.0, 1.0])))
    assert big.size == (200, 200)  # never bigger than the picture's short side


def test_the_link_to_a_person_is_kept_in_the_vcard_and_can_be_taken_out():
    base = {"fn": "Sam Rivera", "first_name": "Sam", "last_name": "Rivera"}
    _uid, text = svc.build_vcard_text({**base, "photos_person": 12})
    assert "X-KIBOTO-PHOTOS-PERSON:12" in text
    card = svc.parse_contact_card({"name": "a.vcf", "etag": "1", "text": text}, "contacts")
    assert card["photos_person"] == 12
    _uid, kept = svc.build_vcard_text(base, existing_text=text)  # not sent: left as it is
    assert "X-KIBOTO-PHOTOS-PERSON:12" in kept
    _uid, gone = svc.build_vcard_text({**base, "photos_person": 0}, existing_text=text)
    assert "X-KIBOTO-PHOTOS-PERSON" not in gone
    odd = text.replace("X-KIBOTO-PHOTOS-PERSON:12", "X-KIBOTO-PHOTOS-PERSON:nope")
    assert svc.parse_contact_card({"name": "a.vcf", "etag": "1", "text": odd}, "contacts")["photos_person"] == 0


def test_the_routes(client, auth_headers, faces_on):
    (_engine, root), ids = faces_on
    ov = client.get("/api/contacts/overview", headers=auth_headers).json()
    assert ov["photo_people"] is True
    people = client.get("/api/contacts/photo-people", headers=auth_headers).json()
    pid = people["people"][0]["person_id"]
    faces = client.get(f"/api/contacts/photo-people/{pid}", headers=auth_headers).json()["faces"]
    rome = ids[str(root / "rome.jpg")]
    assert rome in {f["file_id"] for f in faces}
    made = client.post(f"/api/contacts/photo-people/{pid}/photo", json={"file_id": rome}, headers=auth_headers)
    assert made.status_code == 200, made.text
    url = made.json()["photo_data_url"]
    _jpeg(url)
    saved = client.post(
        "/api/contacts/contacts",
        json={"fn": "Sam", "photo_action": "set", "photo_data_url": url, "photos_person": pid},
        headers=auth_headers,
    )
    assert saved.status_code in (200, 201), saved.text
    contact = saved.json()["contact"]
    assert contact["photos_person"] == pid and contact["photo_data_url"].startswith("data:image/jpeg")
    nope = client.post(f"/api/contacts/photo-people/{pid}/photo", json={"file_id": 999999}, headers=auth_headers)
    assert nope.status_code == 404 and nope.json()["error"] == "face_not_offered"
