"""Kiboto's own installer: the way through the questions, and what happens when the program or a disk goes away.

The steps inside Debian's installer (packaging/image/os-image/own.sh) are the real script, run against a folder
that stands for the installer's own system, with a stand-in for Debian's question library."""

import dataclasses
import os
import pathlib
import select
import shutil
import stat
import subprocess
import sys
import threading
import time

import pytest

from backend.os_installer import as_text, disks, flow, handover, pages, phone_side, program, words
from backend.os_installer.answers import Answers, problems
from backend.os_installer.disks import Disk

ROOT = pathlib.Path(__file__).resolve().parent.parent
OWN = ROOT / "packaging/image/os-image/own.sh"
GB = 10**9
PASSWORD = "harbour lantern 42"
HASH = "$y$j9T$" + "x" * 60


def ssd(**more):
    return Disk("/dev/sda", "ata-One_1111AAAA", "1111AAAA", "Maker One", 250 * GB, "SATA 1", sum="one", **more)


def windows():
    return Disk("/dev/sdb", "ata-Two_2222BBBB", "2222BBBB", "Maker Two", 500 * GB, "SATA 2", has="windows", sum="two")


def pool(n):
    return Disk(
        f"/dev/sd{'cdefgh'[n]}",
        f"ata-Pool_{n}",
        f"P{n}",
        "Maker Big",
        8000 * GB,
        f"SATA {n + 3}",
        True,
        label="tank",
        why="pool",
        sum=f"p{n}",
    )


class Guard:
    """Stands for the kernel."""

    def __init__(self):
        self.why, self.shut_devs, self.freed, self.stuck, self.gone = "", [], [], False, False

    def hold(self, d):
        if self.gone:
            raise OSError
        return os.open(os.devnull, os.O_RDONLY)

    def still(self, d, fd, stick):
        os.fstat(fd)
        return self.why

    def others(self, chosen, among, stick):
        return [d.dev for d in among if d.dev not in (chosen.dev, stick)]

    seq = 6

    def sequence(self, fd):
        return self.seq

    def who(self, dev):
        return next(([d.dev, d.id, d.serial, d.size, self.seq] for d in self.there() if d.dev == dev), [])

    def shut(self, dev):
        if self.stuck:
            raise OSError("no")
        self.shut_devs.append(dev)
        return f"{dev}:11"

    def free(self, record):
        dev, _, seq = record.rpartition(":")
        assert seq == "11"
        self.freed.append(dev)


class Bench:
    def __init__(self, folder, found=None):
        self.now, self.found, self.guard, self.layouts = (
            100.0,
            found or [ssd(), windows(), pool(0), pool(1)],
            Guard(),
            [],
        )
        self.guard.there = lambda: self.found
        self.names = "sda sdb sdc sdd"
        self.folder = handover.Folder(str(folder))
        self.core = self.new()

    def new(self):
        core = program.Core(self.folder.__class__(self.folder.path), "/dev/sdz", look=lambda _s: list(self.found), guard=self.guard,
                            there=lambda: self.names, hash_of=lambda _p: HASH, keyboard=self.layouts.append, clock=lambda: self.now)  # fmt: skip
        core.begin()
        self.looked(core)
        return core

    def looked(self, core):
        for _ in range(200):
            core.tick()
            if not core.looker:
                return
            time.sleep(0.01)

    @property
    def s(self):
        return self.core.talk.s

    def press(self, *keys):
        for key in keys:
            self.now += 2
            self.core.key(key)
        self.looked(self.core)

    def type(self, text):
        self.press(*text)

    def to_check(self, encrypt=False):
        self.press("enter")
        assert self.s.where == "disk"
        if encrypt:
            self.s.focus = "encrypt"
            self.press("enter")
            self.type(PASSWORD)
            self.press("tab")
            self.type(PASSWORD)
            self.s.focus = "next"
        self.press("enter")
        assert self.s.where == "name"
        self.type(PASSWORD)
        self.press("tab")
        self.type(PASSWORD)
        self.s.focus = "next"
        self.press("enter")
        assert self.s.where == "check"

    def answers(self):
        said = self.folder.text("answers")
        return dict(line.split(" ", 1) for line in said.splitlines())


@pytest.fixture
def bench(tmp_path):
    folder = tmp_path / "own"
    folder.mkdir(mode=0o700)
    return Bench(folder)


# --- the questions


def test_the_way_from_the_first_page_to_the_erased_disk(bench):
    bench.to_check()
    assert bench.s.focus == "back"  # never the button that erases
    assert not bench.folder.text("answers")
    bench.press("tab", "enter")
    assert bench.s.where == "work"
    said = bench.answers()
    assert said == {"language": "en", "keyboard": "us", "name": "kiboto", "disk": "/dev/sda", "serial": "1111AAAA", "encrypt": "no",
                    "root": HASH, "passphrase": "", "whole": "yes"}  # fmt: skip
    assert list(said) == list(handover.KEYS)
    assert bench.guard.shut_devs == ["/dev/sdb", "/dev/sdc", "/dev/sdd"]


def test_the_password_goes_nowhere_but_as_a_hash(bench, capfd):
    bench.to_check(encrypt=True)
    bench.press("tab", "enter")
    said = bench.answers()
    assert said["passphrase"] == PASSWORD  # Debian's partitioner needs it as it is
    assert PASSWORD not in repr(bench.s)
    assert PASSWORD not in repr(bench.s.a)
    for name in os.listdir(bench.folder.path):
        assert name == "answers" or PASSWORD not in bench.folder.text(name)
        assert stat.S_IMODE(os.stat(os.path.join(bench.folder.path, name)).st_mode) == 0o600
    out = capfd.readouterr()
    assert PASSWORD not in out.out + out.err
    bench.folder.write("ask", "1 /dev/sda 1111AAAA\n")
    bench.core.tick()
    assert bench.s.a.password == bench.s.a.passphrase == ""
    assert not bench.s.again


def test_a_key_meant_for_the_page_before_does_not_erase(bench):
    bench.to_check()
    bench.s.focus = "next"
    bench.core.talk.shown = bench.now
    bench.core.key("enter")
    assert bench.s.where == "check"
    bench.now += 1.5
    bench.core.key("enter")
    assert bench.s.where == "work"


def third():
    return Disk("/dev/sdq", "ata-Three", "3333", "Maker Three", 250 * GB, sum="three")


def test_the_only_empty_ssd_is_chosen_ahead_two_are_not(bench):
    assert bench.s.a.disk == ssd().id
    bench.core.talk.disks([ssd(), third()])  # one more came: now it is for a person to choose
    assert bench.s.a.disk == ""
    bench.core.talk.disks([ssd()])
    assert bench.s.a.disk == ssd().id


def test_a_disk_that_comes_later_is_shown_and_a_choice_stays_only_for_the_same_disk(bench):
    """A driver can be loaded after this program started, and a disk can be put in or pulled."""
    bench.found, bench.names = [windows()], "sdb"
    bench.core = bench.new()
    bench.press("enter")
    assert [d.id for d in bench.s.disks] == [windows().id]
    bench.found, bench.names = [windows(), ssd()], "sda sdb"
    bench.looked(bench.core)
    assert bench.s.a.disk == ssd().id
    bench.s.focus = f"disk:{windows().id}"
    bench.press("enter")
    bench.s.focus = "encrypt"
    bench.press("enter")
    bench.type("harb")
    bench.found, bench.names = [windows(), ssd(), third()], "sda sdb sdq"
    bench.looked(bench.core)
    assert len(bench.s.disks) == 3
    assert (bench.s.a.disk, bench.s.focus, bench.s.a.passphrase) == (windows().id, "passphrase", "harb")
    bench.s.where = "check"
    bench.found, bench.names = [dataclasses.replace(windows(), sum="else"), ssd(), third()], "sda sdb sdq sdr"
    bench.looked(bench.core)
    assert (bench.s.where, bench.s.a.disk) == ("disk", "")


