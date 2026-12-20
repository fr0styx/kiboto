"""ADR 0023: chunked uploads survive a restart, say which pieces arrived, are found again by a
re-picked file, can be cancelled, refuse a damaged piece, skip a file that is there already,
sort photos by date when asked, and hold the quota until they end."""

import hashlib
import os
import secrets
import shutil
import time

import pytest

from backend.api.files import uploads
from backend.services import upload_sessions, upload_staging, user_spaces
from backend.users_db import create_user


@pytest.fixture
def updir(paths):
    d = os.path.join(paths["pool"], "resume-" + secrets.token_hex(3))
    os.makedirs(d)
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _fp(data: bytes) -> str:
    span = uploads.FINGERPRINT_SPAN
    h = hashlib.sha256(f"{len(data)}:".encode())
    h.update(data[:span])
    if len(data) > span:
        h.update(data[max(span, len(data) - span) :])
    return "f1:" + h.hexdigest()


def _init(client, headers, folder, name, data, **extra):
    body = {"destination_dir": folder, "filename": name, "total_size": len(data), **extra}
    return client.post("/api/fs/upload/init", json=body, headers=headers)


def _piece(client, headers, uid, idx, data, sha=None):
    h = dict(headers)
    if sha is not None:
        h["X-Chunk-SHA256"] = sha
    return client.post(f"/api/fs/upload/chunk?upload_id={uid}&chunk_index={idx}", content=data, headers=h)


def _login(client, username, role_id="user", password="GoodPass123!"):
    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_an_upload_carries_on_after_a_restart(client, auth_headers, updir, monkeypatch):
    data = b"A" * 10 + b"B" * 10 + b"C" * 5
    r = _init(client, auth_headers, updir, "film.bin", data, total_chunks=3, chunk_size=10, fingerprint=_fp(data))
    assert r.status_code == 200, r.text
    uid = r.json()["upload_id"]
    assert r.json()["chunk_size"] == 10 and r.json()["total_chunks"] == 3
    assert _piece(client, auth_headers, uid, 0, data[:10]).status_code == 200

    # the process restarts: nothing in memory is left, the database is
    monkeypatch.setattr(uploads, "_holds_back", [False])
    user_spaces._held.clear()
    st = client.get(f"/api/fs/upload/{uid}", headers=auth_headers)
    assert st.status_code == 200
    assert st.json()["received"] == [0] and st.json()["bytes"] == 10 and st.json()["total_chunks"] == 3
    assert st.json()["expires_at"] > time.time() + 71 * 3600
    assert user_spaces._held.get("admin", {}).get(uid) == len(data)  # the hold is back

    sha1 = hashlib.sha256(data[10:20]).hexdigest()
    assert _piece(client, auth_headers, uid, 1, data[10:20], sha=sha1).json()["sha256"] == sha1
    assert _piece(client, auth_headers, uid, 2, data[20:]).status_code == 200
    done = client.post(
        "/api/fs/upload/complete",
        json={"upload_id": uid, "expected_sha256": hashlib.sha256(data).hexdigest()},
        headers=auth_headers,
    )
    assert done.status_code == 200, done.text
    with open(os.path.join(updir, "film.bin"), "rb") as f:
        assert f.read() == data
    assert upload_sessions.get(uid) is None and uid not in user_spaces._held.get("admin", {})
    assert not any(n.startswith(".kiboto_") for n in os.listdir(updir))


def test_a_damaged_piece_is_refused_and_sent_again(client, auth_headers, updir):
    data = b"hello world"
    uid = _init(client, auth_headers, updir, "a.txt", data).json()["upload_id"]
    bad = _piece(client, auth_headers, uid, 0, data, sha="0" * 64)
    assert bad.status_code == 422 and bad.json()["error"] == "chunk_checksum"
    assert client.get(f"/api/fs/upload/{uid}", headers=auth_headers).json()["received"] == []
    assert _piece(client, auth_headers, uid, 0, b"x" * len(data)).status_code == 200
    assert _piece(client, auth_headers, uid, 0, data, sha=hashlib.sha256(data).hexdigest()).status_code == 200
    s = upload_sessions.get(uid)
    assert s["chunk_sha256"][0] == hashlib.sha256(data).hexdigest()  # the piece sent again replaced the first
    assert client.post("/api/fs/upload/complete", json={"upload_id": uid}, headers=auth_headers).status_code == 200
    with open(os.path.join(updir, "a.txt"), "rb") as f:
        assert f.read() == data


