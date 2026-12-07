"""PK-4: HEAD on a file download or stream answers like GET, without the body: the same checks
(sign-in, scope, share access) and the same headers. It used to fall through to the /api catch-all."""

from unittest.mock import patch

import pytest

BODY = b"0123456789" * 50


@pytest.fixture
def film(tmp_path):
    root = tmp_path / "user"
    root.mkdir()
    f = root / "Clip.mp4"
    f.write_bytes(BODY)
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        yield f


@pytest.mark.parametrize("route", ["/api/fs/download", "/api/fs/stream", "/api/v1/fs/stream"])
def test_head_answers_like_get_without_the_body(client, auth_headers, film, route):
    got = client.get(route, params={"path": str(film)}, headers=auth_headers)
    head = client.head(route, params={"path": str(film)}, headers=auth_headers)
    assert got.status_code == head.status_code == 200
    assert head.content == b""
    for name in ("content-length", "content-type", "etag", "last-modified", "x-content-type-options"):
        assert head.headers.get(name) == got.headers.get(name), name
    assert head.headers["content-length"] == str(len(BODY))


def test_head_with_a_range_gives_the_parts_headers(client, auth_headers, film):
    head = client.head("/api/fs/stream", params={"path": str(film)}, headers={**auth_headers, "Range": "bytes=10-19"})
    assert head.status_code == 206 and head.content == b""
    assert head.headers["content-range"] == f"bytes 10-19/{len(BODY)}"
    assert head.headers["content-length"] == "10"


def test_head_reads_nothing_of_the_file(client, auth_headers, film, monkeypatch):
    from backend.api.files import preview

    monkeypatch.setattr(preview, "_read_span", lambda *a, **_kw: pytest.fail("the file was read for HEAD"))
    assert client.head("/api/fs/stream", params={"path": str(film)}, headers=auth_headers).status_code == 200


def test_head_makes_the_same_checks(client, auth_headers, film, tmp_path):
    outside = tmp_path / "elsewhere.mp4"
    outside.write_bytes(b"x")
    for route in ("/api/fs/download", "/api/fs/stream"):
        assert client.head(route, params={"path": str(outside)}, headers=auth_headers).status_code == 403
        missing = str(film.parent / "nothing.mp4")
        assert client.head(route, params={"path": missing}, headers=auth_headers).status_code == 404
        client.cookies.clear()
        assert client.head(route, params={"path": str(film)}).status_code == 401