def test_the_disks_are_looked_at_again_when_their_page_opens(bench):
    bench.found = [dataclasses.replace(ssd(), has="files", sum="new"), windows()]  # no name came or went
    bench.press("enter")
    assert bench.s.disks[0].sum == "new"
    assert bench.s.a.disk == ""
    looks = []
    bench.core.look = lambda _stick: looks.append(1) or list(bench.found)
    for _ in range(5):
        bench.core.tick()
        time.sleep(0.02)
    assert not looks  # and not all the time


def test_look_again_takes_nothing_from_a_look_that_was_at_work(bench):
    slow, go_on = [ssd()], threading.Event()
    bench.core.look = lambda _stick: (go_on.wait(10), list(slow))[1]
    bench.core.begin_look()
    bench.core.look = lambda _stick: [windows()]
    bench.core.do("look")
    go_on.set()
    bench.looked(bench.core)
    assert [d.id for d in bench.s.disks] == [windows().id]


def test_what_a_late_look_finds_changes_no_answer_that_was_given(bench):
    bench.to_check()
    bench.press("tab", "enter")
    assert bench.s.where == "work"
    bench.core.talk.disks([windows()])
    assert pages.chosen(bench.s).id == ssd().id


def test_the_page_is_shown_before_the_last_look_which_takes_a_while(bench):
    bench.to_check()
    shown = []
    bench.core.paint = lambda: shown.append(bench.s.where)
    real = bench.guard.still
    bench.guard.still = lambda *a: shown.append("looks") or real(*a)
    bench.press("tab", "enter")
    assert shown[0] == "work"
    assert shown.index("work") < shown.index("looks")


def test_a_disk_that_cannot_be_used_cannot_be_reached(bench):
    bench.press("enter")
    seen = set()
    for key in ["down"] * 12 + ["tab"] * 12 + ["up"] * 12:
        bench.press(key)
        seen.add(bench.s.focus)
    assert {x for x in seen if x.startswith("disk:")} == {f"disk:{ssd().id}", f"disk:{windows().id}"}


def test_choosing_another_disk_and_going_back(bench):
    bench.press("enter")
    bench.s.focus = f"disk:{windows().id}"
    bench.press("enter")
    assert (bench.s.a.disk, bench.s.a.shown) == (windows().id, "two")
    bench.press("esc")
    assert bench.s.where == "language"


def test_the_language_brings_its_keyboard_and_the_arrows_another(bench):
    bench.s.focus = "lang:de"
    bench.press("enter")
    assert (bench.s.a.language, bench.s.a.keyboard, bench.s.focus) == ("de", "de", "keyboard")
    bench.press("right", "left", "left")
    assert bench.layouts == ["de", "at", "de", "gb"]
    bench.s.focus = "try"
    bench.type("zy ")
    bench.press("wipe")
    assert bench.s.tried == "zy"


def test_nothing_goes_on_with_an_answer_that_cannot_be_used(bench):
    bench.press("enter", "enter")
    assert bench.s.where == "name"
    for name, password, again in (("my box", PASSWORD, PASSWORD), ("-x", PASSWORD, PASSWORD), ("box", "short", "short"), ("box", "password", "password"),
                                  ("box", PASSWORD, "other"), ("box", "pässword-lang", "pässword-lang")):  # fmt: skip
        bench.s.a.name, bench.s.a.password, bench.s.again["password"] = name, password, again
        assert "next" not in pages.places(pages.page(bench.s)), (name, password)
        bench.s.focus = "next"
        bench.press("enter")
        assert bench.s.where == "name"


def test_answers_are_checked_as_a_whole():
    whole = Answers(disk="x", shown="y", password=PASSWORD)
    assert problems(whole) == []
    assert problems(Answers(language="xx", keyboard="yy", name="Ä", encrypt=True)) == [
        "language",
        "keyboard",
        "disk",
        "passphrase",
        "name",
        "password",
    ]


def test_a_space_at_an_end_of_a_passphrase_is_refused():
    whole = Answers(disk="x", shown="y", password=PASSWORD, encrypt=True, passphrase=" starts with one")
    assert problems(whole) == ["passphrase"]


# --- the disk changed


@pytest.mark.parametrize("why", ["gone", "other", "marks", "used", "pool", "silent"])
def test_a_disk_that_changed_since_the_question_stops_everything(bench, why):
    bench.to_check()
    bench.guard.why = why
    bench.press("tab", "enter")
    assert (bench.s.where, bench.s.why) == ("stopped", why)
    assert not bench.folder.text("answers")
    said = pages.page(bench.s)["blocks"][0]["say"]
    assert len(said) > 10
    bench.guard.why = ""
    bench.press("enter")  # look at the disks again
    assert bench.s.where == "disk"
    assert not bench.s.erased


def test_a_disk_that_changed_right_before_the_write_stops_the_partitioner(bench):
    bench.to_check()
    bench.press("tab", "enter")
    bench.guard.why = "other"
    bench.folder.write("ask", "1 /dev/sda 1111AAAA\n")
    bench.core.tick()
    bench.core.tick()
    assert bench.s.where == "stopped"
    assert not bench.folder.text("yes")
    assert not bench.folder.text("no")  # it waits for a person
    bench.press("enter")
    assert bench.folder.text("no") == "1\n"
    assert not bench.folder.text("yes")
    assert not bench.folder.text("answers")
    assert sorted(set(bench.guard.freed)) == ["/dev/sdb", "/dev/sdc", "/dev/sdd"]


def test_a_disk_that_cannot_be_closed_for_writing_stops_it(bench):
    bench.to_check()
    bench.guard.stuck = True
    bench.press("tab", "enter")
    assert (bench.s.where, bench.s.why) == ("stopped", "others")
    assert not bench.folder.text("answers")


def test_a_disk_that_cannot_be_held_stops_it(bench):
    bench.to_check()
    bench.guard.gone = True
    bench.press("tab", "enter")
    assert (bench.s.where, bench.s.why) == ("stopped", "other")


def test_a_disk_that_appears_later_is_closed_before_the_write(bench):
    bench.to_check()
    bench.press("tab", "enter")
    bench.found.append(Disk("/dev/sdn", "ata-New", "NEW1", "Maker New", 4000 * GB, sum="new"))
    bench.folder.write("ask", "1 /dev/sda 1111AAAA\n")
    bench.core.tick()
    assert bench.folder.text("yes") == "1\n"
    assert "/dev/sdn" in bench.guard.shut_devs


# --- the program ends early


def test_it_ends_before_the_answers_and_begins_anew(bench):
    bench.to_check()
    bench.core = bench.new()
    assert bench.s.where == "language"
    assert not bench.folder.text("answers")
    assert not bench.folder.text("yes")


def test_it_ends_between_its_own_note_and_the_answers(bench, monkeypatch):
    """Else it would show "Installing" for ever, while the installer waits for answers that never come."""
    monkeypatch.setattr(program, "TAKEN_SECS", 0.1)
    bench.to_check()
    bench.press("tab", "enter")
    os.unlink(os.path.join(bench.folder.path, "answers"))
    bench.core = bench.new()
    assert bench.s.where == "language"
    assert not bench.folder.text("said")
    assert "/dev/sdb" in bench.guard.freed


def test_a_disk_that_the_installer_closed_later_is_opened_again_too(bench):
    bench.to_check()
    bench.guard.why = "marks"
    bench.press("tab", "enter")
    bench.folder.write("shut-later", "/dev/sdq:11\n/dev/sdr:11\n")
    bench.press("enter")
    assert {"/dev/sdq", "/dev/sdr"} <= set(bench.guard.freed)
    assert not bench.folder.text("shut-later")


def test_it_ends_after_the_answers_and_never_says_yes(bench):
    bench.to_check()
    bench.press("tab", "enter")
    os.unlink(os.path.join(bench.folder.path, "answers"))  # the installer took them
    bench.folder.write("used", "/dev/sda 1111AAAA\n")
    bench.core = bench.new()
    assert bench.s.where == "work"
    assert pages.chosen(bench.s).id == ssd().id
    bench.folder.write("ask", "1 /dev/sda 1111AAAA\n")
    bench.core.tick()
    assert (bench.s.where, bench.s.why) == ("stopped", "again")
    assert not bench.folder.text("yes")
    bench.press("enter")
    assert bench.folder.text("no") == "1\n"