def test_a_repicked_file_finds_its_upload_and_only_the_owner_sees_it(client, auth_headers, updir):
    data = os.urandom(3 * 1024 * 1024)
    fp = _fp(data)
    uid = _init(client, auth_headers, updir, "IMG_1.HEIC", data, total_chunks=3, fingerprint=fp).json()["upload_id"]
    assert _piece(client, auth_headers, uid, 1, data[1024 * 1024 : 2 * 1024 * 1024]).status_code == 200
    ask = {"dir": updir, "filename": "IMG_1.HEIC", "size": len(data), "fingerprint": fp}
    found = client.post("/api/fs/upload/find", json=ask, headers=auth_headers).json()
    assert found["upload_id"] == uid and found["received"] == [1]
    assert found["on_conflict"] == "keep_both" and not found["sort_by_date"]
    other = client.post("/api/fs/upload/find", json={**ask, "fingerprint": "f1:other-file"}, headers=auth_headers)
    assert other.json() == {"upload_id": None}

    someone = _login(client, "resume_user_" + secrets.token_hex(2))
    assert client.post("/api/fs/upload/find", json=ask, headers=someone).json() == {"upload_id": None}
    assert client.get(f"/api/fs/upload/{uid}", headers=someone).status_code == 404
    assert client.delete(f"/api/fs/upload/{uid}", headers=someone).status_code == 403
    assert _piece(client, someone, uid, 0, b"x").status_code == 403


def test_cancel_removes_the_pieces_and_lets_go_of_the_quota(client, auth_headers, updir):
    data = b"z" * 20
    uid = _init(client, auth_headers, updir, "gone.bin", data, total_chunks=2).json()["upload_id"]
    assert _piece(client, auth_headers, uid, 0, data[:10]).status_code == 200
    user_spaces.keep_hold("admin", uid, len(data))
    assert uid in upload_staging._load()
    r = client.delete(f"/api/fs/upload/{uid}", headers=auth_headers)
    assert r.status_code == 200 and r.json()["cancelled"] == uid
    assert upload_sessions.get(uid) is None and uid not in user_spaces._held.get("admin", {})
    assert uid not in upload_staging._load()
    assert not any(n.startswith(".kiboto_") for n in os.listdir(updir))
    assert client.get(f"/api/fs/upload/{uid}", headers=auth_headers).status_code == 404


def test_a_file_already_there_is_not_sent_again(client, auth_headers, updir):
    data = b"photo bytes" * 1000
    with open(os.path.join(updir, "IMG_2.JPG"), "wb") as f:
        f.write(data)
    r = _init(client, auth_headers, updir, "IMG_2.JPG", data, fingerprint=_fp(data), on_conflict="ask")
    assert r.status_code == 200 and r.json()["status"] == "already_there"
    assert r.json()["path"].endswith("IMG_2.JPG")
    other = data[:-1] + b"!"
    r = _init(client, auth_headers, updir, "IMG_2.JPG", other, fingerprint=_fp(other), on_conflict="ask")
    assert r.status_code == 409 and r.json()["error"] == "name_taken"  # same name, other photo: asked


def test_the_fingerprint_matches_the_pages(tmp_path):
    big = os.urandom(2 * 1024 * 1024 + 17)
    p = tmp_path / "big.bin"
    p.write_bytes(big)
    assert uploads.file_fingerprint(str(p)) == _fp(big)
    small = tmp_path / "small.bin"
    small.write_bytes(b"abc")
    assert uploads.file_fingerprint(str(small)) == _fp(b"abc")


def test_photos_land_in_year_and_month_folders_when_asked(client, auth_headers, updir):
    data = b"not a real photo"
    when_ms = time.mktime((2024, 7, 14, 12, 0, 0, 0, 0, -1)) * 1000
    r = _init(
        client, auth_headers, updir, "IMG_3.JPG", data, sort_by_date=True, last_modified=when_ms, on_conflict="ask"
    )
    uid = r.json()["upload_id"]
    assert upload_sessions.get(uid)["on_conflict"] == "keep_both"  # its folder is known only at the end
    assert _piece(client, auth_headers, uid, 0, data).status_code == 200
    done = client.post("/api/fs/upload/complete", json={"upload_id": uid}, headers=auth_headers)
    assert done.status_code == 200, done.text
    assert done.json()["path"] == os.path.join(os.path.realpath(updir), "2024", "07", "IMG_3.JPG")


