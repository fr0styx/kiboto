"""The pictures of Kiboto's own installer: every page, in every language the font has, on small and large screens."""

import dataclasses
import json
import os

import pytest

from backend.os_installer import pages, picture, program
from backend.os_installer.answers import Answers
from backend.os_installer.pages import State
from tests.test_os_installer_flow import PASSWORD, pool, ssd, windows

SIZES = [(800, 600), (1024, 768), (1280, 800), (1920, 1080)]
FOOT = 92  # the room for the buttons


def state(where, **more):
    a = Answers(
        language=more.pop("language", "en"), disk=windows().id, shown="two", name="kiboto", encrypt=True,
        passphrase=PASSWORD, password=PASSWORD,
    )  # fmt: skip
    found = [ssd(), windows(), pool(0), pool(1), dataclasses.replace(ssd(), id="x", serial="", why="serial")]
    return State(
        **{"a": a, "disks": found, "where": where, "focus": "next", "address": "192.0.2.20", "code": "K7P4QX", **more}
    )


STATES = {
    **{where: {} for where in pages.PAGES},
    "looking": {"where": "disk", "disks": None},
    "no disk": {"where": "disk", "disks": [pool(0)]},
    "stopped": {"where": "stopped", "why": "other"},
    "damaged": {"where": "stuck", "why": "damaged", "erased": True},
    "refused": {"where": "refused", "stick": "11"},
    "copying": {"where": "work", "at": "copy", "copied": 0.62},
    "a phone answers": {"where": "disk", "phone": True},
    "a phone answers, last": {"where": "check", "phone": True},
    "no more codes": {"where": "language", "phone_off": True, "code": ""},
    "no network": {"where": "language", "address": "", "code": ""},
}


@pytest.mark.parametrize("name", list(STATES))
@pytest.mark.parametrize("language", ["en", "de", "es", "fr"])
def test_every_page_fits_its_screen(name, language):
    s = state(**{"where": name, "language": language, **STATES[name]})
    p = pages.page(s)
    for w, h in SIZES:
        drawn = picture.sheet(p, w, h)
        assert drawn.im.size == (w, h)
        assert drawn.end - 14 <= drawn.h - FOOT - 6, (w, h)  # nothing under the buttons


def test_what_is_marked_is_drawn_differently_and_a_password_is_not_shown():
    s = state("name", focus="password")
    before = picture.picture(pages.page(s), 1280, 800).tobytes()
    s.focus = "password2"
    assert picture.picture(pages.page(s), 1280, 800).tobytes() != before
    s.focus, s.a.password = "password", PASSWORD[:-1] + "x"  # as long, another: the picture is the same
    assert picture.picture(pages.page(s), 1280, 800).tobytes() == before


@pytest.fixture
def console(monkeypatch, tmp_path):
    import pty

    there, here_ = pty.openpty()
    fb = tmp_path / "fb"
    fb.write_bytes(b"")
    imports = program.stick_imports() + (
        f"from backend.machine_screen import here; here.FB = {str(fb)!r}; "
        "here.look_of = lambda fd: (800, 600, (800 * 4, 32, False)); "
    )
    monkeypatch.setattr(program, "stick_imports", lambda: imports)
    c = program.Console(here_, True)
    yield c, there, fb
    os.close(there)
    os.close(here_)


def test_a_page_goes_to_the_screen_as_a_picture(console):
    c, _there, fb = console
    c.show(pages.page(state("language")))
    assert fb.stat().st_size == 800 * 600 * 4
    fb.write_bytes(b"")
    c.show(pages.page(state("language")))  # the same page is not drawn again
    assert fb.stat().st_size == 0


@pytest.mark.parametrize("fault", ["no screen", "it hangs", "no process"])
def test_when_the_picture_fails_the_same_page_comes_as_text(console, monkeypatch, fault):
    c, there, _fb = console
    imports = program.stick_imports()
    if fault == "no screen":
        monkeypatch.setattr(program, "stick_imports", lambda: imports + "here.FB = '/nowhere/fb0'; ")
    elif fault == "it hangs":
        monkeypatch.setattr(program, "DRAW_SECS", 0.3)
        monkeypatch.setattr(program, "stick_imports", lambda: imports + "import time; time.sleep(60); ")
    else:
        monkeypatch.setattr(program.subprocess, "run", lambda *_a, **_k: (_ for _ in ()).throw(OSError()))
    c.show(pages.page(state("check")))
    assert not c.picture
    said = b""
    while b"Esc: back" not in said:
        said += os.read(there, 65536)
    assert b"Check this before it starts" in said
    assert b"> Next" not in said


def test_only_the_renderer_pipe_gets_the_page(console, monkeypatch):
    c, _there, _fb = console
    page = {"value": "Installer transcript with a private name"}

    def run(args, *, input, stdout, stderr, timeout, check):
        assert page["value"] not in " ".join(args)
        assert json.loads(input) == page
        assert stdout == stderr == program.subprocess.DEVNULL
        assert 0 < timeout <= 10
        return program.subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(program.subprocess, "run", run)
    assert c._drawn(page)
