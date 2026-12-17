"""The front screen's start-up and shutdown animation (services/lcd_splash.py): off by default, the
logo, or an own animation from a GIF; what the page previews is what plays."""

import io
import os

import pytest
from PIL import Image

from backend.services import kbsa
from backend.services import lcd_splash as ls


@pytest.fixture(autouse=True)
def _here(tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "SETTINGS_FILE", str(tmp_path / "lcd_splash.json"))
    monkeypatch.setattr(ls, "OWN_DIR", str(tmp_path / "lcd_splash"))
    logo = tmp_path / "logo.png"
    Image.new("RGB", (640, 172), (10, 200, 180)).save(logo)
    monkeypatch.setattr(ls, "LOGO", str(logo))
    ls._PREVIEWS.clear()


def _gif(frames=4, size=(320, 240), ms=250):
    pics = [Image.new("RGB", size, (i * 60, 0, 255 - i * 60)) for i in range(frames)]
    buf = io.BytesIO()
    pics[0].save(buf, "GIF", save_all=True, append_images=pics[1:], duration=ms, loop=0)
    return buf.getvalue()


def test_off_by_default_and_an_own_choice_needs_its_file():
    assert ls.settings() == {"startup": "off", "shutdown": "off"}
    with pytest.raises(ls.SplashError) as e:
        ls.set_choice("startup", "own")
    assert e.value.key == "no_own"
    with pytest.raises(ls.SplashError):
        ls.set_choice("startup", "rainbow")
    assert ls.set_choice("shutdown", "logo")["shutdown"] == "logo"
    assert list(ls.frames("startup")) == []  # off: nothing plays


def test_a_gif_becomes_a_checked_animation_at_the_screens_size():
    info = ls.save_upload("startup", _gif())
    assert info == {"frames": 15, "seconds": 1.0}  # four frames of 250 ms, at 15 a second
    header = kbsa.validate(kbsa.read(ls.own_path("startup")))
    assert (header.width, header.height, header.frames) == (640, 172, 15)
    ls.set_choice("startup", "own")
    first = next(ls.frames("startup"))
    img = Image.frombytes("RGB", (640, 172), first, "raw", "BGRX")
    assert img.getpixel((0, 0)) == (0, 0, 0)  # letterboxed on black, kept in proportion
    assert img.getpixel((320, 86)) == (0, 0, 255)
    assert ls.status()["own"]["startup"] == {"frames": 15, "seconds": 1.0}


def test_long_still_and_bad_uploads():
    assert ls.save_upload("shutdown", _gif(frames=200, ms=100))["seconds"] == 10.0  # cut at ten seconds
    one = io.BytesIO()
    Image.new("RGB", (64, 64), (255, 255, 255)).save(one, "PNG")
    assert ls.save_upload("shutdown", one.getvalue())["seconds"] == ls.LOGO_SECONDS  # a still picture is held
    for bad in (b"", b"not a picture", b"x" * (ls.MAX_UPLOAD + 1)):
        with pytest.raises(ls.SplashError):
            ls.save_upload("startup", bad)
    jpeg = io.BytesIO()
    Image.new("RGB", (8, 8)).save(jpeg, "JPEG")
    with pytest.raises(ls.SplashError) as e:
        ls.save_upload("startup", jpeg.getvalue())
    assert e.value.key == "not_animation"
    with pytest.raises(ls.SplashError):
        ls.save_upload("sideways", _gif())


def test_removing_the_own_animation_turns_its_choice_off():
    ls.save_upload("startup", _gif())
    ls.set_choice("startup", "own")
    assert ls.remove_own("startup")["startup"] == "off" and not os.path.exists(ls.own_path("startup"))
    ls.remove_own("startup")  # twice: nothing to remove, no error
    with pytest.raises(ls.SplashError):
        ls.remove_own("sideways")


def test_the_preview_is_a_gif_of_the_frames_that_play():
    gif = ls.preview_gif("startup", "logo")
    with Image.open(io.BytesIO(gif)) as img:
        assert img.format == "GIF" and img.size == (640, 172)
    assert ls.preview_gif("startup", "logo") is gif  # kept until the animation changes
    with pytest.raises(ls.SplashError):
        ls.preview_gif("startup", "off")