def test_the_date_taken_comes_from_the_photo_first(tmp_path, monkeypatch):
    from backend.services import photo_import

    photo = tmp_path / "IMG.JPG"
    photo.write_bytes(b"jpeg")
    monkeypatch.setattr(photo_import, "exif_taken", lambda head: time.mktime((2020, 2, 3, 4, 5, 6, 0, 0, -1)))
    assert uploads._dated_folder(str(tmp_path), str(photo), "IMG.JPG", None).endswith(os.path.join("2020", "02"))
    clip = tmp_path / "clip.mov"
    clip.write_bytes(b"mov")
    assert uploads._dated_folder(str(tmp_path), str(clip), "clip.mov", None).startswith(str(tmp_path))


def test_per_person_limits(monkeypatch):
    monkeypatch.setattr(upload_sessions, "open_for", lambda owner: (20, 0))
    with pytest.raises(Exception) as e:
        uploads._per_person_limits("someone", 1)
    assert getattr(e.value, "error", "") == "too_many_uploads"
    monkeypatch.setattr(upload_sessions, "open_for", lambda owner: (1, upload_sessions.MAX_STAGED))
    with pytest.raises(Exception) as e:
        uploads._per_person_limits("someone", 1)
    assert getattr(e.value, "error", "") == "too_much_staged"
    monkeypatch.setattr(upload_sessions, "open_for", lambda owner: (1, 0))
    uploads._per_person_limits("someone", 1)


def test_names_in_an_encrypted_folder_stay_inside_it(updir, monkeypatch):
    from backend import fsutil

    monkeypatch.setattr(fsutil, "ENCRYPTED_ROOT", os.path.realpath(os.path.dirname(updir)))
    assert uploads._hidden_names(updir) is True
    stage = os.path.join(updir, ".kiboto_staging_x")
    os.makedirs(stage)
    upload_sessions.create(
        {
            "upload_id": "hidden-1",
            "owner": "admin",
            "dest_dir": updir,
            "filename": "Tax return 2025.pdf",
            "hidden_name": True,
            "total_size": 3,
            "chunk_size": 3,
            "total_chunks": 1,
            "fingerprint": "f1:abc",
            "staging_dir": stage,
            "temp_path": os.path.join(updir, ".kiboto_tmp_x"),
        }
    )
    with open(upload_sessions.db_path(), "rb") as f:
        assert b"Tax return" not in f.read()
    assert upload_sessions.get("hidden-1")["filename"] == "Tax return 2025.pdf"
    assert upload_sessions.get("hidden-1", with_name=False)["filename"] is None
    found = upload_sessions.find("admin", [updir], "Tax return 2025.pdf", 3, "f1:abc")
    assert found and found["upload_id"] == "hidden-1"
    upload_sessions.drop("hidden-1")


def test_the_sweep_keeps_live_uploads_and_drops_old_ones(updir, monkeypatch):
    monkeypatch.setattr(upload_staging, "_asleep", lambda p: False)
    stage = os.path.join(updir, ".kiboto_staging_live")
    os.makedirs(stage)
    session = {
        "upload_id": "live-1",
        "owner": "admin",
        "dest_dir": updir,
        "filename": "a.bin",
        "total_size": 7,
        "chunk_size": 7,
        "total_chunks": 1,
        "staging_dir": stage,
        "temp_path": os.path.join(updir, ".kiboto_tmp_live"),
    }
    now = upload_staging.PROCESS_START + 100
    upload_sessions.create(session, now=upload_staging.PROCESS_START - 3600)  # from before a restart
    upload_staging.note("live-1", [stage], now=upload_staging.PROCESS_START - 3600)
    user_spaces.keep_hold("admin", "live-1", 7)
    assert "live-1" not in upload_staging.sweep(now=now, force=True)  # it may still carry on
    assert os.path.isdir(stage)
    later = upload_staging.PROCESS_START - 3600 + upload_staging.TTL_S + 1
    assert "live-1" in upload_staging.sweep(now=later, force=True)
    assert not os.path.exists(stage) and upload_sessions.get("live-1") is None
    assert "live-1" not in user_spaces._held.get("admin", {})


