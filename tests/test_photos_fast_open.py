"""Fast-open snapshot reuse and invalidation tests for Photos backend."""

from __future__ import annotations

import gzip
from concurrent.futures import ThreadPoolExecutor

import pytest
from PIL import Image

from backend.auth import AuthenticatedPrincipal
from backend.services import (
    photo_faces,
    photo_index,
    photo_library,
    photo_place,
    photo_rule_store,
    photo_settings,
    rag_standby,
    sleep_wait,
)
from backend.services.rag_engine import RagSearchEngine


def _photo(path, taken="2024:05:10 12:00:00", gps=True, color=(20, 140, 200), size=(64, 48), make="Pixel", model="8"):
    img = Image.new("RGB", size, color)
    exif = Image.Exif()
    if make:
        exif[0x010F], exif[0x0110] = make, model
    if taken:
        exif[0x0132] = taken
        exif.get_ifd(0x8769)[0x9003] = taken
    if gps:
        g = exif.get_ifd(0x8825)
        g[1], g[2], g[3], g[4] = "N", (41.0, 54.0, 7.2), "E", (12.0, 29.0, 0.0)
    img.save(path, "JPEG", exif=exif, quality=95)
    return str(path)


@pytest.fixture
def places(tmp_path):
    p = tmp_path / "places.tsv.gz"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        fh.write("Rome\tLazio\tItaly\t41.89193\t12.51133\n")
    photo_place.use_places(str(p))
    yield
    photo_place.use_places(None)


@pytest.fixture
def lib(tmp_path, monkeypatch, places, search_as_system):
    root = tmp_path / "photos"
    root.mkdir(parents=True)
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: False)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: False)
    _photo(root / "IMG_20240510_BURST20240510120000000_COVER.jpg", taken="2024:05:10 12:00:00")
    _photo(root / "IMG_20240510_BURST20240510120000000.jpg", taken="2024:05:10 12:00:01")
    _photo(root / "beach.jpg", taken="2023:07:15 10:00:00", gps=False, make="")
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    photo_library.forget_snapshots()
    yield engine, root
    photo_library.forget_snapshots()
    engine.close()


def _person(name="sam", role="admin", scopes=("*",)):
    return AuthenticatedPrincipal({"username": name, "role_id": role, "scopes": list(scopes)})


def test_overview_and_months_reuse_snapshot_while_timeline_zero_stays_fresh(lib, monkeypatch):
    engine, root = lib
    sam = _person("sam")
    reads = []
    real_mine = photo_library.mine
    monkeypatch.setattr(
        photo_library, "mine", lambda p, *a, **k: reads.append(k.get("extra", "")) or real_mine(p, *a, **k)
    )

    ov1 = photo_library.overview(sam)
    assert ov1 == {"index": True, "photos": 3}
    assert len(reads) == 1

    # Second overview() and months() (both newest & oldest) reuse the same snapshot
    ov2 = photo_library.overview(sam)
    assert ov2 == ov1
    assert len(reads) == 1

    m1 = photo_library.months(sam)
    assert m1["total"] == 3
    assert [m["month"] for m in m1["months"]] == ["2024-05", "2023-07"]
    assert m1["months"][0]["places"] == ["Rome"]
    assert len(reads) == 1

    # Mutating returned copy must not corrupt cached snapshot months
    m1["months"][0]["count"] = 999
    m2 = photo_library.months(sam)
    assert m2["months"][0]["count"] == 2
    assert len(reads) == 1

    # Oldest order also reuses snapshot without scanning SQLite again
    m_old = photo_library.months(sam, oldest=True)
    assert [m["month"] for m in m_old["months"]] == ["2023-07", "2024-05"]
    assert len(reads) == 1

    # timeline(offset=0) MUST still perform a fresh read (fresh=int(offset) <= 0)
    tl0 = photo_library.timeline(sam, 0, 2)
    assert tl0["total"] == 3
    assert len(reads) == 2

    # Subsequent timeline(offset=2) and months() reuse that fresh snapshot
    tl1 = photo_library.timeline(sam, 2, 10)
    assert tl1["total"] == 3
    assert photo_library.months(sam)["total"] == 3
    assert len(reads) == 2

    # Adding a new photo bumps index version and invalidates overview + months automatically
    _photo(root / "new.jpg", taken="2025:01:02 09:00:00", gps=False)
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    assert photo_library.overview(sam)["photos"] == 4
    assert len(reads) == 3
    assert photo_library.months(sam)["total"] == 4
    assert len(reads) == 3