def test_playing_keeps_time_holds_the_screen_and_stops_at_its_limit():
    written, slept = [], []
    seen_playing = []

    def write(img):
        seen_playing.append(ls.PLAYING.is_set())
        written.append(img.size)

    assert ls.play(write, "startup", "logo", sleep=slept.append) == round(ls.LOGO_SECONDS * ls.LOGO_FPS)
    assert set(written) == {(640, 172)} and all(seen_playing) and not ls.PLAYING.is_set()
    assert ls.play(write, "startup", "logo", limit=0.0, sleep=slept.append) == 0


def test_the_screen_renderer_waits_while_the_animation_plays(monkeypatch):
    from backend.services import lcd_renderer

    mem = bytearray(640 * 172 * 4)
    fb = lcd_renderer._Framebuffer(mem, len(mem), 640 * 4, 32)
    fb.mem = memoryview(mem)
    monkeypatch.setattr(type(fb), "write_image", lcd_renderer._Framebuffer.write_image)
    red = Image.new("RGB", (640, 172), (255, 0, 0))
    ls.PLAYING.set()
    try:
        fb.write_image(red)
        assert not any(mem[:16])  # the dashboard wrote nothing
        fb.splash = True
        fb.write_image(red)
        assert mem[2] == 255  # the animation's own writer did (BGRX: red is the third byte)
    finally:
        ls.PLAYING.clear()


def test_no_screen_or_off_plays_nothing(monkeypatch):
    from backend.services import lcd_renderer

    assert lcd_renderer.splash_on_panel("startup") == 0  # off
    monkeypatch.setattr(lcd_renderer, "find_fb_device", lambda writable_only=True: None)
    assert lcd_renderer.splash_on_panel("startup", "logo") == 0  # no screen
    lcd_renderer.splash_at_stop()  # off: returns at once


def test_a_portrait_panel_gets_turned_frames(tmp_path, monkeypatch):
    from backend.services import lcd_renderer

    fbfile = tmp_path / "fb0"
    fbfile.write_bytes(b"\0" * (172 * 640 * 4))
    layout = type("L", (), {"width": 172, "height": 640, "stride": 172 * 4, "bpp": 32, "map_bytes": 172 * 640 * 4})()
    monkeypatch.setattr(lcd_renderer, "fb_layout", lambda path: layout)
    monkeypatch.setattr(lcd_renderer, "map_framebuffer", lambda fileno, size: __import__("mmap").mmap(fileno, size))
    monkeypatch.setattr(ls, "LOGO_SECONDS", 0.2)
    monkeypatch.setattr(ls.time, "sleep", lambda s: None)
    assert lcd_renderer.splash_on_panel("startup", "logo", fb_path=str(fbfile)) == round(0.2 * ls.LOGO_FPS)
    assert fbfile.read_bytes()[:3] != b"\0\0\0"  # teal reached the framebuffer


def test_the_routes(monkeypatch):
    from fastapi import HTTPException

    from backend.api import system as api

    assert api.get_lcd_splash()["choices"] == {"startup": "off", "shutdown": "off"}
    assert api.put_lcd_splash(api.LcdSplashChoice(which="startup", choice="logo"))["choices"]["startup"] == "logo"
    with pytest.raises(HTTPException) as e:
        api.put_lcd_splash(api.LcdSplashChoice(which="shutdown", choice="own"))
    assert e.value.status_code == 400
    assert api.get_lcd_splash_preview("startup", "logo").media_type == "image/gif"
    with pytest.raises(HTTPException):
        api.get_lcd_splash_preview("sideways", "logo")
    with pytest.raises(HTTPException):
        api.get_lcd_splash_preview("startup", "own")
    assert api.delete_lcd_splash_own("startup")["own"]["startup"] is None
    monkeypatch.setattr("backend.hardware.screen.is_auxiliary_lcd_present", lambda: False)
    with pytest.raises(HTTPException) as e:
        api.post_lcd_splash_play("startup", api.LcdSplashChoice(which="startup", choice="logo"))
    assert e.value.status_code == 409
    with pytest.raises(HTTPException):
        api.post_lcd_splash_play("startup", api.LcdSplashChoice(which="startup", choice="off"))
    started = []
    monkeypatch.setattr("backend.hardware.screen.is_auxiliary_lcd_present", lambda: True)
    monkeypatch.setattr(
        api.threading, "Thread", lambda target, args, daemon: type("T", (), {"start": lambda s: started.append(args)})()
    )
    assert api.post_lcd_splash_play("startup", api.LcdSplashChoice(which="startup", choice="logo")) == {"playing": True}
    assert started == [("startup", "logo")]