def test_the_sweep_carries_on_when_the_database_cant_be_read(monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("disk gone")

    monkeypatch.setattr(upload_sessions, "touched_at", broken)
    monkeypatch.setattr(upload_sessions, "get", broken)
    assert upload_staging._touched("x") is None
    upload_staging._forget_session("x")  # logged, not raised


def test_the_phone_uploads_folder_is_made_in_the_home(client):
    who = "phone_" + secrets.token_hex(2)
    headers = _login(client, who)
    r = client.get("/api/fs/phone-uploads", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Phone uploads" and os.path.isdir(r.json()["path"])
    assert os.path.basename(os.path.dirname(r.json()["path"])).lower() == who


def test_expired_uploads_on_a_sleeping_disk_wait_for_the_sweep(updir, monkeypatch):
    monkeypatch.setattr(uploads, "_asleep", lambda folder: True)
    stage = os.path.join(updir, ".kiboto_staging_sleep")
    os.makedirs(stage)
    upload_sessions.create(
        {
            "upload_id": "sleep-1",
            "owner": "admin",
            "dest_dir": updir,
            "filename": "a.bin",
            "total_size": 1,
            "chunk_size": 1,
            "total_chunks": 1,
            "staging_dir": stage,
            "temp_path": os.path.join(updir, ".kiboto_tmp_sleep"),
        },
        now=0,
    )
    upload_staging.note("sleep-1", [stage], now=0)
    import asyncio

    asyncio.run(uploads._expire_uploads())
    assert upload_sessions.get("sleep-1") is None and os.path.isdir(stage)  # forgotten, the disk not woken
    assert "sleep-1" in upload_staging._load()  # the sweep removes it once the disk is awake
    upload_staging.forget("sleep-1")


class _Sending:
    """A request sending one piece in parts, handing over to the other request between parts."""

    def __init__(self, parts):
        self.parts, self.headers = parts, {}

    async def stream(self):
        import asyncio

        for part in self.parts:
            yield part
            await asyncio.sleep(0)


def test_the_same_piece_sent_twice_at_once_never_mixes(tmp_path):
    """FM-5: two requests for one piece (a second tab, a retry a proxy still feeds) each write their
    own part file; the piece that lands is one of them whole, never both interleaved."""
    import asyncio

    chunk = str(tmp_path / "chunk_000000")
    a, b = [b"a" * 1000] * 8, [b"b" * 1000] * 8

    async def both():
        return await asyncio.gather(
            uploads._receive_piece(_Sending(a), chunk, 10**6), uploads._receive_piece(_Sending(b), chunk, 10**6)
        )

    got = asyncio.run(both())
    assert got == [(8000, hashlib.sha256(b"".join(a)).hexdigest()), (8000, hashlib.sha256(b"".join(b)).hexdigest())]
    with open(chunk, "rb") as f:
        assert f.read() in (b"".join(a), b"".join(b))
    assert os.listdir(tmp_path) == ["chunk_000000"]  # no part file left behind


def test_a_piece_that_changed_after_it_arrived_is_asked_for_again(client, auth_headers, updir):
    """FM-5: at the end each piece is checked against the fingerprint recorded when it arrived."""
    data = b"A" * 10 + b"B" * 10
    uid = _init(client, auth_headers, updir, "mixed.bin", data, total_chunks=2, chunk_size=10).json()["upload_id"]
    assert _piece(client, auth_headers, uid, 0, data[:10]).status_code == 200
    assert _piece(client, auth_headers, uid, 1, data[10:]).status_code == 200
    staging = upload_sessions.get(uid)["staging_dir"]
    with open(os.path.join(staging, "chunk_000001"), "wb") as f:
        f.write(b"X" * 10)  # what a mixed write would leave
    done = client.post("/api/fs/upload/complete", json={"upload_id": uid}, headers=auth_headers)
    assert done.status_code == 409 and done.json()["error"] == "chunk_changed"
    assert client.get(f"/api/fs/upload/{uid}", headers=auth_headers).json()["received"] == [0]
    assert not os.path.exists(os.path.join(updir, "mixed.bin"))
    assert _piece(client, auth_headers, uid, 1, data[10:]).status_code == 200
    assert client.post("/api/fs/upload/complete", json={"upload_id": uid}, headers=auth_headers).status_code == 200
    with open(os.path.join(updir, "mixed.bin"), "rb") as f:
        assert f.read() == data