def test_it_ends_after_the_first_write_and_still_knows_the_disk(bench):
    bench.to_check(encrypt=True)
    bench.press("tab", "enter")
    bench.folder.write("ask", "1 /dev/sda 1111AAAA\n")
    bench.core.tick()
    bench.folder.write("marks", "checked ok\ndisk\nwritten\n")
    bench.core = bench.new()
    assert bench.s.erased
    bench.folder.write("ask", "2 /dev/sda 1111AAAA\n")
    bench.core.tick()
    assert bench.folder.text("yes") == "2\n"
    bench.found[0] = Disk("/dev/sda", "ata-Else", "ELSE", "Else", 250 * GB, sum="one")
    bench.folder.write("ask", "3 /dev/sda 1111AAAA\n")
    bench.core.tick()
    assert bench.s.where == "stuck"
    assert bench.folder.text("yes") == "2\n"


@pytest.mark.parametrize("after_write", [False, True])
def test_a_replaced_disk_with_the_same_identity_cannot_receive_a_write(bench, after_write):
    bench.to_check(encrypt=True)
    bench.press("tab", "enter")
    if after_write:
        bench.folder.write("ask", "1 /dev/sda 1111AAAA\n")
        bench.core.tick()
        bench.folder.write("marks", "checked ok\ndisk\nwritten\n")
        bench.core = bench.new()  # the saved sequence still applies after a restart of the questions
    bench.guard.seq += 1
    bench.folder.write("ask", "2 /dev/sda 1111AAAA\n")
    bench.core.tick()
    assert bench.s.where == ("stuck" if after_write else "stopped")
    assert bench.folder.text("yes") != "2\n"


def test_recheck_the_target_after_protecting_other_disks(bench):
    bench.to_check()
    bench.press("tab", "enter")
    real = bench.guard.shut

    def swap(dev):
        bench.guard.seq += 1
        return real(dev)

    bench.guard.shut = swap
    bench.folder.write("ask", "1 /dev/sda 1111AAAA\n")
    bench.core.tick()
    assert (bench.s.where, bench.s.why) == ("stopped", "other")
    assert not bench.folder.text("yes")


def test_an_old_question_is_not_answered_twice(bench):
    bench.folder.write("ask", "4 /dev/sda 1111AAAA\n")
    bench.folder.write("no", "4\n")
    assert handover.Folder(bench.folder.path).ask() == ("", "")


# --- the stick, the end


def test_a_bad_stick_shows_at_once_and_only_switches_off(bench):
    bench.folder.write("marks", "checked 11\n")
    bench.core.tick()
    assert bench.s.where == "refused"
    bench.press("enter")
    assert bench.folder.text("end") == "off\n"


def test_an_image_somebody_built_is_asked_about_with_off_first(bench):
    bench.folder.write("marks", "checked 14\n")
    bench.core.tick()
    assert bench.s.where == "language"  # not in the middle of a question
    bench.press("enter")
    assert (bench.s.where, bench.s.focus) == ("own", "off")
    bench.press("tab", "enter")
    assert bench.s.where == "disk"
    assert bench.folder.text("accept") == "go\n"


def test_an_image_somebody_built_while_the_answers_wait(bench):
    bench.to_check()
    bench.press("tab", "enter")
    bench.folder.write("marks", "checked 14\n")
    bench.core.tick()
    assert bench.s.where == "own"
    bench.press("tab", "enter")
    assert bench.s.where == "work"


def test_the_steps_the_end_and_the_restart(bench):
    bench.to_check()
    bench.press("tab", "enter")
    bench.folder.write("marks", "checked ok\ndisk\nwritten\ncopy\nshare 620\npart of a li")
    bench.core.tick()
    assert (bench.s.at, bench.s.copied, bench.s.erased) == ("copy", 0.62, True)
    bench.folder.write("marks", "checked ok\ndisk\nwritten\ncopy\nshare 620\nstart\nrestart\ndone\n")
    bench.core.tick()
    assert bench.s.where == "done"
    bench.now += 4
    bench.core.tick()
    assert bench.s.left == 6
    assert not bench.folder.text("end")
    bench.now += 7
    bench.core.tick()
    assert bench.folder.text("end") == "restart\n"


def test_an_error_of_the_installer_is_shown(bench):
    bench.to_check()
    bench.press("tab", "enter")
    bench.folder.write("marks", "checked ok\ndisk\nwritten\ncopy\nfailed damaged\n")
    bench.core.tick()
    assert bench.s.where == "stuck"
    assert "whole" in pages.page(bench.s)["blocks"][0]["head"]
    bench.press("enter")
    assert bench.core.details


# --- words and text


def test_every_word_is_there_in_every_language():
    fill = {"address": "a", "code": "c", "name": "n", "n": 1, "serial": "s", "has": "h", "why": "w", "ends": "e"}
    for key, all_of in words._W.items():
        assert len(all_of) == len(words.LANGUAGES), key
        assert all(all_of), key
        for code, _name in words.LANGUAGES:
            assert "{" not in words.say(key, code, **fill), key


def every_page():
    found = [ssd(), windows(), pool(0), pool(1)]
    for where in pages.PAGES:
        for more in ({}, {"encrypt": True, "passphrase": "x"}):
            for listed in (found, [pool(0)], None):
                a = Answers(disk=ssd().id, shown="one", password=PASSWORD, **more)
                yield pages.State(
                    a=a, disks=listed, where=where, address="192.0.2.20", code="K7P4QX", why="gone", stick="11"
                )


@pytest.mark.parametrize("language", [code for code, _name in words.LANGUAGES])
def test_every_page_as_text(language):
    for s in every_page():
        s.a.language = language
        s.focus = (pages.places(pages.page(s)) or [""])[0]
        lines = as_text.text(pages.page(s))
        assert len(lines) <= 25
        assert all(len(line) < 80 for line in lines)
        assert PASSWORD not in "\n".join(lines)
        "".join(lines).encode("cp437")
        assert not s.focus or any(line.startswith("> ") for line in lines), (s.where, s.focus)


def test_keys_from_a_console_and_a_serial_line():
    assert program.keys("a\t\x1b[Z\x1b[A\r\x7f\x1b[[B\x1b[13~ß\x1b[200~") == [
        "a",
        "tab",
        "shift-tab",
        "up",
        "enter",
        "wipe",
        "f2",
        "f3",
        "ß",
    ]


# --- the phone's answers, as if a stranger had sent them


def at(bench, where):
    bench.s.phone = True
    bench.core.talk.go(where)
    return bench.core.talk


def test_a_phone_cannot_name_a_disk_that_was_not_offered(bench):
    talk = at(bench, "disk")
    before = bench.s.a.disk
    for disk in ("", "/dev/sdb", "sdb", pool(0).id, "ata-Nobody", "../../sda"):
        assert talk.phone({"do": "disk", "disk": disk}) == ("", True)
        assert (bench.s.where, bench.s.a.disk) == ("disk", before)
    assert talk.phone({"do": "disk", "disk": windows().id}) == ("", False)
    assert (bench.s.where, bench.s.a.disk, bench.s.a.shown) == ("name", windows().id, "two")


@pytest.mark.parametrize(
    "form",
    [
        None,
        [],
        "x",
        {"do": 1},
        {"do": "disk", "sum": "two"},
        {"do": "disk", "disk": "x" * 129},
        {"do": "check"},
        {"do": "work"},
        {"do": "erase"},
        {},
    ],
)
def test_a_phone_sends_what_does_not_belong_here(bench, form):
    talk = at(bench, "disk")
    before = repr(bench.s)
    assert talk.phone(form)[0] == ""
    assert repr(bench.s) == before


def test_a_phone_that_was_sent_away_changes_nothing(bench):
    talk = at(bench, "disk")
    bench.press("x")
    assert not bench.s.phone
    assert bench.core.phones.token == ""
    assert talk.phone({"do": "disk", "disk": windows().id}) == ("", True)
    assert bench.s.a.disk == ssd().id