def test_months_cache_keys_and_route_mutations_invalidate_snapshots(client, auth_headers, lib, monkeypatch):
    _engine, root = lib
    sam = _person("sam")

    # Warm snapshot
    assert photo_library.overview(sam)["photos"] == 3
    assert photo_library.months(sam)["total"] == 3

    # Changing bursts pref directly updates months() via cache key (oldest, hidden, bursts_on)
    photo_settings.save_prefs("sam", {"bursts": True})
    m_bursts = photo_library.months(sam)
    assert m_bursts["total"] == 2  # IMG_0 + IMG_1 stacked as a burst

    # Changing hidden rules directly updates months() via hidden frozenset key
    photo_settings.save_prefs("sam", {"bursts": False})
    ids = {r["canonical_path"]: int(r["file_id"]) for r in photo_library.mine(sam)}
    beach_id = ids[str(root / "beach.jpg")]
    rule = photo_rule_store.add("sam", "folder", str(root), "hide", "", 0)
    photo_rule_store.record("sam", rule["id"], [beach_id])
    assert photo_library.months(sam)["total"] == 2
    photo_rule_store.delete("sam", rule["id"])
    assert photo_library.months(sam)["total"] == 3

    # Route mutations call forget_snapshots()
    photo_library.overview(sam)
    assert photo_library._SNAPSHOTS
    r = client.put("/api/photos/settings/me", json={"square": True}, headers=auth_headers)
    assert r.status_code == 200
    assert not photo_library._SNAPSHOTS

    photo_library.overview(sam)
    assert photo_library._SNAPSHOTS
    r_rule = client.post(
        "/api/photos/rules",
        json={"when": "screenshot", "value": "", "then": "hide", "target": ""},
        headers=auth_headers,
    )
    assert r_rule.status_code == 200
    assert not photo_library._SNAPSHOTS
    rid = r_rule.json()["rules"][0]["id"]

    photo_library.overview(sam)
    assert photo_library._SNAPSHOTS
    assert client.delete(f"/api/photos/rules/{rid}", headers=auth_headers).status_code == 200
    assert not photo_library._SNAPSHOTS

    photo_library.overview(sam)
    assert photo_library._SNAPSHOTS
    assert (
        client.post(
            "/api/photos/look-alikes/hide", json={"id": "0" * 16, "hidden": True}, headers=auth_headers
        ).status_code
        == 200
    )
    assert not photo_library._SNAPSHOTS

    photo_library.overview(sam)
    sam_who = photo_library._who(sam)
    assert sam_who in photo_library._SNAPSHOTS
    assert client.put("/api/photos/settings/household", json={"raw": True}, headers=auth_headers).status_code == 200
    assert sam_who not in photo_library._SNAPSHOTS

    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_library.overview(sam)
    assert photo_library._SNAPSHOTS
    assert client.put("/api/photos/faces", json={"enabled": False}, headers=auth_headers).status_code == 200
    assert not photo_library._SNAPSHOTS


def test_parallel_overview_and_months_share_single_build_and_stay_quiet(client, auth_headers, lib, monkeypatch):
    _engine, _root = lib
    sam = _person("sam")
    reads = []
    real_mine = photo_library.mine
    monkeypatch.setattr(photo_library, "mine", lambda p, *a, **k: reads.append(1) or real_mine(p, *a, **k))

    # Even under concurrent overview + months, _SNAP_BUILD ensures at most 1 SQLite scan
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_ov = pool.submit(photo_library.overview, sam)
        f_mo = pool.submit(photo_library.months, sam)
        ov = f_ov.result()
        mo = f_mo.result()
    assert ov == {"index": True, "photos": 3}
    assert mo["total"] == 3
    assert len(reads) == 1

    # Endpoints return matching counts with sleeping disks untouched
    r_ov = client.get("/api/photos/overview", headers=auth_headers)
    r_mo = client.get("/api/photos/timeline/months", headers=auth_headers)
    assert r_ov.status_code == 200 and r_ov.json()["photos"] == 3
    assert r_mo.status_code == 200 and r_mo.json()["total"] == 3


def test_concurrent_left_out_bursts_cache_synchronized_under_snap_lock(lib, monkeypatch):
    _engine, _root = lib
    sam = _person("sam")
    photo_settings.save_prefs("sam", {"bursts": True})
    try:
        # Warm snapshot first so concurrent threads race on snap["bursts"] population
        snap = photo_library._snapshot(sam, fresh=True)
        assert snap is not None and "bursts" not in snap

        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(photo_library._left_out, sam, snap) for _ in range(12)]
            results = [f.result() for f in futs]

        first_drop, first_covers = results[0]
        assert len(first_drop) == 1  # second burst shot stacked behind cover
        assert len(first_covers) == 1
        for drop, covers in results[1:]:
            assert drop == first_drop
            assert covers == first_covers
        with photo_library._SNAP_LOCK:
            assert "bursts" in snap
    finally:
        photo_settings.save_prefs("sam", {"bursts": False})
