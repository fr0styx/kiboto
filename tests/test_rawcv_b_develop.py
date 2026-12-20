"""RAW photos developed on this NAS with LibRaw's dcraw_emu (rawcv-b batch 3). No test starts LibRaw:
each fakes the process where raw_develop starts it (RUNNER, or run_bounded for the command line)."""

import io
import os
import shutil
import threading
from pathlib import Path

import pytest
from PIL import Image

from backend.services import install_defaults, photo_settings, photo_xmp, raw_develop, raw_look
from tests import photo_samples as ps


def _nef(path, orientation=1, preview=(96, 64)):
    big = ps.jpeg(*preview, color=(30, 160, 60))
    with open(path, "wb") as f:
        f.write(ps.nef(big, None, orientation=orientation))
    return str(path)


class FakeLibRaw:
    """Stands in for dcraw_emu: writes a PPM beside the copy it was given, as dcraw_emu names it
    (the input's name with .ppm added), or ends with `code`."""

    def __init__(self, size=(60, 40), code=0, color=(180, 90, 40)):
        self.size, self.code, self.color = size, code, color
        self.calls = []

    def __call__(self, cmd, work):
        src = cmd[-1]
        self.calls.append({"cmd": cmd, "work": work, "copy": Path(src).read_bytes(), "listing": os.listdir(work)})
        if self.code == 0:
            Image.new("RGB", self.size, self.color).save(src + ".ppm", format="PPM")
        return self.code


@pytest.fixture
def here(tmp_path, monkeypatch):
    """LibRaw is here, the household develops RAW photos, the cache is in this test's folder."""
    monkeypatch.setattr(photo_settings, "_house_file", lambda: str(tmp_path / "photo_household.json"))
    photo_settings.save_household({"develop": True})
    monkeypatch.setattr(raw_develop, "program", lambda: "/usr/bin/dcraw_emu")
    monkeypatch.setattr(raw_develop, "cache_dir", lambda: str(tmp_path / "cache" / "raw"))
    monkeypatch.setattr(raw_develop.shutil, "which", lambda name: f"/usr/bin/{name}")
    fake = FakeLibRaw()
    monkeypatch.setattr(raw_develop, "RUNNER", fake)
    folder = tmp_path / "share"
    folder.mkdir()
    return fake, folder


# ---------- the command ----------


def test_the_command_is_libraw_at_idle_priority_with_a_memory_cap_and_no_shell(here):
    cmd = raw_develop.argv("/k/work/in.nef", "shot")
    assert cmd[:6] == ["/usr/bin/ionice", "-c", "3", "/usr/bin/nice", "-n", "19"]
    assert cmd[6:9] == ["/usr/bin/prlimit", f"--as={raw_develop.ADDRESS_SPACE}", "--"]
    # camera white balance, the camera's colour matrix, sRGB, highlights blended back, AHD, no turn
    assert cmd[9:] == ["/usr/bin/dcraw_emu", "-w", "+M", "-o", "1", "-H", "2", "-q", "3", "-t", "0", "/k/work/in.nef"]
    assert raw_develop.argv("/k/work/in.nef", "auto")[10] == "-a"
    assert "-w" not in raw_develop.argv("/k/work/in.nef", "day")
    assert raw_develop.argv("-rf.nef", "shot") == [] and raw_develop.argv("/a.nef", "other") == []


def test_without_libraw_nothing_is_developed(here, monkeypatch):
    monkeypatch.setattr(raw_develop, "program", lambda: "")
    assert raw_develop.argv("/a.nef", "shot") == [] and not raw_develop.enabled()
    with pytest.raises(raw_develop.NotDeveloped) as e:
        raw_develop.develop(_nef(here[1] / "A.NEF"))
    assert e.value.code == "off" and not here[0].calls