def test_what_was_typed_never_goes_back_to_a_phone(bench):
    talk = at(bench, "name")
    assert talk.phone({"do": "name", "name": "Den", "password": PASSWORD, "password2": "other"}) == ("", True)
    assert bench.s.a.name == "den"
    for where in pages.PAGES:
        bench.s.where = where
        assert PASSWORD not in repr(phone_side.view(bench.s, True)), where


def test_a_phone_goes_the_whole_way(bench):
    talk = at(bench, "language")
    assert talk.phone({"do": "language", "language": "fr", "keyboard": "be"}) == ("keyboard", False)
    assert talk.phone({"do": "language", "language": "fr", "keyboard": "be"}) == (
        "",
        False,
    )  # sent twice: the page has gone on
    talk.phone({"do": "disk", "disk": ssd().id, "encrypt": "1", "passphrase": PASSWORD, "passphrase2": PASSWORD})
    talk.phone({"do": "name", "name": "den", "password": PASSWORD, "password2": PASSWORD})
    assert bench.s.where == "check"
    what, wrong = talk.phone({"do": "check", "sum": phone_side.view(bench.s)["sum"]})
    assert (what, wrong) == ("erase", False)
    bench.core.do(what)
    assert bench.answers()["name"] == "den"


# --- the steps inside Debian's installer: own.sh itself

LIBRARY = """
db_set() {
  if grep -qsx "$1" "$KIBOTO_INSTALLER_ROOT/unknown"; then return 10; fi
  printf '%s=%s\\n' "$1" "$2" >> "$KIBOTO_INSTALLER_ROOT/debconf"
}
db_fset() { :; }
db_register() { echo "registered $2" >> "$KIBOTO_INSTALLER_ROOT/debconf"; : > "$KIBOTO_INSTALLER_ROOT/unknown"; }
"""


