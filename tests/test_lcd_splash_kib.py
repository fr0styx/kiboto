"""The front screen's Kib animation (contrib/splash, PR #74) and the logo that moves."""

import hashlib
import json
import os

import pytest

from backend.services import lcd_splash as ls

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def _own_data(tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "SETTINGS_FILE", str(tmp_path / "lcd_splash.json"))
    monkeypatch.setattr(ls, "OWN_DIR", str(tmp_path / "own"))
    ls._PREVIEWS.clear()
    ls.READY.clear()
    yield
    ls.READY.clear()


def test_the_shipped_kib_files_are_the_ones_pr_74_made():
    with open(os.path.join(ROOT, "contrib", "splash", "manifest.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    for name, seg in manifest["segments"].items():
        with open(ls.kib_path(name), "rb") as f:
            assert hashlib.sha256(f.read()).hexdigest() == seg["sha256"], name
    assert ls.status()["kib"] is True


def test_kib_can_be_chosen_and_plays_at_its_own_rate():
    assert ls.set_choice("startup", "kib")["startup"] == "kib"
    assert ls.settings()["startup"] == "kib"
    assert ls.rate("startup", "kib") == 30 and ls.rate("shutdown", "kib") == 30
    assert ls.rate("startup", "logo") == ls.LOGO_FPS and ls.rate("startup", "own") == ls.FPS
    with pytest.raises(ls.SplashError):
        ls.set_choice("startup", "dance")


def _count(which, **kw):
    return sum(1 for _ in ls.frames(which, "kib", **kw))


def test_kib_starts_waits_until_kiboto_is_ready_then_finishes(monkeypatch):
    intro, waiting, finale = 156, 90, 186
    assert _count("startup", preview=True) == intro + waiting + finale  # the preview waits once
    ls.READY.set()
    assert _count("startup") == intro + waiting + finale  # already started: one loop, then the finale
    ls.READY.clear()
    monkeypatch.setattr(ls, "KIB_WAIT_LIMIT", 0.0)
    assert _count("startup") == intro + waiting + finale  # never ready: the limit ends the waiting
    assert _count("shutdown") == 210


def test_kib_keeps_waiting_while_kiboto_starts(monkeypatch):
    seen = {"loops": 0}
    real = ls.READY.is_set

    def ready_after_two():
        seen["loops"] += 1
        return seen["loops"] >= 3

    monkeypatch.setattr(ls.READY, "is_set", ready_after_two)
    assert _count("startup") == 156 + 3 * 90 + 186
    monkeypatch.setattr(ls.READY, "is_set", real)


def _pixel(raw, x, y):
    i = (y * ls.WIDTH + x) * 4
    return raw[i + 2], raw[i + 1], raw[i]  # BGRX -> RGB


def test_the_logo_moves_the_bar_fills_and_the_eyes_blink():
    frames = list(ls.frames("startup", "logo"))
    assert len(frames) == round(ls.LOGO_SECONDS * ls.LOGO_FPS)
    end_of_bar = (ls.BAR[2] - 2, (ls.BAR[1] + ls.BAR[3]) // 2)
    assert _pixel(frames[0], *end_of_bar) == ls.TRACK_COLOUR  # empty at first
    assert _pixel(frames[-1], *end_of_bar) == ls.BAR_COLOUR  # full at the end
    top_of_eye = ((ls.EYES[0][0] + ls.EYES[0][2]) // 2, ls.EYES[0][1] + 4)
    shut = [i for i, f in enumerate(frames) if _pixel(f, *top_of_eye) == (0, 0, 0)]
    assert shut and shut[0] > 0 and len(shut) < len(frames) // 3  # blinks, then opens again
    assert len({f for f in frames}) > len(frames) // 2  # it really moves


def test_at_shutdown_the_bar_empties_and_the_eyes_fall_asleep():
    frames = list(ls.frames("shutdown", "logo"))
    end_of_bar = (ls.BAR[2] - 2, (ls.BAR[1] + ls.BAR[3]) // 2)
    assert _pixel(frames[0], *end_of_bar) == ls.BAR_COLOUR
    start_of_bar = (ls.BAR[0] + 2, (ls.BAR[1] + ls.BAR[3]) // 2)
    assert _pixel(frames[-1], *start_of_bar) == ls.TRACK_COLOUR
    top_of_eye = ((ls.EYES[0][0] + ls.EYES[0][2]) // 2, ls.EYES[0][1] + 4)
    assert _pixel(frames[-1], *top_of_eye) == (0, 0, 0)  # closed at the end
    assert ls._dot_lift(1.0, "shutdown", ls.LOGO_SECONDS) == 0.0


def test_previews_are_small_gifs_of_what_plays():
    gif = ls.preview_gif("startup", "kib")
    assert gif[:6] == b"GIF89a" and len(gif) < 3_000_000
    assert ls.preview_gif("shutdown", "logo")[:6] == b"GIF89a"


def test_the_api_takes_kib(client, auth_headers):
    r = client.put("/api/lcd/splash", headers=auth_headers, json={"which": "shutdown", "choice": "kib"})
    assert r.status_code == 200 and r.json()["choices"]["shutdown"] == "kib" and r.json()["kib"] is True
    r = client.get("/api/lcd/splash/shutdown/preview.gif?choice=kib", headers=auth_headers)
    assert r.status_code == 200 and r.content[:6] == b"GIF89a"