def test_it_runs_as_nobody_when_the_web_process_is_root(tmp_path, monkeypatch):
    seen = {}

    def bounded(cmd, **kw):
        seen.update(kw, cmd=cmd)
        return type("Done", (), {"returncode": 0, "stderr": b""})()

    monkeypatch.setattr(raw_develop, "run_bounded", bounded)
    monkeypatch.setattr(raw_develop.os, "geteuid", lambda: 0)
    owners = []
    monkeypatch.setattr(raw_develop.os, "chown", lambda p, u, g: owners.append((os.path.basename(p), u, g)))
    (tmp_path / "in.nef").write_bytes(b"x")
    assert raw_develop.run(["/usr/bin/dcraw_emu", str(tmp_path / "in.nef")], str(tmp_path)) == 0
    uid, gid = raw_develop._nobody()
    assert seen["user"] == uid and seen["group"] == gid and seen["extra_groups"] == []
    assert seen["timeout"] == raw_develop.TIMEOUT_S == 60.0 and seen["cwd"] == str(tmp_path)
    assert set(seen["env"]) == {"PATH", "LANG", "OMP_NUM_THREADS"}  # none of Kiboto's own settings
    assert {(name, uid, gid) for name in (tmp_path.name, "in.nef")} == set(owners)
    monkeypatch.setattr(raw_develop.os, "geteuid", lambda: 1000)
    seen.clear()
    raw_develop.run(["/usr/bin/dcraw_emu", str(tmp_path / "in.nef")], str(tmp_path))
    assert "user" not in seen  # Kiboto's own user already (Kiboto OS)


def test_what_libraw_says_when_it_fails_is_logged_not_raised(tmp_path, monkeypatch):
    done = type("Done", (), {"returncode": 2, "stderr": b"Cannot open in.nef: Unsupported file format\n"})()
    monkeypatch.setattr(raw_develop, "run_bounded", lambda cmd, **kw: done)
    assert raw_develop.run(["/usr/bin/dcraw_emu", "/x"], str(tmp_path)) == 2


# ---------- developing and the cache ----------


def test_a_raw_file_is_developed_once_from_a_copy_and_kept_in_kibotos_own_folder(here):
    fake, folder = here
    photo = _nef(folder / "DSC_1.NEF")
    before = ps.read(photo)
    hit = raw_develop.develop(photo)
    assert hit.startswith(raw_develop.cache_dir()) and hit.endswith(".jpg")
    call = fake.calls[0]
    assert call["copy"] == before and call["listing"] == ["in.nef"]  # LibRaw sees a copy, nothing else
    assert not os.path.exists(call["work"])  # its folder goes when it is done
    assert sorted(os.listdir(folder)) == ["DSC_1.NEF"] and ps.read(photo) == before  # nothing beside the photo
    with Image.open(hit) as img:
        assert img.format == "JPEG" and img.size == (60, 40)
    assert raw_develop.develop(photo) == hit and len(fake.calls) == 1  # kept: not developed again
    assert raw_develop.cached(photo) == hit and raw_develop.cached(photo, "auto") is None
    os.utime(photo, ns=(1, 1))  # a changed file is developed again
    assert raw_develop.develop(photo) != hit and len(fake.calls) == 2


def test_a_broken_file_is_refused_cleanly_and_not_tried_again(here):
    fake, folder = here
    fake.code = 2  # dcraw_emu: "Cannot open ...", nothing written
    photo = _nef(folder / "BROKEN.NEF")
    for _ in range(2):
        with pytest.raises(raw_develop.NotDeveloped) as e:
            raw_develop.develop(photo)
        assert e.value.code == "failed"
    assert len(fake.calls) == 1  # noted: a look later does not start LibRaw again


def test_a_file_that_holds_libraw_too_long_is_stopped_and_noted(here):
    fake, folder = here
    fake.code = raw_develop.TIMED_OUT  # run_bounded's answer once TIMEOUT_S ran out
    photo = _nef(folder / "SLOW.NEF")
    with pytest.raises(raw_develop.NotDeveloped) as e:
        raw_develop.develop(photo)
    assert e.value.code == "failed" and "60 s" in e.value.detail
    with pytest.raises(raw_develop.NotDeveloped):
        raw_develop.develop(photo)
    assert len(fake.calls) == 1


def test_a_picture_libraw_wrote_that_cant_be_read_is_refused(here, monkeypatch):
    fake, folder = here

    def garbage(cmd, work):
        Path(cmd[-1] + ".ppm").write_bytes(b"P6 not a picture")
        return 0

    monkeypatch.setattr(raw_develop, "RUNNER", garbage)
    with pytest.raises(raw_develop.NotDeveloped) as e:
        raw_develop.develop(_nef(folder / "ODD.NEF"))
    assert e.value.code == "failed"


