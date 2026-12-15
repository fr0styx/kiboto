"""Simple adjustments of a RAW photo (rawcv-b batch 4): exposure, white balance and crop, saved ONLY in its
XMP sidecar as Camera Raw (crs:) fields. The RAW file is never written; the developed picture, the
thumbnails and the download follow them; undo; reset takes the fields out. No test starts LibRaw."""

import io
import os
import shutil
from pathlib import Path

import pytest
from PIL import Image

from backend.services import photo_rotate, photo_settings, photo_xmp, raw_adjust, raw_develop, raw_look, thumbs
from tests import photo_samples as ps
from tests.test_rawcv_b_develop import FakeLibRaw, _nef

LIGHTROOM = (
    b'<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 7.0">\n'
    b' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
    b'  <rdf:Description rdf:about=""\n'
    b'    xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"\n'
    b'    xmlns:darktable="http://darktable.sf.net/"\n'
    b'   crs:ProcessVersion="11.0"\n'
    b'   crs:Contrast2012="+12"\n'
    b'   crs:WhiteBalance="As Shot"\n'
    b'   darktable:history_end="3">\n'
    b"   <crs:Exposure2012>+0.35</crs:Exposure2012>\n"
    b"  </rdf:Description>\n"
    b" </rdf:RDF>\n"
    b"</x:xmpmeta>\n"
    b'<?xpacket end="w"?>'
)


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.setattr(photo_settings, "_house_file", lambda: str(tmp_path / "photo_household.json"))
    photo_settings.save_household({"develop": True})
    monkeypatch.setattr(raw_develop, "program", lambda: "/usr/bin/dcraw_emu")
    monkeypatch.setattr(raw_develop, "cache_dir", lambda: str(tmp_path / "cache" / "raw"))
    monkeypatch.setattr(raw_develop.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(photo_rotate, "_undo_dir", lambda: str(tmp_path / "undo"))
    fake = FakeLibRaw(size=(60, 40), color=(128, 128, 128))
    monkeypatch.setattr(raw_develop, "RUNNER", fake)
    folder = tmp_path / "share"
    folder.mkdir()
    return fake, folder


# ---------- the sidecar's fields ----------


def test_adjustments_are_written_as_lightroom_writes_them_and_read_back():
    adjust = {
        "exposure": 1.25,
        "white_balance": "Custom",
        "temperature": 4300,
        "tint": -7,
        "crop": {"top": 0.1, "left": 0.2, "bottom": 0.9, "right": 0.75},
    }
    out = photo_xmp.set_adjustments(None, adjust)
    for words in (
        b'crs:ProcessVersion="11.0"',
        b'crs:Exposure2012="+1.25"',
        b'crs:WhiteBalance="Custom"',
        b'crs:Temperature="4300"',
        b'crs:Tint="-7"',
        b'crs:HasCrop="True"',
        b'crs:CropTop="0.100000"',
        b'crs:CropRight="0.750000"',
        b'crs:CropAngle="0"',
    ):
        assert words in out
    assert photo_xmp.adjustments_in(out) == adjust


def test_every_other_byte_of_an_existing_sidecar_stays():
    out = photo_xmp.set_adjustments(
        LIGHTROOM, {"exposure": -0.5, "white_balance": "Daylight", "temperature": 5500, "tint": 10}
    )
    assert b"<crs:Exposure2012>-0.50</crs:Exposure2012>" in out  # changed where it was, as an element
    assert (
        out.count(b"ProcessVersion") == 1 and b'crs:Contrast2012="+12"' in out and b'darktable:history_end="3"' in out
    )
    assert b'crs:WhiteBalance="Daylight"' in out and b'crs:Temperature="5500"' in out
    assert out.startswith(LIGHTROOM[:60]) and out.endswith(b'<?xpacket end="w"?>')
    back = photo_xmp.set_adjustments(out, None)  # Reset
    assert b"Exposure2012" not in back and b"WhiteBalance" not in back and b"Temperature" not in back
    assert b'crs:Contrast2012="+12"' in back and b'crs:ProcessVersion="11.0"' in back  # Lightroom's own stay
    alone = photo_xmp.set_adjustments(photo_xmp.set_adjustments(None, {"exposure": 1.0}), None)
    assert b"crs:" not in alone.replace(b"xmlns:crs", b"")  # Kiboto's ProcessVersion goes with them


def test_a_sidecar_that_cant_be_read_is_refused():
    with pytest.raises(ValueError):
        photo_xmp.set_adjustments(b"<x:xmpmeta><not closed", {"exposure": 1.0})
    with pytest.raises(ValueError):
        photo_xmp.set_adjustments(None, None)  # nothing to take out
    assert photo_xmp.adjustments_in(b"")["exposure"] is None


# ---------- frames: the crop shown vs the crop kept ----------


@pytest.mark.parametrize("orientation", [1, 3, 6, 8])
def test_the_crop_is_kept_on_the_sensors_picture_and_shown_on_the_turned_one(orientation):
    shown = {"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.3}
    kept = raw_adjust.crop_stored(shown, orientation)
    back = raw_adjust.crop_shown(kept, orientation)
    assert back == pytest.approx(shown)
    if orientation == 6:  # the top of the photo shown is the sensor's left
        assert kept["left"] == pytest.approx(0.2) and kept["right"] == pytest.approx(0.5)
    assert raw_adjust.crop_stored({"x": 0, "y": 0, "w": 1, "h": 1}, orientation) is None


# ---------- the look ----------


def test_white_balance_and_exposure_scale_the_picture():
    assert raw_look.scales({"exposure": 1.0}) == (2.0, 2.0, 2.0)
    warm = raw_look.scales({"white_balance": "Shade"})  # 7500 K: a bluer light made white, so warmer
    cool = raw_look.scales({"white_balance": "Tungsten"})
    assert warm[0] > 1 > warm[2] and cool[2] > 1 > cool[0]
    assert raw_look.scales({"white_balance": "Custom", "temperature": 6504, "tint": 0}) == pytest.approx(
        (1, 1, 1), abs=0.01
    )
    magenta = raw_look.scales({"white_balance": "Custom", "temperature": 6504, "tint": 60})
    assert magenta[1] == 1 and magenta[0] > 1.1 and magenta[2] > 1.1  # less green
    assert raw_look.mode_of({}) == "shot" and raw_look.mode_of({"white_balance": "Auto"}) == "auto"
    assert raw_look.mode_of({"white_balance": "Flash"}) == "day"
    grey = Image.new("RGB", (4, 4), (100, 100, 100))
    assert raw_look.tone(grey, {"exposure": 1.0}).getpixel((0, 0))[0] > 130
    assert raw_look.tone(grey, {}) is grey


def test_adjustments_are_saved_only_in_the_sidecar_and_the_pictures_follow(here):
    fake, folder = here
    photo = _nef(folder / "DSC_1.NEF", orientation=6)
    raw_bytes = Path(photo).read_bytes()
    before = thumbs.turn_of(photo)
    plain = raw_look.picture(photo, 0)
    assert plain.size == (40, 60)  # developed, turned upright
    done = raw_adjust.save(
        photo, {"exposure": 1.0, "white_balance": "Tungsten", "crop": {"x": 0, "y": 0, "w": 0.5, "h": 1}}, "sam"
    )
    assert Path(photo).read_bytes() == raw_bytes  # the RAW file is never written
    sidecar = str(folder / "DSC_1.xmp")
    assert done["sidecar"] == sidecar and os.path.exists(sidecar) and done["undo"]["token"]
    kept = photo_xmp.raw_adjustments(photo)
    assert kept["white_balance"] == "Tungsten" and kept["temperature"] == 2850 and kept["exposure"] == 1.0
    assert done["adjust"]["crop"] == pytest.approx({"x": 0, "y": 0, "w": 0.5, "h": 1})
    assert thumbs.turn_of(photo) != before  # the cached pictures' keys follow
    adjusted = raw_look.picture(photo, 0)
    assert adjusted.size == (20, 60)  # the crop, on the photo as shown
    assert "-w" not in fake.calls[-1]["cmd"]  # developed with daylight, then moved to Tungsten
    r, g, b = adjusted.getpixel((10, 30))
    assert b > r  # a tungsten white balance makes the picture cooler
    assert raw_look.cached_picture(photo, 64) is not None  # thumbnails take it once developed


def test_undo_puts_the_sidecar_back_and_reset_takes_the_fields_out(here):
    _fake, folder = here
    photo = _nef(folder / "DSC_2.NEF")
    sidecar = folder / "DSC_2.xmp"
    sidecar.write_bytes(LIGHTROOM)
    done = raw_adjust.save(photo, {"exposure": 2.0, "white_balance": "As Shot"}, "sam")
    assert photo_xmp.raw_adjustments(photo)["exposure"] == 2.0
    with pytest.raises(photo_rotate.Refused):
        raw_adjust.undo(photo, done["undo"]["token"], "alex")  # someone else's
    state = raw_adjust.undo(photo, done["undo"]["token"], "sam")
    assert sidecar.read_bytes() == LIGHTROOM and state["exposure"] == 0.35
    reset = raw_adjust.save(photo, None, "sam")
    assert reset["adjust"]["adjusted"] is False and b"Exposure2012" not in sidecar.read_bytes()
    assert b"darktable:history_end" in sidecar.read_bytes()
    raw_adjust.undo(photo, reset["undo"]["token"], "sam")
    assert sidecar.read_bytes() == LIGHTROOM
    nothing = raw_adjust.save(_nef(folder / "DSC_3.NEF"), None, "sam")
    assert nothing["undo"] is None and not (folder / "DSC_3.xmp").exists()  # nothing to reset


def test_a_sidecar_kiboto_made_keeps_no_adjustments_after_undo(here):
    _fake, folder = here
    photo = _nef(folder / "DSC_4.NEF")
    done = raw_adjust.save(photo, {"exposure": 0.5}, "sam")
    raw_adjust.undo(photo, done["undo"]["token"], "sam")
    assert (folder / "DSC_4.xmp").exists() and raw_adjust.state(photo)["adjusted"] is False


def test_the_preview_takes_the_crop_and_the_exposure_when_not_developed(here, monkeypatch):
    _fake, folder = here
    photo = str(folder / "DSC_5.NEF")
    with open(photo, "wb") as f:
        f.write(ps.nef(ps.jpeg(96, 64, color=(60, 60, 60)), None))
    raw_adjust.save(photo, {"exposure": 1.0, "crop": {"x": 0.5, "y": 0, "w": 0.5, "h": 1}}, "sam")
    monkeypatch.setattr(photo_settings, "household", lambda: {"develop": False})
    img = thumbs.open_upright(photo, 256)
    assert img.size == (48, 64) and img.getpixel((10, 10))[0] > 70


# ---------- the routes ----------


class TestRoutes:
    @pytest.fixture
    def folder(self, pool_tree, tmp_path, monkeypatch):
        monkeypatch.setattr(photo_settings, "_house_file", lambda: str(tmp_path / "photo_household.json"))
        monkeypatch.setattr(raw_develop, "program", lambda: "/usr/bin/dcraw_emu")
        monkeypatch.setattr(raw_develop, "cache_dir", lambda: str(tmp_path / "cache" / "raw"))
        monkeypatch.setattr(raw_develop, "RUNNER", FakeLibRaw())
        path = os.path.realpath(os.path.join(pool_tree, "media", "photos", "rawadj"))
        os.makedirs(path, exist_ok=True)
        yield path
        shutil.rmtree(path, ignore_errors=True)

    def test_adjust_save_undo_and_reset(self, client, auth_headers, folder):
        photo = _nef(os.path.join(folder, "DSC_7.NEF"))
        off = client.get("/api/fs/photo/raw-adjust", params={"path": photo}, headers=auth_headers)
        assert off.status_code == 200 and off.json()["can_adjust"] is False
        body = {"exposure": 0.7, "white_balance": "Cloudy", "crop": {"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5}}
        refused = client.put("/api/fs/photo/raw-adjust", params={"path": photo}, json=body, headers=auth_headers)
        assert refused.status_code == 409 and refused.json()["error"] == "raw_develop_off"
        photo_settings.save_household({"develop": True})
        r = client.put("/api/fs/photo/raw-adjust", params={"path": photo}, json=body, headers=auth_headers)
        assert r.status_code == 200, r.text
        got = r.json()
        assert got["adjust"]["white_balance"] == "Cloudy" and got["adjust"]["temperature"] == 6500
        assert got["adjust"]["crop"] == pytest.approx(body["crop"]) and got["can_adjust"] is True
        draft = client.get(
            "/api/fs/photo/raw-adjust/draft",
            params={"path": photo, "exposure": 1, "white_balance": "Custom", "temperature": 3000, "tint": 5},
            headers=auth_headers,
        )
        assert draft.status_code == 200 and draft.headers["cache-control"] == "no-store"
        with Image.open(io.BytesIO(draft.content)) as img:
            assert img.size == (60, 40)  # uncropped: the panel draws the crop
        full = client.get("/api/fs/image", params={"path": photo, "size": "full", "developed": 1}, headers=auth_headers)
        with Image.open(io.BytesIO(full.content)) as img:
            assert img.size == (30, 20)  # the saved crop
        undo = client.post(
            "/api/fs/photo/raw-adjust/undo", json={"path": photo, "token": got["undo"]["token"]}, headers=auth_headers
        )
        assert undo.status_code == 200 and undo.json()["adjust"]["adjusted"] is False
        client.put("/api/fs/photo/raw-adjust", params={"path": photo}, json={"exposure": 1}, headers=auth_headers)
        reset = client.delete("/api/fs/photo/raw-adjust", params={"path": photo}, headers=auth_headers)
        assert reset.status_code == 200 and reset.json()["adjust"]["adjusted"] is False

    def test_only_raw_files_and_sound_values(self, client, auth_headers, folder):
        photo_settings.save_household({"develop": True})
        jpg = os.path.join(folder, "IMG_1.JPG")
        with open(jpg, "wb") as f:
            f.write(ps.jpeg(32, 32))
        r = client.get("/api/fs/photo/raw-adjust", params={"path": jpg}, headers=auth_headers)
        assert r.status_code == 415 and r.json()["error"] == "not_raw"
        photo = _nef(os.path.join(folder, "DSC_8.NEF"))
        for bad in (
            {"exposure": 9},
            {"white_balance": "Candle"},
            {"tint": 500},
            {"crop": {"x": 0.8, "y": 0, "w": 0.5, "h": 1}},
        ):
            r = client.put("/api/fs/photo/raw-adjust", params={"path": photo}, json=bad, headers=auth_headers)
            assert r.status_code == 422, bad
