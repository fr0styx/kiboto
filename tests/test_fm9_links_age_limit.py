"""OS9-FILESMEDIA-2: share links and the family portal keep the age limit of the person behind them,
as the Videos app does."""

import io
import os
import shutil
import uuid
import zipfile

import pytest
from starlette.exceptions import HTTPException

from backend.api import portal
from backend.api.files import share_links
from backend.auth import AuthenticatedPrincipal
from backend.services import path_access, video_ratings


@pytest.fixture
def films(pool_tree):
    d = os.path.join(pool_tree, "fm9-" + uuid.uuid4().hex[:8])
    os.makedirs(d)
    with open(os.path.join(d, "Grown-up film (2016).mkv"), "wb") as f:
        f.write(b"\x1a\x45\xdf\xa3" + b"0" * 32)
    with open(os.path.join(d, "notes.txt"), "w") as f:
        f.write("hello")
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def limit(monkeypatch):
    """Who has an age limit; such a person may play no .mkv here."""
    held: set[str] = set()

    def path_check(username):
        return (lambda p: not p.endswith(".mkv")) if username in held else None

    monkeypatch.setattr(video_ratings, "path_check", path_check)
    return held


def _link(client, auth_headers, path):
    return client.post("/api/fs/share-links", json={"path": path, "expires_hours": 1}, headers=auth_headers)


def test_a_person_with_a_limit_cannot_make_a_link_to_a_refused_film(client, auth_headers, films, limit):
    limit.add("admin")
    res = _link(client, auth_headers, os.path.join(films, "Grown-up film (2016).mkv"))
    assert res.status_code == 403 and "age limit" in res.text
    assert _link(client, auth_headers, os.path.join(films, "notes.txt")).status_code == 200


def test_a_link_made_before_the_limit_stops_handing_out_the_film(client, auth_headers, films, limit):
    film = _link(client, auth_headers, os.path.join(films, "Grown-up film (2016).mkv")).json()["token"]
    folder = _link(client, auth_headers, films).json()["token"]
    assert client.get(f"/api/fs/shared/{film}").status_code == 200
    limit.add("admin")
    refused = client.get(f"/api/fs/shared/{film}")
    assert refused.status_code == 403 and "age limit" in refused.text
    zipped = client.get(f"/api/fs/shared/{folder}")
    assert zipped.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(zipped.content)).namelist()
    assert names == [f"{os.path.basename(films)}/notes.txt"]


def test_the_plain_folder_zip_keeps_every_file(films):
    data = b"".join(share_links._stream_folder_zip(films))
    assert len(zipfile.ZipFile(io.BytesIO(data)).namelist()) == 2


def test_the_maker_check_is_nothing_without_a_limit(limit):
    assert share_links._maker_age_check("someone") is None
    assert share_links._maker_age_check(None) is None
    limit.add("kid")
    check = share_links._maker_age_check("kid")
    assert check("/x/a.txt") and not check("/x/b.mkv")


def test_the_family_portal_keeps_the_limit(films, limit, monkeypatch):
    monkeypatch.setattr(path_access, "check_user_path_access", lambda *a, **k: None)
    kid = AuthenticatedPrincipal({"username": "kid", "role_id": "kid", "scopes": ["shares:read"]})
    film = os.path.join(films, "Grown-up film (2016).mkv")
    assert portal._readable_file(film, kid).endswith(".mkv")  # no limit yet
    limit.add("kid")
    with pytest.raises(HTTPException) as refused:
        portal._readable_file(film, kid)
    assert refused.value.status_code == 403
    assert portal._readable_file(os.path.join(films, "notes.txt"), kid).endswith("notes.txt")