def test_a_photo_past_the_memory_cap_is_refused_before_libraw_starts(here, monkeypatch):
    fake, folder = here
    photo = _nef(folder / "BIG.NEF")  # its sensor: 6000 x 4000
    assert raw_develop.need_bytes(photo, os.stat(photo)) == 6000 * 4000 * raw_develop.BYTES_PER_PIXEL
    monkeypatch.setattr(raw_develop, "MEMORY_CAP", 6000 * 4000 * raw_develop.BYTES_PER_PIXEL - 1)
    with pytest.raises(raw_develop.NotDeveloped) as e:
        raw_develop.develop(photo)
    assert e.value.code == "too_large" and not fake.calls
    monkeypatch.setattr(raw_develop, "MAX_FILE_BYTES", 10)
    monkeypatch.setattr(raw_develop, "MEMORY_CAP", 1 << 40)
    with pytest.raises(raw_develop.NotDeveloped):
        raw_develop.develop(photo)
    assert not fake.calls


def test_a_file_without_sizes_is_judged_by_its_bytes(here):
    odd = here[1] / "X.MRW"
    odd.write_bytes(b"\0" * 100)
    assert raw_develop.need_bytes(str(odd), os.stat(odd)) == 100 * raw_develop.BYTES_PER_PIXEL


def test_one_photo_is_developed_at_a_time(here):
    fake, folder = here
    photo = _nef(folder / "WAIT.NEF")
    assert raw_develop._slot.acquire()
    try:
        with pytest.raises(raw_develop.NotDeveloped) as e:
            raw_develop.develop(photo, wait=0)
        assert e.value.code == "busy" and not fake.calls
    finally:
        raw_develop._slot.release()


def test_one_that_waited_takes_the_picture_made_meanwhile(here, monkeypatch):
    fake, folder = here
    photo = _nef(folder / "SAME.NEF")
    got = []
    raw_develop._slot.acquire()
    t = threading.Thread(target=lambda: got.append(raw_develop.develop(photo, wait=5)))
    t.start()
    raw_develop._develop_now(photo, "shot", *raw_develop._paths(raw_develop._key(photo, os.stat(photo), "shot")))
    raw_develop._slot.release()
    t.join(5)
    assert got and len(fake.calls) == 1


def test_encrypted_and_cloud_folders_are_never_developed(here, monkeypatch):
    from backend import encrypted_places
    from backend.services import remote_guard

    photo = _nef(here[1] / "LOCKED.NEF")
    monkeypatch.setattr(encrypted_places, "inside_encrypted", lambda p, resolve=True: True)
    with pytest.raises(raw_develop.NotDeveloped) as e:
        raw_develop.develop(photo)
    assert e.value.code == "not_here"
    monkeypatch.setattr(encrypted_places, "inside_encrypted", lambda p, resolve=True: False)
    monkeypatch.setattr(remote_guard, "under_remotes", lambda p: True)
    assert raw_develop.left_alone(photo) and not here[0].calls


def test_the_cache_keeps_to_the_household_cap_dropping_the_oldest(here):
    fake, folder = here
    top = raw_develop.cache_dir()
    for n, age in (("old", 100), ("mid", 200), ("new", 300)):
        p = os.path.join(top, "ab", n + ".jpg")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        Path(p).write_bytes(b"x" * 1000)
        os.utime(p, (age, age))
    os.makedirs(os.path.join(top, "work", "dev-busy"))
    Path(top, "work", "dev-busy", "in.nef").write_bytes(b"y" * 5000)
    assert raw_develop.used_bytes() == 8000
    assert raw_develop.prune(10_000) == 0
    assert raw_develop.prune(2500) == 1000  # down to 80 % of the cap: the oldest one goes
    assert sorted(os.listdir(os.path.join(top, "ab"))) == ["mid.jpg", "new.jpg"]
    assert os.path.exists(os.path.join(top, "work", "dev-busy", "in.nef"))  # a decode at work stays
    photo_settings.save_household({"develop_cache_mb": 512})
    assert raw_develop.cache_limit_bytes() == 512 * 1024 * 1024


def test_a_kept_picture_used_again_is_dropped_last(here):
    photo = _nef(here[1] / "OLD.NEF")
    hit = raw_develop.develop(photo)
    os.utime(hit, (1000, 1000))
    raw_develop.develop(photo)
    assert os.stat(hit).st_mtime > 1000


# ---------- the household's switch ----------


