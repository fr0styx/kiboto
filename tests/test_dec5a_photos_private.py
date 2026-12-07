"""Kib's index shows an administrator no photo, place, tag or thumbnail from another person's private
folder until that folder is open in their session (FM-25a); work Kiboto does itself reads all."""

import datetime
import os
import shutil

import pytest
from PIL import Image

from backend import config
from backend.auth import AuthenticatedPrincipal
from backend.services import photo_index, photo_library, private_pass, rag_standby, sleep_wait
from backend.services.rag_engine import RagSearchEngine
from backend.services.rag_engine_search import SYSTEM_PRINCIPAL, RagSearchMixin


def _photo(path, taken):
    img = Image.new("RGB", (64, 48), (200, 120, 40))
    exif = Image.Exif()
    exif[0x0132] = taken
    exif.get_ifd(0x8769)[0x9003] = taken
    img.save(path, "JPEG", exif=exif, quality=95)


@pytest.fixture
def index(tmp_path, monkeypatch):
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **_kw: False)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **_kw: False)
    root = os.path.realpath(os.path.join(config.POOL_PATH, "pp_photos"))
    shutil.rmtree(root, ignore_errors=True)
    homes = os.path.realpath(os.path.join(config.POOL_PATH, "homes"))
    ann, own, shared = (os.path.join(homes, "pp_ann"), os.path.join(homes, "admin"), os.path.join(root, "family"))
    for d in (ann, own, shared):
        shutil.rmtree(d, ignore_errors=True)  # the run shares the pool: start from only these photos
        os.makedirs(d)
    _photo(os.path.join(ann, "diary.jpg"), "2020:06:01 09:00:00")
    _photo(os.path.join(own, "mine.jpg"), "2021:06:01 09:00:00")
    _photo(os.path.join(shared, "beach.jpg"), "2022:06:01 09:00:00")
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    for d in (ann, own, shared):
        engine.index_directory(d, respect_standby=False, max_files=0)
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    yield engine, os.path.join(ann, "diary.jpg")
    engine.close()
    shutil.rmtree(root, ignore_errors=True)
    for d in (ann, own):
        shutil.rmtree(d, ignore_errors=True)


def _admin(**extra):
    return AuthenticatedPrincipal(
        {"username": "admin", "role_id": "superadmin", "scopes": ["*"], "user_id": "1", "created_at": 1000.5, **extra}
    )


def _names(answer):
    return sorted(os.path.basename(i["path"]) for d in answer["days"] for i in d["items"])


def _file_id(engine, path):
    conn = engine._get_conn(readonly=True)
    try:
        return conn.execute("SELECT file_id FROM indexed_files WHERE canonical_path = ?", (path,)).fetchone()[0]
    finally:
        conn.close()


def test_an_administrator_sees_another_persons_photos_only_with_the_pass(index):
    engine, diary = index
    admin = _admin()
    assert _names(photo_library.timeline(admin)) == ["beach.jpg", "mine.jpg"]  # their own folder stays theirs
    otd = photo_library.on_this_day(admin, datetime.date(2024, 6, 1))
    assert [y["year"] for y in otd["years"]] == [2022, 2021]
    assert sorted(y["value"] for y in engine.photo_facets(admin)["years"]) == ["2021", "2022"]  # no later check here
    with pytest.raises(PermissionError):
        engine.get_thumbnail(_file_id(engine, diary), principal=admin)

    private_pass.grant(admin, "pp_ann")
    assert _names(photo_library.timeline(admin)) == ["beach.jpg", "diary.jpg", "mine.jpg"]
    assert engine.get_thumbnail(_file_id(engine, diary), principal=admin)[0]
    assert sorted(y["value"] for y in engine.photo_facets(admin)["years"]) == ["2020", "2021", "2022"]
    other_session = _admin(created_at=2000.5)  # the pass is for that one browser session
    assert "diary.jpg" not in _names(photo_library.timeline(other_session))


def test_the_index_clause_for_administrators_tokens_and_kiboto_itself(index):
    engine, _diary = index
    conn = engine._get_conn(readonly=True)

    def seen(principal):
        sql, params = RagSearchMixin._build_rbac_clause(principal, "f")
        rows = conn.execute(f"SELECT canonical_path FROM indexed_files f WHERE {sql}", params).fetchall()
        return sorted(os.path.basename(r[0]) for r in rows)

    try:
        assert seen(SYSTEM_PRINCIPAL) == ["beach.jpg", "diary.jpg", "mine.jpg"]
        assert seen(AuthenticatedPrincipal({"username": "admin", "role_id": "superadmin", "scopes": ["*"]})) == [
            "beach.jpg",
            "diary.jpg",
            "mine.jpg",
        ]  # made in code, not from a request
        token = _admin(is_api_token=True, created_at=None)
        private_pass.grant(_admin(), "pp_ann")
        assert seen(token) == ["beach.jpg", "mine.jpg"]  # a token never opens another person's folder
        assert seen(_admin(username="nobody-here")) == ["beach.jpg", "diary.jpg"]
    finally:
        conn.close()


def test_tvs_never_get_private_folders_over_dlna():
    from backend.services import dlna, dlna_content

    homes = os.path.join(config.POOL_PATH, "homes")
    os.makedirs(os.path.join(homes, "pp_ann"), exist_ok=True)
    assert dlna_content.left_out(os.path.join(homes, "pp_ann", "film.mp4"))
    assert dlna_content.left_out(homes)
    assert not dlna_content.left_out(os.path.join(config.POOL_PATH, "films", "film.mp4"))
    with pytest.raises(ValueError):  # DLNA has no sign-in: no folder of a person's can be picked
        dlna.checked_folders([os.path.join(homes, "pp_ann")])