@pytest.fixture
def installer(tmp_path):
    root = tmp_path / "root"
    for folder in ("proc", "usr/share/debconf", "usr/lib/kiboto", "var/log", "etc", "bin", "dev"):
        (root / folder).mkdir(parents=True)
    (root / "var/lib/kiboto-own").mkdir(parents=True, mode=0o700)
    (root / "proc/cmdline").write_text("BOOT_IMAGE=/vmlinuz vga=788 kiboto/face=own --- quiet\n")
    (root / "usr/share/debconf/confmodule").write_text(LIBRARY)
    (root / "etc/hosts").write_text("127.0.0.1\tlocalhost\n127.0.1.1\tkiboto\n")
    (root / "bin/parted_devices").write_text(
        "#!/bin/sh\nprintf '/dev/sda\\t1\\tOne\\n/dev/sdb\\t2\\tTwo\\n/dev/sdab\\t3\\tMore\\n'\n"
    )
    (root / "bin/parted_devices").chmod(0o755)
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("logger", "udevadm", "modprobe", "hostname", "poweroff", "chvt", "chroot"):
        (tools / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{tmp_path}/said"\n')
        (tools / name).chmod(0o755)
    env = {
        "PATH": f"{tools}:{os.environ['PATH']}",
        "OWN": str(OWN),
        "KIBOTO_INSTALLER_ROOT": str(root),
        "KIBOTO_TARGET": str(tmp_path / "target"),
    }
    started = []

    def step(*args, wait=False, quiet="600", shell="sh"):
        p = subprocess.Popen(
            [shell, str(OWN), *args],
            env={**env, "KIBOTO_QUIET": quiet},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        started.append(p)
        if wait:
            p.communicate(timeout=20)
        return p

    step.root, step.folder, step.said = root, handover.Folder(str(root / "var/lib/kiboto-own")), tmp_path / "said"
    step.target = tmp_path / "target"
    yield step
    for p in started:
        try:
            os.killpg(p.pid, 9)
        except ProcessLookupError:
            pass
    holder = step.folder.text("holder").strip()
    if holder.isdigit():
        try:
            os.kill(int(holder), 9)
        except ProcessLookupError:
            pass


def until(true, secs=10.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if true():
            return True
        time.sleep(0.05)
    return False


def waits(p, secs=1.5):
    time.sleep(secs)
    return p.poll() is None


def give(folder, **more):
    a = Answers(language="de", keyboard="de", name="den", password=PASSWORD, **more)
    folder.answers(a, ssd(), HASH)


def test_the_start_lets_the_installer_go_on(installer):
    """The installer's step reads what this one prints until nobody holds it open any more."""
    for shell in {"sh", shutil.which("dash") or "sh"}:  # the installer's shell is of dash's kind
        p = installer("start", shell=shell)
        assert p.communicate(timeout=10)[0] == b""
        assert p.returncode == 0
    screen = installer.root / "dev/tty8"
    assert until(lambda: screen.exists() and "getting ready" in screen.read_text())  # from the first moment
    assert until(lambda: installer.said.exists() and "chvt 8" in installer.said.read_text())
    assert until(lambda: screen.read_text() == ".", 20)  # a file keeps only the last print
    marks = pathlib.Path(installer.folder.path) / "marks"
    assert marks.read_text() == ""
    marks.write_text("checked ok\n")  # all it needs is there, and the system still can't be opened
    said = installer.root / "dev/tty9"
    assert until(lambda: said.exists() and "Install Kiboto" in said.read_text(), 60)


def test_why_it_ended_is_in_the_log_without_anything_that_was_typed(installer):
    installer.folder.write(
        "log",
        f'''kiboto: disks: 4, of which can be used: 2
Traceback (most recent call last):
  File "/x/backend/os_installer/flow.py", line 12, in typed
    raise ValueError("{PASSWORD}")
ValueError: {PASSWORD}
KeyboardInterrupt
{PASSWORD}
''',
    )
    text = OWN.read_text()
    part = text[text.index("\nwhy() {") : text.index("\n# Nothing more can be shown")]
    assert "-C /tmp/own" in text  # Debian unmounts every folder nobody is in before the last page
    run = f"D={installer.folder.path}\nsay() {{ printf '%s\\n' \"$*\"; }}\n{part}\nwhy\n"
    said = subprocess.run(["sh", "-c", run], capture_output=True, text=True, check=True).stdout
    assert said.splitlines() == [
        "its log: kiboto: disks: 4, of which can be used: 2",
        "its log: /x/backend/os_installer/flow.py:12",
        "its log: ValueError",
        "its log: KeyboardInterrupt",
    ]


def test_the_steps_do_nothing_for_every_other_entry(installer):
    (installer.root / "proc/cmdline").write_text("vga=788 --- quiet kiboto/face=ownx\n")
    for step in ("start", "answers", "guard", "late", "end", "copying", "copied", "mark"):
        assert installer(step, wait=True).returncode == 0, step
    assert installer("on", wait=True).returncode == 1
    assert installer("damaged", wait=True).returncode == 1  # then Debian's own page comes
    assert os.listdir(installer.folder.path) == []


@pytest.mark.parametrize("has_route", [False, True])
def test_the_dhcp_fallback_does_not_tell_apt_a_connected_install_is_offline(installer, has_route):
    routes = "Iface Destination Gateway\neth0 000200C0 00000000\n"
    if has_route:
        routes += "eth0 00000000 010200C0\n"
    (installer.root / "proc/net").mkdir()
    (installer.root / "proc/net/route").write_text(routes)
    give(installer.folder)
    assert installer("answers", wait=True).returncode == 0
    assert ("netcfg/dhcp_options=\n" in (installer.root / "debconf").read_text()) == has_route


def test_partitioning_waits_for_whole_answers(installer):
    p = installer("answers")
    assert waits(p)
    for half in (
        "language de\n",
        "language de\nkeyboard de\nname den\ndisk /dev/sda\nserial 1\nencrypt no\nroot $y$x\npassphrase \n",
    ):
        installer.folder.write("answers", half)
        assert waits(p, 0.8)
    assert not (installer.root / "debconf").exists()
    give(installer.folder)
    assert p.wait(10) == 0
    said = (installer.root / "debconf").read_text()
    assert "partman-auto/disk=/dev/sda\n" in said
    assert "partman-auto/method=regular\n" in said
    assert "grub-installer/bootdev=/dev/sda\n" in said  # not the machine's first disk
    assert "passwd/root-password-crypted=" + HASH in said
    assert "passphrase" not in said
    assert not installer.folder.text("answers")  # used up
    assert (installer.root / "etc/hostname").read_text() == "den\n"
    assert "127.0.1.1\tden\n" in (installer.root / "etc/hosts").read_text()
    # and a second time, after encryption was set up, it does not wait
    assert installer("answers", wait=True).returncode == 0


@pytest.mark.parametrize(
    ("line", "other"),
    [("disk /dev/sda", "disk /dev/sda /dev/sdb"), ("disk /dev/sda", "disk /etc/passwd"), ("disk /dev/sda", "disk /dev/../sda"), ("disk /dev/sda", "disk "),
     ("name den", "name den;reboot"), ("keyboard de", "keyboard ../de"), ("encrypt no", "encrypt yes"), ("encrypt no", "encrypt perhaps"),
     ("root $y$", "root plain"), ("serial 1111AAAA", "serial "), ("name den", "name den\nname box"), ("name den", "else den")],
)  # fmt: skip
def test_answers_that_are_not_right_are_not_used(installer, line, other):
    give(installer.folder)
    said = installer.folder.text("answers")
    assert line in said
    installer.folder.write("answers", said.replace(line, other))
    p = installer("answers")
    assert until(lambda: not installer.folder.text("answers"))
    assert waits(p, 0.5)
    assert not (installer.root / "debconf").exists()


@pytest.mark.parametrize("passphrase", ["a  b\\c $HOME `id` \"q\" 'z' %s *", "-n -e x\\n%", "#=:;&|<>()[]{}~^"])
def test_a_passphrase_of_any_signs_arrives_as_typed(installer, passphrase):
    give(installer.folder, encrypt=True, passphrase=passphrase)
    assert installer("answers", wait=True).returncode == 0
    said = (installer.root / "debconf").read_text()
    assert f"partman-crypto/passphrase={passphrase}\npartman-crypto/passphrase-again={passphrase}\n" in said
    assert "partman-auto/method=crypto\n" in said
    assert "some_device_crypto" in said
    assert passphrase not in installer.said.read_text()  # nor into the log or another program's arguments


def test_a_passphrase_is_never_kept_under_a_question_made_up_for_it(installer):
    (installer.root / "unknown").write_text("partman-crypto/passphrase\n")
    give(installer.folder, encrypt=True, passphrase="more than twelve signs")
    p = installer("answers")
    assert until(lambda: "failed installer" in installer.folder.text("marks"))
    assert waits(p, 0.5)
    assert "more than" not in (installer.root / "debconf").read_text()
    assert not installer.folder.text("used")


def test_another_question_that_is_not_there_yet_is_made(installer):
    (installer.root / "unknown").write_text("partman-auto/disk\n")
    give(installer.folder)
    assert installer("answers", wait=True).returncode == 0
    said = (installer.root / "debconf").read_text()
    assert "registered partman-auto/disk\npartman-auto/disk=/dev/sda\n" in said


def devices(root):
    """/sys as with encryption and volumes: on sda (chosen), on sdab, and one volume over both."""
    at, cls = root / "sys/devices", root / "sys/class/block"
    cls.mkdir(parents=True)
    for disk in ("sda", "sdb", "sdab"):
        (at / disk / "device").mkdir(parents=True)
        (at / disk / f"{disk}3").mkdir()
        (at / disk / f"{disk}3/partition").write_text("3\n")
        (cls / disk).symlink_to(at / disk)
        (cls / f"{disk}3").symlink_to(at / disk / f"{disk}3")
    for n, (name, on) in enumerate([("sda3_crypt", ["sda3"]), ("kiboto--vg-root", ["dm-0"]), ("sdab3_crypt", ["sdab3"]),
                                    ("both", ["dm-0", "sdab3"]), ("nothing", []), ("gone", ["sdq1"])]):  # fmt: skip
        dm = at / f"dm-{n}"
        (dm / "slaves").mkdir(parents=True)
        (dm / "dm").mkdir()
        (dm / "dm/name").write_text(name + "\n")
        for lower in on:
            (dm / "slaves" / lower).symlink_to(cls / lower)
        (cls / dm.name).symlink_to(dm)


ON_IT = ["/dev/mapper/sda3_crypt", "/dev/mapper/kiboto--vg-root"]
NOT_ON_IT = ["/dev/mapper/sdab3_crypt", "/dev/mapper/both", "/dev/mapper/nothing", "/dev/mapper/gone", "/dev/mapper/unknown", "/dev/mapper/",
             "/dev/sdb", "/dev/sda3", "/dev/sdab", "/dev/dm-0", "/dev/loop0", ""]  # fmt: skip
SHELLS = sorted({"sh", shutil.which("dash") or "sh"})  # the installer's shell is of dash's kind


def partitioner_has(installer, *devs):
    shutil.rmtree(installer.root / "var/lib/partman/devices", ignore_errors=True)
    for dev in devs:
        at = installer.root / "var/lib/partman/devices" / (dev.replace("/", "=") or "none")
        at.mkdir(parents=True)
        (at / "device").write_text(dev)


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize(
    ("has", "asks"),
    [(["/dev/sda"], True), (["/dev/sda", *ON_IT], True), ([], False), (ON_IT, False), *((["/dev/sda", d], False) for d in NOT_ON_IT)],
)  # fmt: skip
def test_the_write_is_refused_when_the_partitioner_has_another_disk(installer, has, asks, shell):
    devices(installer.root)
    give(installer.folder)
    installer("answers", wait=True)
    partitioner_has(installer, *has)
    p = installer("guard", shell=shell)
    if asks:
        assert until(lambda: installer.folder.text("ask") == "1 /dev/sda 1111AAAA\n")
    else:
        assert until(lambda: "failed installer" in installer.folder.text("marks"))
        assert not installer.folder.text("ask")
    assert waits(p, 0.5)


def test_a_disk_that_appears_is_noted_so_that_it_can_be_opened_again(installer):
    at = installer.root / "sys/class/block/sdq"
    at.mkdir(parents=True)
    (at / "diskseq").write_text("83\n")
    (at / "ro").write_text("0\n")
    (installer.root / "var/lib/kiboto-own/used").write_text("/dev/sda 1\n")
    installer("shut", "sdq", wait=True)
    assert installer.folder.text("shut-later") == "/dev/sdq:83\n"
    assert "--setro /dev/sdq" in installer.said.read_text()
    (installer.root / "sys/class/block/sdr").mkdir(parents=True)
    (installer.root / "sys/class/block/sdr/ro").write_text("1\n")
    installer("shut", "sdr", wait=True)  # read-only by itself: "look again" must not open it
    assert installer.folder.text("shut-later") == "/dev/sdq:83\n"


@pytest.mark.parametrize("shell", SHELLS)
def test_the_partitioner_only_sees_the_chosen_disk_and_what_lies_on_it(installer, shell):
    """After encryption it lists everything anew, and forgets the volumes for the system when they are missing."""
    devices(installer.root)
    rows = "".join(f"{dev}\t{n}\tA name  of it\tgpt\n" for n, dev in enumerate(["/dev/sda", *ON_IT, *NOT_ON_IT]))
    (installer.root / "rows").write_text(rows)
    (installer.root / "bin/parted_devices").write_text(f'#!/bin/sh\ncat "{installer.root}/rows"\n')
    give(installer.folder)
    installer("answers", wait=True, shell=shell)
    env = {**os.environ, "KIBOTO_INSTALLER_ROOT": str(installer.root)}
    seen = subprocess.run(
        [str(installer.root / "bin/parted_devices")], capture_output=True, text=True, check=True, env=env
    ).stdout
    assert seen == "".join(rows.splitlines(keepends=True)[:3])
    rule = (installer.root / "etc/udev/rules.d/01-kiboto-own.rules").read_text()
    assert 'KERNEL!="sda"' in rule
    assert "own.sh shut %k" in rule
    assert (installer.root / "var/lib/partman/md").exists()
    assert (installer.root / "var/lib/partman/lvm").exists()


def test_the_write_waits_for_the_number_that_was_asked(installer):
    give(installer.folder)
    installer("answers", wait=True)
    partitioner_has(installer, "/dev/sda")
    p = installer("guard")
    assert until(lambda: installer.folder.text("ask") == "1 /dev/sda 1111AAAA\n")
    installer.folder.write("yes", "7\n")
    assert waits(p, 0.8)
    installer.folder.write("yes", "1\n")
    assert p.wait(10) == 0
    p = installer("guard")
    assert until(lambda: installer.folder.text("ask") == "2 /dev/sda 1111AAAA\n")
    assert waits(p, 0.8)  # the first yes is not one for the second write


# Debian's partitioner as far as it matters here: it partitions by itself once, runs its steps, and with
# encryption the first write is two programs deeper. Each says who started it, as /proc does.
PARTMAN = """#!/bin/sh
P=$KIBOTO_INSTALLER_ROOT/proc/$$; mkdir -p "$P"; echo "PPid:	$PPID" > "$P/status"
state=$KIBOTO_INSTALLER_ROOT/var/lib/partman
case ${1:-} in
  "")
    echo begins >> "$KIBOTO_INSTALLER_ROOT/ran"
    mkdir -p "$state/devices/=dev=sda"; : > "$state/loaded-extra"; printf /dev/sda > "$state/devices/=dev=sda/device"
    sh "$OWN" answers </dev/null || exit 10
    [ -e "$state/initial_auto" ] || sh "$0" auto
    : > "$state/initial_auto"
    sh "$OWN" guard || { echo "went on" >> "$KIBOTO_INSTALLER_ROOT/ran"; exit 9; } ;;
  auto) [ ! -e "$KIBOTO_INSTALLER_ROOT/crypto" ] || { sh "$0" deeper; echo "auto went on" >> "$KIBOTO_INSTALLER_ROOT/ran"; } ;;
  deeper) sh "$OWN" guard; echo "deeper went on" >> "$KIBOTO_INSTALLER_ROOT/ran" ;;
esac
"""


@pytest.mark.parametrize("deep", [False, True])
def test_look_at_the_disks_again_starts_the_partitioner_anew(installer, deep):
    real = installer.root / "usr/bin/partman"
    real.parent.mkdir()
    real.write_text(PARTMAN)
    real.chmod(0o755)
    if deep:
        (installer.root / "crypto").touch()
    ran = installer.root / "ran"
    p = installer("partman")
    give(installer.folder)
    assert until(lambda: installer.folder.text("ask").startswith("1 "))
    installer.folder.write("no", "1\n")
    assert until(lambda: ran.read_text() == "begins\nbegins\n")  # nothing between went on
    assert waits(p, 0.8)
    assert ran.read_text() == "begins\nbegins\n"
    assert not (installer.root / "var/lib/partman/initial_auto").exists()  # it partitions by itself again
    assert not installer.folder.text("used")
    give(installer.folder)
    for n in ("2", "3") if deep else ("2",):
        assert until(lambda n=n: installer.folder.text("ask").startswith(f"{n} ")), n
        installer.folder.write("yes", f"{n}\n")
    assert p.wait(10) == 0
    text = (installer.root / "debconf").read_text()
    for question in ("partman/confirm", "partman/confirm_nooverwrite", "partman-lvm/confirm"):  # Debian forgets them
        assert text.count(f"{question}=true\n") == 2


def test_a_partitioner_that_can_not_begin_anew_stays_stopped(installer):
    give(installer.folder)
    installer("answers", wait=True)
    partitioner_has(installer, "/dev/sda")
    p = installer("guard")
    assert until(lambda: installer.folder.text("ask").startswith("1 "))
    installer.folder.write("no", "1\n")
    assert until(lambda: "failed installer\n" in installer.folder.text("marks"))
    assert waits(p, 0.8)


def test_after_the_first_write_nothing_begins_anew(installer):
    """The disk is erased: "stopped before anything was written" would not be true any more."""
    give(installer.folder)
    installer("answers", wait=True)
    partitioner_has(installer, "/dev/sda")
    installer.folder.write("yes", "1\n")
    assert installer("guard", wait=True).returncode == 0
    p = installer("guard")
    installer.folder.write("no", "2\n")
    assert until(lambda: installer.folder.text("marks").endswith("written\nfailed installer\n"))
    assert waits(p, 0.5)
    assert installer.folder.text("used")
    assert not installer.folder.text("again")


@pytest.mark.parametrize("shell", SHELLS)
def test_without_a_page_plain_lines_say_how_it_stands(installer, shell):
    """The questions can't be shown any more: what was allowed goes on, and every end is told."""
    text = OWN.read_text()
    code = text[: text.index("\nstep=${1:-}")] + "\ntty=tty8; sorry\n"

    def sorry():
        run = {"KIBOTO_INSTALLER_ROOT": str(installer.root), "PATH": f"{installer.said.parent}/tools:{os.environ['PATH']}"}  # fmt: skip
        subprocess.run([shell, "-c", code], check=True, env=run)
        return (installer.root / "dev/tty9").read_text()

    (installer.root / "var/lib/kiboto-own/marks").write_text("checked ok\n")
    assert 'Restart it and choose "Install Kiboto"' in sorry()
    installer("mark", "written", wait=True)
    assert "restarts the machine when it is done" in sorry()
    give(installer.folder)
    installer("answers", wait=True)
    partitioner_has(installer, "/dev/sda")
    p = installer("guard")  # encryption's second write, and nobody there to say yes
    said = installer.root / "dev/tty9"
    assert until(lambda: "erased already" in said.read_text())
    assert waits(p, 0.5)
    assert installer("end", wait=True).returncode == 0  # one that got through restarts without being asked


def test_debians_partitioner_runs_as_it_is_for_every_other_entry(installer):
    (installer.root / "proc/cmdline").write_text("vga=788 --- quiet\n")
    real = installer.root / "usr/bin/partman"
    real.parent.mkdir()
    real.write_text('#!/bin/sh\necho "its $1"; exit 10\n')
    real.chmod(0o755)
    p = installer("partman", "own", wait=True)
    assert p.returncode == 10


def test_the_installers_own_log_says_how_far_it_is_and_what_went_wrong(installer):
    log = installer.root / "var/log/syslog"
    log.write_text("main-menu[300]: INFO: Menu item 'partman-base' selected\n")
    marks = lambda: installer.folder.text("marks").splitlines()  # noqa: E731
    p = installer("watch")
    with log.open("a") as f:
        f.write("main-menu[300]: INFO: Menu item 'pkgsel' selected\n")
    assert until(lambda: marks() == ["start", "share 150"])
    with log.open("a") as f:
        f.write("main-menu[300]: WARNING **: Menu item 'pkgsel' failed.\n")
    assert until(lambda: marks()[2:] == ["failed installer"])
    assert waits(p)
    assert len(marks()) == 3  # told once
    with log.open("a") as f:
        f.write("main-menu[300]: WARNING **: Menu item 'pkgsel' failed.\n")
    assert until(lambda: marks()[3:] == ["failed installer"])  # and the next one too
    installer.folder.write("end", "off\n")
    assert p.wait(10) == 0
    assert "poweroff" in installer.said.read_text()


def test_an_installer_that_stands_still_is_told(installer):
    """Debian shows its own errors on a console nobody looks at."""
    (installer.root / "var/log/syslog").write_text("something\n")
    p = installer("watch", quiet="3")
    time.sleep(6)
    assert not installer.folder.text("marks")  # a person reads the questions: that takes as long as it takes
    installer.folder.write("used", "/dev/sda SER1\n")
    installer.folder.write("number", "1\n")
    time.sleep(6)
    assert not installer.folder.text("marks")  # nor while the disk is looked at once more
    installer.folder.write("yes", "1\n")
    assert until(lambda: "failed installer\n" in installer.folder.text("marks"))
    assert p.poll() is None


def test_a_failed_udev_reload_blocks_the_partitioner(installer):
    (installer.root.parent / "tools/udevadm").write_text("#!/bin/sh\nexit 1\n")
    give(installer.folder, encrypt=False)
    p = installer("answers")
    assert until(lambda: "failed installer" in installer.folder.text("marks"))
    assert waits(p, 0.5)
    assert not installer.folder.text("used")


def test_a_hidden_prompt_before_answers_are_taken_is_detected(installer):
    (installer.root / "var/log/syslog").write_text("waiting\n")
    installer.folder.write("said", "answered")
    installer.folder.write("marks", "checked 14\n")
    p = installer("watch", quiet="1")
    assert waits(p, 2.2)
    assert "failed" not in installer.folder.text("marks")
    installer.folder.write("accept", "go\n")
    assert until(lambda: "failed installer" in installer.folder.text("marks"))


def test_a_write_nobody_was_asked_about_never_goes_on(installer):
    p = installer("guard")
    assert waits(p)
    installer.folder.write("yes", "1\n")
    assert waits(p, 0.8)


def test_the_check_of_the_stick_is_told(installer):
    steps = installer.root / "usr/lib/kiboto/os-image.sh"
    steps.write_text('[ "$1" = before ] && exit 0\n')
    assert installer("checked", wait=True).returncode == 0
    assert installer.folder.text("marks") == "checked ok\n"
    for code, told in ((11, "11"), (12, "12"), (13, "13"), (1, "13"), (127, "13")):
        os.unlink(os.path.join(installer.folder.path, "marks"))
        steps.write_text(f"exit {code}\n")
        p = installer("checked")
        assert until(lambda told=told: installer.folder.text("marks") == f"checked {told}\n"), code
        assert waits(p, 0.5)
    os.unlink(os.path.join(installer.folder.path, "marks"))
    steps.write_text('[ "$1" = accept ] || exit 14\n')
    p = installer("checked")
    assert waits(p, 0.8)
    installer.folder.write("accept", "go\n")
    assert p.wait(10) == 0
    assert installer.folder.text("marks") == "checked 14\nchecked ok\n"


def test_the_end_waits_for_a_word(installer):
    p = installer("end")
    assert waits(p, 0.8)
    assert installer.folder.text("marks") == "restart\ndone\n"
    installer.folder.write("end", "off\n")
    assert p.wait(10) == 0
    assert "debian-installer/exit/poweroff=true\n" in (installer.root / "debconf").read_text()


def test_the_keyboard_reaches_the_new_system(installer):
    (installer.target / "etc/default").mkdir(parents=True)
    installer.folder.write("keyboard", "de\n")
    assert installer("late", wait=True).returncode == 0
    assert 'XKBLAYOUT="de"\n' in (installer.target / "etc/default/keyboard").read_text()
    installer.folder.write("keyboard", "")  # a passphrase typed on the wrong keys would not open the disk
    p = installer("late")
    assert until(lambda: installer.folder.text("marks") == "failed installer\n")
    assert waits(p, 0.5)


def test_a_disk_that_appears_later_is_closed_by_name_only(installer):
    (installer.root / "proc/mounts").write_text("/dev/sdz1 /cdrom iso9660 ro 0 0\n")
    (installer.root / "var/lib/kiboto-own/used").write_text("/dev/sda 1\n")
    installer("shut", "sdn", wait=True)
    assert not installer.folder.text("shut-later")  # unknown prior state or disk identity
    assert "chroot " in installer.said.read_text()
    assert "/usr/sbin/blockdev --setro /dev/sdn" in installer.said.read_text()
    for bad in ("sda;id", "../sda", ""):
        assert installer("shut", bad, wait=True).returncode == 1


@pytest.mark.parametrize(
    "dies_at", ["before the answers", "answers half written", "after the answers", "at the question"]
)
def test_wherever_the_program_dies_no_write_goes_on(installer, dies_at):
    """The program is a process of its own here, killed as the kernel does it when memory runs out."""
    code = f"""
import os, sys, time
sys.path.insert(0, {str(ROOT)!r})
from backend.os_installer.handover import Folder
from tests.test_os_installer_flow import give, Bench
at, folder = {dies_at!r}, Folder({installer.folder.path!r})
if at == "answers half written":
    real, os.rename = os.rename, lambda *a: os.kill(os.getpid(), 9)
if at != "before the answers":
    give(folder)
while at == "at the question" and not folder.ask()[0]:
    time.sleep(0.05)
os.kill(os.getpid(), 9)
"""
    face = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT)
    try:
        first = installer("answers")
        if dies_at in ("before the answers", "answers half written"):
            assert face.wait(60) == -9
            assert waits(first, 2)
            assert not (installer.root / "debconf").exists()
            return
        assert first.wait(60) == 0
        partitioner_has(installer, "/dev/sda")
        write = installer("guard")
        assert face.wait(60) == -9
        assert waits(write, 2)
        assert not installer.folder.text("yes")
    finally:
        face.kill()
        face.wait()


def test_the_hash_is_the_systems_own():
    try:
        made = handover.hashed(PASSWORD)
    except OSError:
        pytest.skip("no libcrypt with yescrypt here")
    assert made.startswith("$y$")
    assert made != handover.hashed(PASSWORD)


def start_console(code, *args):
    """The disk and installer checks may have background threads. Start a fresh interpreter on the terminal."""
    import pty

    fd, slave = pty.openpty()
    try:
        child = subprocess.Popen(
            [sys.executable, "-c", code, *args],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            cwd=ROOT,
            start_new_session=True,
        )
    except BaseException:
        os.close(fd)
        raise
    finally:
        os.close(slave)
    return fd, child


def test_the_program_runs_on_a_console(tmp_path):
    """The whole of it on a pseudo terminal, as text: the first page comes, and Tab moves."""
    folder = tmp_path / "own"
    folder.mkdir()
    fd, child = start_console("from backend.os_installer.program import main; main()", str(folder), "", "text")
    seen = b""
    try:
        end = time.monotonic() + 30
        while time.monotonic() < end and b"language do you speak" not in seen:
            if select.select([fd], [], [], 0.5)[0]:
                seen += os.read(fd, 65536)
        assert b"Which language do you speak?" in seen
    finally:
        child.kill()
        child.wait()
        os.close(fd)


def test_the_look_that_fails_offers_no_disk(bench):
    def broken(_stick):
        raise RuntimeError("no")

    bench.core.look = broken
    bench.core.do("look")
    bench.looked(bench.core)
    assert bench.s.disks == []


def test_flow_names_only_what_the_program_knows():
    assert set(flow.SECRETS) == {"passphrase", "passphrase2", "password", "password2"}
    assert disks.LEAST == 16 * GB


@pytest.mark.parametrize("language", ["en", "de", "es", "fr"])
@pytest.mark.parametrize("most", [18, 24])
def test_a_serial_line_of_80_by_24_always_shows_the_marked_line_and_the_keys(bench, language, most):
    s = bench.s
    s.disks = [
        dataclasses.replace(ssd(), id=f"id-{n}", serial=f"SERIAL{n}", model=f"Maker With A Long Name {n}")
        for n in range(12)
    ]
    s.a = dataclasses.replace(s.a, language=language, encrypt=True, disk="id-3", passphrase=PASSWORD, password=PASSWORD)
    for where in ("language", "disk", "name", "check"):
        s.where = where
        for place in pages.places(pages.page(s)):
            s.focus = place
            p = pages.page(s)
            rows = as_text.text(p, 80, most)
            assert len(rows) <= most
            assert all(len(row) < 80 for row in rows)
            assert rows[0].startswith("Kiboto")
            assert sum(row.startswith("> ") for row in rows) == 1
            assert rows[-1] == as_text.plain(p["keys"])


@pytest.mark.parametrize("built", ["", "at once", "during the questions"])
def test_the_check_in_a_virtual_machine_finds_its_way_through_the_pages(tmp_path, built):
    """scripts/own_questions.py against the program itself, over a socket that stands for the serial line. The
    image it runs with is never a release: "Kiboto did not make this install image" is answered on the way."""
    import socket

    folder = tmp_path / "own"
    folder.mkdir()
    (folder / "marks").write_text("checked 14\n" if built == "at once" else "")
    if built == "during the questions":
        threading.Timer(6, lambda: (folder / "marks").write_text("checked 14\n")).start()
    code = "import sys; from tests.test_os_installer_flow import console_with_disks as go; go(sys.argv[1])"
    fd, child = start_console(code, str(folder))
    at = f"/tmp/kb-own-{os.getpid()}.sock"
    door = socket.socket(socket.AF_UNIX)
    door.bind(at)
    door.listen(1)
    over = threading.Event()

    def carry():
        line, _ = door.accept()
        with line:
            while not over.is_set():
                for one in select.select([fd, line], [], [], 0.1)[0]:
                    try:
                        data = os.read(fd, 65536) if one is fd else line.recv(65536)
                        line.sendall(data) if one is fd else os.write(fd, data)
                    except OSError:
                        return

    bridge = threading.Thread(target=carry, daemon=True)
    bridge.start()
    try:
        run = subprocess.run(
            [sys.executable, str(ROOT / "scripts/own_questions.py"), at, "--disk", "BBBB", "--luks", "--until", "work", "--wait", "40"],
            input=f"{PASSWORD}\nmore than twelve signs\n", capture_output=True, text=True, timeout=120, check=False,
        )  # fmt: skip
    finally:
        over.set()
        child.kill()
        child.wait()
        door.close()
        bridge.join(1)
        os.close(fd)
        os.unlink(at)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "Maker Two, 500 GB" in run.stdout
    assert run.stdout.count("Install anyway") == bool(built)
    assert (folder / "accept").exists() == bool(built)
    assert PASSWORD not in run.stdout + run.stderr
    said = (folder / "answers").read_text()
    assert "\ndisk /dev/sdb\nserial 2222BBBB\nencrypt yes\n" in said
    assert "\npassphrase more than twelve signs\nwhole yes\n" in said


def console_with_disks(folder):
    guard = Guard()
    guard.there = lambda: [ssd(), windows(), pool(0)]
    core = program.Core(
        handover.Folder(folder),
        "",
        look=lambda _stick: guard.there(),
        guard=guard,
        hash_of=lambda _p: HASH,
    )
    program.run(core, program.Console(0, False))


def test_an_arrow_key_that_comes_in_pieces_is_not_esc():
    here, there = os.pipe()
    threading.Thread(
        target=lambda: [os.write(there, sign) or time.sleep(0.03) for sign in (b"\x1b", b"[", b"B")]
    ).start()
    assert program.keys(program.typed_at(here)) == ["down"]
    os.write(there, b"\x1b")
    assert program.keys(program.typed_at(here)) == ["esc"]
    os.close(here)
    os.close(there)


@pytest.mark.parametrize("about", ["/dev/sdb 2222BBBB", "/dev/sda 2222BBBB", "/dev/sda", ""])
def test_a_partitioner_that_was_given_another_disk_gets_no_answer(bench, about):
    """Whatever happened to the answers on their way: the disk that is written to is the one from the page."""
    bench.to_check()
    bench.press("tab", "enter")
    bench.folder.write("ask", f"1 {about}\n")
    bench.core.tick()
    assert bench.s.where == "stopped"
    assert not bench.s.erased
    assert not bench.folder.text("yes")


def test_a_later_write_to_another_disk_gets_no_answer_either(bench):
    bench.to_check()
    bench.press("tab", "enter")
    bench.folder.write("ask", "1 /dev/sda 1111AAAA\n")
    bench.core.tick()
    assert bench.folder.text("yes") == "1\n"
    bench.folder.write("ask", "2 /dev/sdb 2222BBBB\n")
    bench.core.tick()
    assert bench.s.where == "stuck"
    assert bench.folder.text("yes") == "1\n"


def test_as_text_the_pages_read_as_sentences_and_name_nothing_to_scan():
    s = pages.State(a=Answers(), disks=[ssd()], where="language", address="192.0.2.20", code="K7P4QX")
    page = " ".join(as_text.text(pages.page(s), 80, 24))
    assert "Open 192.0.2.20 at home, then type K7P4QX." in page
    assert "Scan" not in page
    s.a.disk, s.where, s.why = s.disks[0].id, "stopped", "other"
    page = " ".join(" ".join(as_text.text(pages.page(s), 80, 24)).split())
    assert "The chosen disk: " in page
    assert ". Another disk is in its place now." in page


@pytest.mark.parametrize("lang", ["en", "de", "es", "fr", "zh"])
def test_a_disk_cut_off_while_installing_is_explained_and_not_offered(lang):
    cut = dataclasses.replace(ssd(), why="pool", ours=True)
    s = pages.State(a=Answers(language=lang), disks=[cut], where="disk")
    page = pages.page(s)
    said = page["blocks"][0]
    assert not said["rows"][0]["id"]
    assert "AAAA" in said["say"]
    assert "Install Kiboto" in said["say"]
    if lang == "en":
        assert "an installation that was cut off" in said["say"]
        assert "erases the whole disk" in said["say"]


def test_a_late_udev_change_after_rollback_does_not_close_other_disks(installer):
    """Once guard removes used on rollback, a late BLKROSET change uevent must not re-lock disks."""
    (installer.root / "sys/class/block/sdb").mkdir(parents=True)
    (installer.root / "sys/class/block/sdb/ro").write_text("0\n")
    (installer.root / "sys/class/block/sdb/diskseq").write_text("7\n")
    p = installer("shut", "sdb", wait=True)
    assert p.returncode == 0
    assert not installer.said.exists() or "blockdev" not in installer.said.read_text()
    assert installer.folder.text("shut-later") == ""


def test_below_recommended_disk_size_warns_in_all_languages():
    assert disks.LEAST == 16 * GB
    assert disks.RECOMMENDED == 64 * GB
    small_ok = disks.Disk(dev="/dev/vda", id="virtio-SMALL", serial="SMALL", model="Disk", size=32 * GB, has="empty")
    small_files = disks.Disk(dev="/dev/vdd", id="virtio-FILES", serial="FILES", model="Disk", size=32 * GB, has="files")
    big_ok = disks.Disk(dev="/dev/vdb", id="virtio-BIG", serial="BIG", model="Disk", size=64 * GB, has="empty")
    refused = disks.Disk(dev="/dev/vdc", id="virtio-TINY", serial="TINY", model="Disk", size=8 * GB, why="small")
    assert small_ok.below_recommended is True and small_ok.best is False
    assert big_ok.below_recommended is False and big_ok.best is True
    for lang, _name in words.LANGUAGES:
        expected = words.say("small_recommended", lang)
        # on_it() stays strictly content-only (keeps gone() grammar and _others() clean)
        assert expected not in pages.on_it(small_ok, lang)
        assert expected not in pages.on_it(small_files, lang)
        st = pages.State(
            a=pages.given.Answers(language=lang, disk=big_ok.id), disks=[big_ok, small_ok, small_files, refused]
        )
        small_row = pages._row(st, [small_ok])
        big_row = pages._row(st, [big_ok])
        refused_row = pages._row(st, [refused])
        assert any(expected in part[0] for part in small_row["under"])
        assert small_row["tag"][0] != words.say("tag_best", lang)
        assert not any(expected in part[0] for part in big_row["under"])
        assert big_row["tag"][0] == words.say("tag_best", lang)
        assert not any(expected in part[0] for part in refused_row["under"])
        # Secondary untouched disks in _others() never show the system-disk size warning
        others = pages._others(st, 5)
        assert not any(expected in row[1] for row in others)
        # gone() appends the size warning cleanly after the grammatical sentence
        gone_files = pages.gone(st, small_files)["say"]
        base_files = words.say("all_goes", lang, has=pages.on_it(small_files, lang))
        assert gone_files.startswith(base_files[:1].upper() + base_files[1:])
        assert expected in gone_files
        assert expected not in pages.gone(st, big_ok)["say"]