def test_developing_is_off_on_a_new_install_and_follows_raw_on_an_older_one(tmp_path, monkeypatch):
    monkeypatch.setattr(photo_settings, "_house_file", lambda: str(tmp_path / "photo_household.json"))
    house = photo_settings.household()
    assert house["develop"] is False and house["develop_cache_mb"] == 2048
    photo_settings.develop_follows_raw()  # nothing read RAW files: stays off
    assert photo_settings.household()["develop"] is False
    (tmp_path / "photo_household.json").write_text('{"raw": true}')
    photo_settings.develop_follows_raw()
    assert photo_settings.household()["develop"] is True  # RAW files were read: developed now
    photo_settings.save_household({"develop": False})
    photo_settings.develop_follows_raw()  # written down once: an administrator's choice stays
    assert photo_settings.household()["develop"] is False
    assert "photos_develop_raw" in install_defaults.STEPS


def test_the_cache_cap_takes_only_the_offered_sizes(tmp_path, monkeypatch):
    monkeypatch.setattr(photo_settings, "_house_file", lambda: str(tmp_path / "photo_household.json"))
    for bad in (100, True, "4096", 3000):
        assert photo_settings.save_household({"develop_cache_mb": bad})["develop_cache_mb"] == 2048
    assert photo_settings.save_household({"develop_cache_mb": 8192})["develop_cache_mb"] == 8192


def test_install_defaults_run_the_step_on_an_older_install(tmp_path, monkeypatch):
    monkeypatch.setattr(photo_settings, "_house_file", lambda: str(tmp_path / "photo_household.json"))
    (tmp_path / "photo_household.json").write_text('{"raw": true}')
    install_defaults._photos_develop_raw()
    assert photo_settings.household()["develop"] is True


# ---------- pictures of it ----------


def test_the_developed_picture_follows_the_sidecar_turn(here):
    photo = _nef(here[1] / "TURN.NEF", orientation=1)
    assert raw_look.picture(photo, 0).size == (60, 40)
    photo_xmp.write_orientation(photo, 6)
    assert raw_look.picture(photo, 0).size == (40, 60)
    assert raw_look.picture(photo, 30).size == (20, 30)


def test_the_camera_turn_holds_without_a_sidecar(here):
    photo = _nef(here[1] / "CAM.NEF", orientation=8)
    assert raw_look.picture(photo, 0).size == (40, 60)


def test_kibs_index_develops_only_a_camera_whose_preview_is_too_small(here, monkeypatch):
    from backend.services import rag_engine_indexing

    fake, folder = here
    big = _nef(folder / "BIGPREVIEW.NEF", preview=(1200, 800))
    tiny = _nef(folder / "TINY.NEF", preview=(160, 120))
    assert not raw_look.preview_too_small(ps.jpeg(1200, 800)) and raw_look.preview_too_small(None)
    src = rag_engine_indexing.photo_source(big)
    with Image.open(io.BytesIO(src)) as img:
        assert img.size == (1200, 800) and not fake.calls  # the camera's own preview
    src = rag_engine_indexing.photo_source(tiny)
    with Image.open(io.BytesIO(src)) as img:
        assert img.size == (60, 40) and len(fake.calls) == 1  # developed
    photo_settings.save_household({"develop": False})
    src = rag_engine_indexing.photo_source(_nef(folder / "TINY2.NEF", preview=(160, 120)))
    with Image.open(io.BytesIO(src)) as img:
        assert img.size == (160, 120) and len(fake.calls) == 1  # the household's switch off


def test_the_index_keeps_the_preview_when_developing_fails(here):
    here[0].code = 2
    assert raw_look.for_index(_nef(here[1] / "BAD.NEF", preview=(160, 120)), ps.jpeg(160, 120)) is None


def test_screen_copies_of_the_developed_photo_are_kept_apart_from_the_previews(here):
    from backend.services import photo_screen

    photo = _nef(here[1] / "SCREEN.NEF", preview=(96, 64))
    assert photo_screen.etag(photo, 0) != photo_screen.etag(photo, 0, develop=True)
    data, mime = photo_screen.copy(photo, 0, develop=True)
    with Image.open(io.BytesIO(data)) as img:
        assert mime == "image/jpeg" and img.size == (60, 40)
    data, _mime = photo_screen.copy(photo, 0)
    with Image.open(io.BytesIO(data)) as img:
        assert img.size == (96, 64)  # the preview, as before