def test_the_upload_route(monkeypatch):
    import asyncio

    from fastapi import HTTPException

    from backend.api import system as api

    class Req:
        def __init__(self, data):
            self.data = data

        async def stream(self):
            yield self.data

    assert asyncio.run(api.post_lcd_splash_own("startup", Req(_gif())))["own"]["startup"]["frames"] == 15
    with pytest.raises(HTTPException) as e:
        asyncio.run(api.post_lcd_splash_own("startup", Req(b"nope")))
    assert e.value.status_code == 400
    monkeypatch.setattr(ls, "MAX_UPLOAD", 4)
    with pytest.raises(HTTPException) as e:
        asyncio.run(api.post_lcd_splash_own("startup", Req(b"12345")))
    assert e.value.status_code == 413


@pytest.mark.parametrize(
    "choice",
    [
        "tape_deck",
        "split_flap",
        "cad_cutaway",
        "led_matrix",
        "vector_scope",
        "swiss_ribbon",
        "kib_peek",
        "kib_spark",
        "kib_hello",
    ],
)
@pytest.mark.parametrize("which", ["startup", "shutdown"])
def test_builtin_oled_scenes_render_preview_and_persist(choice, which):
    from backend.services.lcd_splash_scenes import SCENE_CHOICES, SCENE_FPS

    assert choice in ls.CHOICES
    assert choice in SCENE_CHOICES
    assert ls.status()["scenes"] == list(SCENE_CHOICES)
    assert ls.rate(which, choice) == SCENE_FPS

    saved = ls.set_choice(which, choice)
    assert saved[which] == choice
    assert ls.settings()[which] == choice

    raw_frames = list(ls.frames_for(which, choice))
    assert len(raw_frames) == round(ls.LOGO_SECONDS * SCENE_FPS)
    non_blank = 0
    for idx in (0, len(raw_frames) // 2, len(raw_frames) - 1):
        img = Image.frombytes("RGB", (640, 172), raw_frames[idx], "raw", "BGRX")
        assert img.size == (640, 172)
        if img.getbbox() is not None:
            non_blank += 1
    assert non_blank >= 2  # scenes stay visibly lit across the animation

    gif = ls.preview_gif(which, choice)
    assert gif[:6] == b"GIF89a"
    with Image.open(io.BytesIO(gif)) as im:
        assert im.format == "GIF" and im.size == (640, 172)


def test_builtin_oled_scenes_routes_and_play(monkeypatch):
    from pydantic import ValidationError

    from backend.api import system as api
    from backend.services.lcd_splash_scenes import SCENE_CHOICES, SCENE_FPS, scene_frames

    # Unknown choice rejected by both service and Pydantic model
    with pytest.raises(ls.SplashError):
        ls.set_choice("startup", "unknown_scene")
    with pytest.raises(ValidationError):
        api.LcdSplashChoice(which="startup", choice="unknown_scene")
    assert list(scene_frames("unknown_scene", "startup")) == []

    for choice in SCENE_CHOICES:
        res = api.put_lcd_splash(api.LcdSplashChoice(which="startup", choice=choice))
        assert res["choices"]["startup"] == choice
        preview = api.get_lcd_splash_preview("shutdown", choice)
        assert preview.media_type == "image/gif" and preview.body[:6] == b"GIF89a"

    written = []
    monkeypatch.setattr(ls, "LOGO_SECONDS", 0.2)
    played = ls.play(lambda img: written.append(img.size), "startup", "kib_spark", sleep=lambda _: None)
    assert played == round(0.2 * SCENE_FPS)
    assert set(written) == {(640, 172)}