# ---------- the routes ----------


class TestRoutes:
    @pytest.fixture
    def folder(self, pool_tree, tmp_path, monkeypatch):
        monkeypatch.setattr(photo_settings, "_house_file", lambda: str(tmp_path / "photo_household.json"))
        monkeypatch.setattr(raw_develop, "program", lambda: "/usr/bin/dcraw_emu")
        monkeypatch.setattr(raw_develop, "cache_dir", lambda: str(tmp_path / "cache" / "raw"))
        path = os.path.realpath(os.path.join(pool_tree, "media", "photos", "rawdev"))
        os.makedirs(path, exist_ok=True)
        yield path
        shutil.rmtree(path, ignore_errors=True)

    def test_the_viewer_gets_the_developed_raw_when_the_household_develops(
        self, client, auth_headers, folder, monkeypatch
    ):
        fake = FakeLibRaw()
        monkeypatch.setattr(raw_develop, "RUNNER", fake)
        photo = _nef(os.path.join(folder, "DSC_2.NEF"))
        ask = {"path": photo, "size": "full", "developed": 1}
        off = client.get("/api/fs/image", params=ask, headers=auth_headers)
        assert off.status_code == 200 and off.headers["x-kiboto-developed"] == "0" and not fake.calls
        photo_settings.save_household({"develop": True})
        r = client.get("/api/fs/image", params=ask, headers=auth_headers)
        assert r.status_code == 200 and r.headers["x-kiboto-developed"] == "1"
        with Image.open(io.BytesIO(r.content)) as img:
            assert img.size == (60, 40)
        again = client.get("/api/fs/image", params=ask, headers={**auth_headers, "If-None-Match": r.headers["etag"]})
        assert again.status_code == 304 and len(fake.calls) == 1
        plain = client.get("/api/fs/image", params={"path": photo, "size": "full"}, headers=auth_headers)
        assert plain.headers["x-kiboto-developed"] == "0"  # not asked: the preview, as before
        dl = client.get("/api/fs/image", params={**ask, "download": 1}, headers=auth_headers)
        assert dl.headers["content-disposition"] == "attachment; filename*=UTF-8''DSC_2.jpg"

    def test_busy_too_large_and_broken_are_told_plainly(self, client, auth_headers, folder, monkeypatch):
        photo_settings.save_household({"develop": True})
        monkeypatch.setattr(raw_develop, "WAIT_S", 0.0)
        photo = _nef(os.path.join(folder, "DSC_3.NEF"))
        ask = {"path": photo, "size": "screen", "developed": 1}
        raw_develop._slot.acquire()
        try:
            r = client.get("/api/fs/image", params=ask, headers=auth_headers)
        finally:
            raw_develop._slot.release()
        assert r.status_code == 503 and r.headers["retry-after"] == "5" and r.json()["error"] == "raw_busy"
        monkeypatch.setattr(raw_develop, "RUNNER", FakeLibRaw(code=2))
        r = client.get("/api/fs/image", params=ask, headers=auth_headers)
        assert r.status_code == 422 and r.json()["error"] == "raw_failed"
        monkeypatch.setattr(raw_develop, "MEMORY_CAP", 1)
        os.utime(photo, ns=(5, 5))
        r = client.get("/api/fs/image", params=ask, headers=auth_headers)
        assert r.status_code == 413 and r.json()["error"] == "raw_too_large"

    def test_the_household_switch_and_cap_are_an_administrators(self, client, auth_headers, folder):
        got = client.get("/api/photos/settings", headers=auth_headers).json()["household"]
        assert got["develop"] is False and got["develop_ready"] is True and got["develop_cache_mb"] == 2048
        assert client.get("/api/photos/overview", headers=auth_headers).json()["raw_develop"] is False
        put = client.put(
            "/api/photos/settings/household", json={"develop": True, "develop_cache_mb": 4096}, headers=auth_headers
        )
        assert put.status_code == 200 and put.json()["develop"] is True and put.json()["develop_cache_mb"] == 4096
        assert client.get("/api/photos/overview", headers=auth_headers).json()["raw_develop"] is True
        bad = client.put("/api/photos/settings/household", json={"develop_cache_mb": 3000}, headers=auth_headers)
        assert bad.status_code == 422
