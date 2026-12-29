"""Kiboto OS: the program that draws the machine's own screen (backend/machine_screen)."""

import json
import os
import pty
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.machine_screen import draw, here, qr, words
from backend.services import screen_program as main

FIRST = {
    "title": "Kiboto is ready to be set up.",
    "sub": "Sign in with the code to begin.",
    "mood": "idle",
    "light": "a",
    "bays": [["8 TB", "drive"], ["Free", "free"], ["Kiboto", "sys"]],
    "lead": main.AT_HOME,
    "name": "kiboto.local:8082",
    "or_address": "192.0.2.20:8082",
    "scan": qr.encode("https://192.0.2.20:8082"),
    "rows": [["disk", "Storage", "Not set up yet"], ["net", "Network", "By cable, 2.5 Gb/s"]],
    "boxes": [{"edge": "teal", "lines": [["Sign in", "head"], ["XXXX-XXXX-XXXX", "code"], ["Then", "small"]]}],
    "note": "",
    "keys": [["H", "Help and repair"], ["R", "Restart"]],
}
KIBOTO = {k: FIRST[k] for k in ("title", "sub", "mood", "light", "bays", "boxes", "note")} | {
    "rows": [["disk", "Storage", "Not set up yet"], ["shield", "Last backup", "None yet"]],
    "address": "kiboto.local",
    "port": 8082,
    "scheme": "https",
    "stay_lit": False,
}


# --- the code to scan ----------------------------------------------------------------------------
def read_code(grid):
    """Reads a code back as a phone does: the format, the mask, the bytes in their order, the length."""
    n = len(grid)
    bits = [grid[8][c] for c in (0, 1, 2, 3, 4, 5, 7, 8)] + [grid[r][8] for r in (7, 5, 4, 3, 2, 1, 0)]
    word = int("".join(map(str, bits)), 2) ^ 0x5412
    level, mask = word >> 13, word >> 10 & 7
    _, taken = qr._marks((n - 17) // 4)
    out, up, col = "", True, n - 1
    while col > 0:
        col -= col == 6
        for r in range(n - 1, -1, -1) if up else range(n):
            for c in (col, col - 1):
                if not taken[r][c]:
                    out += str(grid[r][c] ^ int(qr.MASKS[mask](r, c)))
        up, col = not up, col - 2
    data = [int(out[i : i + 8], 2) for i in range(0, len(out) - 7, 8)]
    blocks = qr.SIZES[(n - 17) // 4][1]
    joined = [data[i * len(blocks) + b] for b in range(len(blocks)) for i in range(blocks[0])]
    text = "".join(f"{b:08b}" for b in joined)
    size = int(text[4:12], 2)
    return level, text[:4], bytes(int(text[12 + 8 * i : 20 + 8 * i], 2) for i in range(size)).decode()


@pytest.mark.parametrize("size", [10, 14, 15, 26, 28, 42, 44, 62, 63, 84])
def test_a_code_reads_back_as_its_address(size):
    text = ("https://192.0.2.20:8082/" + "a" * 80)[:size]
    grid = qr.encode(text)
    assert read_code(grid) == (0, "0100", text)  # level M, bytes
    corner = [[1] * 7, [1, 0, 0, 0, 0, 0, 1], [1, 0, 1, 1, 1, 0, 1]]
    assert [row[:7] for row in grid[:3]] == corner and [row[-7:] for row in grid[:3]] == corner


def test_an_address_that_does_not_fit_is_refused():
    with pytest.raises(ValueError):
        qr.encode("a" * 85)


def test_the_error_correction_is_the_standards_own():
    # the worked example of ISO/IEC 18004 (version 1-M, "01234567")
    data = [16, 32, 12, 86, 97, 128, 236, 17, 236, 17, 236, 17, 236, 17, 236, 17]
    assert qr._correction(data, 10) == [165, 36, 212, 193, 237, 54, 199, 135, 44, 85]


# --- words ---------------------------------------------------------------------------------------
def test_times_and_sizes_in_words():
    import time

    now = time.mktime((2026, 12, 28, 14, 0, 0, 0, 0, -1))
    assert words.when(now - 11 * 3600, now) == "Today at 03:00"
    assert words.when(now - 35 * 3600, now) == "Yesterday at 03:00"
    assert words.when(now - 4 * 86400, now) == "24 December at 14:00"
    assert words.when(now - 400 * 86400, now) == "23 November 2025"
    said = [words.running(s) for s in (5, 60, 7300, 12 * 86400)]
    assert said == ["Just started", "Running for 1 minute", "Running for 2 hours", "Running for 12 days"]
    assert [words.size(n) for n in (8e12, 1.92e12, 0.96e12, 4.8e11)] == ["8 TB", "1.9 TB", "1 TB", "480 GB"]
    assert words.used(3.1e12, 16e12) == "3.1 of 16 TB used"
    assert words.used(2.5e11, 16e12) == "250 GB of 16 TB used"


# --- the picture ---------------------------------------------------------------------------------
@pytest.mark.parametrize("size", [(640, 480), (800, 600), (1024, 768), (1280, 800), (1920, 1080), (1080, 1920)])
def test_the_picture_fits_every_screen(size):
    im = draw.page(FIRST, *size)
    assert im.size == size
    amber = im.resize((size[0] // 4, size[1] // 4)).getcolors(1 << 20)
    assert any(c == (246, 180, 76) or (c[0] > 200 and c[2] < 110) for _n, c in amber)  # the code is on it
    beside = im.getpixel((10, size[1] - 10))
    assert beside == ((10, 37, 34) if size[0] >= draw.SMALL else (13, 46, 43))


def test_a_notice_that_would_cover_the_keys_is_left_out():
    crowded = {**FIRST, "boxes": FIRST["boxes"] * 4}
    im, plain = draw.page(crowded, 1280, 800), draw.page(FIRST, 1280, 800)
    keys = (500, 712, 1216, 790)
    assert im.crop(keys).tobytes() == plain.crop(keys).tobytes()


def test_a_long_name_never_runs_off_the_screen():
    long = {**FIRST, "name": "a" * 63 + ".local:8082", "sub": "word " * 60, "note": "n" * 400}
    im = draw.page(long, 1280, 800)
    assert set(im.crop((1220, 0, 1280, 800)).get_flattened_data()) == {(13, 46, 43)}


@pytest.mark.parametrize(
    ("look", "dot"),
    [
        ((16, 32, False), b"\x4c\xb4\xf6\xff"),
        ((20, 32, True), b"\xf6\xb4\x4c\xff"),
        ((12, 24, False), b"\x4c\xb4\xf6"),
        ((8, 16, False), struct.pack("=H", 0xF6 >> 3 << 11 | 0xB4 >> 2 << 5 | 0x4C >> 3)),
    ],
)
def test_the_picture_as_the_screens_memory_holds_it(look, dot):
    from PIL import Image

    data = draw.raw(Image.new("RGB", (4, 3), draw.AMBER), look)
    assert len(data) == look[0] * 3 and data.startswith(dot * 4) and data[look[0] :].startswith(dot * 4)


# --- what the machine says itself ----------------------------------------------------------------
def put(root, files):
    for name, text in files.items():
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)


def hexed(ip):
    return f"{struct.unpack('=I', socket.inet_aton(ip))[0]:08X}"


@pytest.fixture
def machine(tmp_path, monkeypatch):
    proc, sys_ = tmp_path / "proc", tmp_path / "sys"
    route = "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
    for card, net, gate, metric, mask in (
        ("docker0", "172.17.0.0", "0.0.0.0", 0, "255.255.0.0"),
        ("enp1s0", "0.0.0.0", "192.0.2.1", 100, "0.0.0.0"),
        ("enp1s0", "192.0.2.0", "0.0.0.0", 100, "255.255.255.0"),
    ):
        route += f"{card}\t{hexed(net)}\t{hexed(gate)}\t1\t0\t0\t{metric}\t{hexed(mask)}\t0\t0\t0\n"
    trie = "Local:\n"
    for ip in ("127.0.0.1", "172.17.0.1", "192.0.2.20"):
        trie += f"        |-- {ip}\n           /32 host LOCAL\n"
    put(proc, {"net/route": route, "net/fib_trie": trie, "uptime": "300.5 1000\n"})
    put(sys_, {"class/net/enp1s0/speed": "2500\n"})
    monkeypatch.setattr(here, "PROC", str(proc))
    monkeypatch.setattr(here, "SYS", str(sys_))
    return tmp_path


def test_the_address_people_at_home_open(machine):
    assert here.network() == ("enp1s0", "192.0.2.20")  # not an app's network
    assert here.network_row("enp1s0") == ["net", "Network", "By cable, 2.5 Gb/s"]
    put(machine / "sys", {"class/net/enp1s0/speed": "100\n", "class/net/wlan0/wireless/x": ""})
    assert here.network_row("enp1s0")[2] == "By cable, 100 Mb/s"
    put(machine / "sys", {"class/net/enp1s0/speed": "-1\n"})
    assert here.network_row("enp1s0")[2] == "By cable"
    assert here.network_row("wlan0") == ["wifi", "Network", "By Wi-Fi"]
    assert here.uptime() == 300.5


def test_no_network(machine):
    put(machine / "proc", {"net/route": "Iface\n"})
    assert here.network() == ("", "")
    assert here.network_row("") == ["net", "Network", "Not connected"]


def test_without_the_cable_an_apps_bridge_is_not_the_machines_address(machine):
    """Pulled out, the port loses its address and the bridges of light machines keep theirs."""
    rest = [("lxcbr0", "10.0.3.0"), ("kbfbk0", "10.213.0.0")]
    lines = "Iface\n" + "".join(f"{c}\t{hexed(n)}\t0\t1\t0\t0\t0\t{hexed('255.255.255.0')}\t0\t0\t0\n" for c, n in rest)
    put(machine / "proc", {"net/route": lines, "net/fib_trie": "|-- 10.213.0.1\n /32 host LOCAL\n"})
    put(machine / "sys", {"class/net/enp1s0/device/vendor": "", "class/net/enp1s0/carrier": "0\n"})
    put(machine / "sys", {"class/net/kbfbk0/speed": "10000\n"})
    assert here.net() == here.Net() and here.plugged() is False
    put(machine / "sys", {"class/net/enp1s0/carrier": "1\n", "class/net/bond0/lower_enp1s0/x": ""})
    put(machine / "sys", {"class/net/kbfbk0/lower_bond0/x": ""})  # a bridge over a bond over a port is
    assert here.net() == here.Net("kbfbk0", "10.213.0.1", "10.213.0.0/24", "") and here.plugged()


def test_the_drives_without_names_or_numbers(machine):
    sys_ = machine / "sys"
    put(machine / "proc", {"self/mountinfo": "1 0 0:30 /@ / rw - btrfs /dev/vda3 rw\n"})
    for name, sectors in (("vda", 80 * 2**21), ("sda", 15628053168), ("sdb", 15628053168), ("sr0", 9), ("loop0", 9)):
        put(sys_, {f"devices/{name}/size": f"{sectors}\n", f"devices/{name}/removable": "0\n"})
    put(sys_, {"devices/vda/vda3/partition": "3\n", "devices/usb1/sdc/size": "99999999\n"})
    for folder, names in (("block", ("vda", "sda", "sdb", "sr0", "loop0")), ("class/block", ("vda", "vda3"))):
        (sys_ / folder).mkdir(parents=True)
        for name in names:
            (sys_ / folder / name).symlink_to(sys_ / "devices" / ("vda/vda3" if name == "vda3" else name))
    (sys_ / "block" / "sdc").symlink_to(sys_ / "devices/usb1/sdc")
    assert here.drives() == [["8 TB", "drive"], ["8 TB", "drive"], ["Kiboto", "sys"]]
    # the names changed places at a start: the drives keep the order of their connections
    for link, place, sectors in (("sda", "ata10", 7814037168), ("sdb", "ata2", 15628053168)):
        put(sys_, {f"devices/{place}/{link}/size": f"{sectors}\n"})
        (sys_ / "block" / link).unlink()
        (sys_ / "block" / link).symlink_to(sys_ / "devices" / place / link)
    assert here.drives() == [["8 TB", "drive"], ["4 TB", "drive"], ["Kiboto", "sys"]]
    put(machine / "proc", {"self/mountinfo": "1 0 0:30 /@ / rw - btrfs /dev/mapper/sys rw\n"})  # encrypted
    put(sys_, {"class/block/sys/slaves/vda3/x": ""})
    assert here.system_drives() == {"vda"}


def test_a_picture_with_more_drives_than_it_has_room_for():
    many = [["8 TB", "drive"]] * 9 + [["Free", "free"]] * 6 + [["Kiboto", "sys"]]
    assert here.shown(many) == [["8 TB", "drive"]] * 9 + [["Free", "free"]] * 2 + [["Kiboto", "sys"]]
    assert here.shown([["8 TB", "drive"]] * 24 + [["Kiboto", "sys"]])[-2:] == [["8 TB", "drive"], ["Kiboto", "sys"]]
    assert len(here.shown([["8 TB", "drive"]] * 24)) == 12


@pytest.mark.parametrize(
    ("size", "plugs", "there"),
    [
        ("1280,800", [], True),
        ("1280,800", ["disconnected", "connected"], True),
        ("1024,768", ["unknown"], True),
        ("1920,1080", ["disconnected", "disconnected"], False),
        ("172,640", ["connected"], False),  # a front panel
        ("", [], False),
    ],
)
def test_where_the_screen_is_drawn(machine, monkeypatch, size, plugs, there):
    fb = machine / "fb0"
    monkeypatch.setattr(here, "FB", str(fb))
    assert not here.screen_there()  # no picture device: a card given to a virtual machine
    fb.touch()
    put(machine / "sys", {"class/graphics/fb0/virtual_size": size + "\n"})
    put(machine / "sys", {f"class/drm/card0-HDMI-A-{i}/status": p + "\n" for i, p in enumerate(plugs)})
    assert here.screen_there() is there


# --- keys, the dark screen and Kiboto's silence --------------------------------------------------
class Rig:
    def __init__(self, monkeypatch):
        self.now, self.answer, self.drawn, self.written = 1000.0, dict(KIBOTO), [], []
        self.asked, self.went, self.restart = [], [], {"ok": True, "why": ""}
        self.update = False
        monkeypatch.setattr(main, "updating", lambda: self.update)
        monkeypatch.setattr(here, "network", lambda: ("enp1s0", "192.0.2.20"))
        monkeypatch.setattr(here, "network_row", lambda card: ["net", "Network", "By cable"])
        monkeypatch.setattr(here, "drives", lambda: [["Kiboto", "sys"]])
        self.screen = main.Screen(
            clock=lambda: self.now,
            tell=self.tell,
            draw=lambda st: self.drawn.append(st) or True,
            write=self.written.append,
            go=self.went.append,
            alone=lambda: main.WITHOUT_KIBOTO,
        )

    def tell(self, question, _timeout):
        self.asked.append(question)
        return self.answer if question == "state" else self.restart

    def go(self, seconds=0.0, look=True):
        self.now += seconds
        if look:
            self.screen.look()
        assert self.screen.show()
        return self.drawn[-1]

    def press(self, key, after=1.0):
        self.now += after
        self.screen.keys(key)
        assert self.screen.show()
        return self.drawn[-1]


@pytest.fixture
def rig(monkeypatch):
    return Rig(monkeypatch)


def test_kibotos_answer_is_shown_and_drawn_once(rig):
    st = rig.go()
    assert (st["name"], st["or_address"]) == ("kiboto.local:8082", "192.0.2.20:8082")
    assert [r[1] for r in st["rows"]] == ["Storage", "Network", "Last backup"]
    assert st["scan"] == qr.encode("https://192.0.2.20:8082")
    rig.go(60)
    assert len(rig.drawn) == 1 and rig.screen.wait() == 60  # nothing changed: nothing drawn, one look a minute
    rig.answer["title"] = "2 things need you."
    assert rig.go(60)["title"] == "2 things need you."


def test_without_a_name_the_number_is_the_address(rig, monkeypatch):
    rig.answer["address"] = ""
    st = rig.go()
    assert (st["name"], st["or_address"]) == ("192.0.2.20:8082", "")
    monkeypatch.setattr(here, "network", lambda: ("", ""))
    st = rig.go(60)
    assert (st["name"], st["scan"]) == ("No network yet", None)
    draw.page({**FIRST, **st}, 1280, 800)


def test_restart_takes_two_presses(rig):
    rig.go()
    assert rig.press(b"r")["note"] == main.SURE and "restart" not in rig.asked
    assert rig.press(b"R")["note"] == main.GOING and rig.asked.count("restart") == 1


def test_a_key_held_down_does_not_confirm(rig):
    rig.go()
    rig.press(b"r")
    rig.press(b"r", after=0.25)
    for _ in range(100):
        assert rig.press(b"rr", after=0.03)["note"] == main.SURE
    assert "restart" not in rig.asked


@pytest.mark.parametrize("key", [b"x", b" ", b"\r", b"\033[A", b"\033", b"\x03"])
def test_any_other_key_keeps_it_running(rig, key):
    rig.go()
    rig.press(b"r")
    assert rig.press(key)["note"] == ""
    assert rig.press(b"r")["note"] == main.SURE and "restart" not in rig.asked


def test_the_question_goes_away_by_itself(rig):
    rig.go()
    rig.press(b"r")
    assert rig.screen.wait() <= main.CONFIRM_SECS
    assert rig.go(16, look=False)["note"] == ""
    rig.press(b"r")
    assert "restart" not in rig.asked


def test_why_it_cannot_restart_is_said(rig):
    rig.go()
    rig.restart = {"ok": False, "why": "Not now: updates are being installed."}
    rig.press(b"r")
    assert rig.press(b"r")["note"] == "Not now: updates are being installed."
    assert rig.go(21)["note"] == ""


def test_without_kiboto_r_says_what_the_person_can_do(rig):
    rig.go()
    rig.restart = rig.answer = None  # it stopped a moment ago
    assert rig.press(b"r")["note"] == main.SURE
    assert rig.press(b"r")["note"] == main.WITHOUT_KIBOTO
    assert "Ctrl+Alt+Del" in main.WITHOUT_KIBOTO and "T signs in" in main.WITHOUT_KIBOTO


@pytest.mark.parametrize("answer", [None, {"away": True}])
def test_while_kiboto_does_not_answer_r_opens_help_and_repair(rig, answer):
    keys = [["H", "Help and repair"], ["R", "Restart"]]
    assert rig.go()["keys"] == keys
    rig.answer = answer
    st = rig.go(200)
    assert rig.screen.phase == "away" and st["keys"] == keys[:1] and st["sub"].endswith("press H.")
    rig.press(b"r")
    assert rig.went == [main.HELP] and "restart" not in rig.asked and not rig.screen.sure


@pytest.mark.parametrize("answer", [KIBOTO, None])
def test_h_opens_help_and_repair(rig, answer):
    rig.answer = answer
    rig.go()
    rig.press(b"H")
    assert rig.went == [main.HELP] == [6]


def test_the_command_line(rig):
    rig.go()
    rig.press(b"t")
    assert rig.went == [main.LOGIN]


def test_dark_after_ten_minutes_and_the_key_that_lights_it_does_nothing_else(rig):
    rig.go()
    assert rig.written[-1].endswith("\033[9;10]")  # the kernel darkens the screen and lights it at any key
    drawn, asked = len(rig.drawn), len(rig.asked)
    rig.now += 601
    assert rig.screen.dark() and rig.screen.show() and len(rig.drawn) == drawn and rig.screen.wait() == 60
    for key in (b"t", b"r"):  # t lights it; then r asks
        rig.press(key)
    assert rig.went == [] and rig.drawn[-1]["note"] == main.SURE and "restart" not in rig.asked[asked:]


def test_the_first_sign_in_code_stays_readable(rig):
    rig.answer["stay_lit"] = True
    rig.go()
    assert rig.written[-1].endswith("\033[9;0]")
    rig.go(3600)
    assert not rig.screen.dark()
    rig.answer["stay_lit"] = False  # it was used: ten minutes from now
    rig.go(60)
    assert rig.written[-1].endswith("\033[9;10]") and not rig.screen.dark()


def test_nothing_is_drawn_over_the_login_prompt(rig):
    rig.go()
    rig.screen.console("tty2")
    drawn = len(rig.drawn)
    assert rig.written[-1].endswith("\033[9;0]")  # and it does not go dark there
    rig.answer["title"] = "new"
    rig.go(700)
    assert len(rig.drawn) == drawn
    rig.screen.console("tty1")
    assert rig.go()["title"] == "new" and not rig.screen.dark()


def test_the_short_address_is_shown_without_a_number(rig, monkeypatch):
    rig.answer["short"] = True
    st = rig.go()
    assert (st["name"], st["or_address"]) == ("kiboto.local", "192.0.2.20")
    assert st["scan"] == qr.encode("https://192.0.2.20") and st["then"] == "The browser then shows :8082."
    assert (
        draw.page({**FIRST, **st}, 1280, 800).tobytes() != draw.page({**FIRST, **st, "then": ""}, 1280, 800).tobytes()
    )
    rig.answer["short"] = False  # an app has it now
    st = rig.go(60)
    assert st["name"] == "kiboto.local:8082" and st["then"] == ""
    # before Kiboto answers for the first time, as it looks on the machine
    rig.screen.last, rig.answer = {}, None
    monkeypatch.setattr(here, "short_address", lambda: True)
    assert rig.go(200)["or_address"] == "192.0.2.20"


def test_what_kibotos_silence_means(rig):
    rig.answer = None
    assert rig.go()["title"] == "Kiboto is starting."
    assert rig.screen.wait() == main.SOON
    st = rig.go(main.STARTING_SECS)
    assert st["title"] == "Kiboto does not answer." and st["rows"][-1][2] == "Not known while Kiboto is off"
    assert st["scan"] == qr.encode("http://192.0.2.20:8082")
    rig.answer = dict(KIBOTO)
    rig.go(10)
    rig.answer = {"away": True}  # its socket answers, its page does not
    assert rig.go(60)["title"] == KIBOTO["title"]  # a restart of Kiboto takes less than this
    st = rig.go(61)
    assert st["title"] == "Kiboto does not answer." and st["name"] == "kiboto.local:8082"
    rig.update = True
    assert rig.go(10)["title"] == "Kiboto is being updated."


def test_a_picture_that_cannot_be_drawn_ends_the_program(rig):
    rig.go()
    rig.screen.draw = lambda st: False
    rig.screen.shown = None
    assert rig.screen.show() is False


@pytest.fixture
def short():
    """A folder with a short name: a socket's path may only have about a hundred characters."""
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        yield Path(folder)


def test_asking_kiboto(short, monkeypatch):
    path = short / "s"
    monkeypatch.setattr(main, "ASK", str(path))
    monkeypatch.setattr(main, "_answerer", lambda s: os.geteuid())
    assert main.ask("state", 1) is None  # nobody there
    for reply, want in ((b'{"title": "a"}\n', {"title": "a"}), (b"", None), (b"nonsense\n", None), (b"[1]\n", None)):
        path.unlink(missing_ok=True)
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(path))
            server.listen(1)

            def serve(server=server, reply=reply):
                conn, _ = server.accept()
                with conn:
                    assert conn.recv(100) == b"state\n"
                    conn.sendall(reply)

            t = threading.Thread(target=serve)
            t.start()
            assert main.ask("state", 5) == want
            t.join()


def test_only_kiboto_is_asked(short, monkeypatch, capsys):
    """Root gives the folder to the user Kiboto runs as; another's program that answers there is not asked."""
    monkeypatch.setattr(main, "ASK", str(short / "s"))
    monkeypatch.setattr(main, "_answerer", lambda s: os.geteuid() + 1)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(short / "s"))
        server.listen(1)
        assert main.ask("restart", 5) is None
        conn, _ = server.accept()
        with conn:
            assert conn.recv(100) == b""  # not even the question
    assert "not Kiboto" in capsys.readouterr().err


@pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="Linux tells who is at the other end")
def test_who_answers():
    a, b = socket.socketpair(socket.AF_UNIX)
    with a, b:
        assert main._answerer(a) == os.geteuid()


def test_telling_systemd(short, monkeypatch):
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    main.notify("READY=1")  # not started by systemd: nothing to tell
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        s.bind(str(short / "n"))
        monkeypatch.setenv("NOTIFY_SOCKET", str(short / "n"))
        main.notify("WATCHDOG=1")
        assert s.recv(100) == b"WATCHDOG=1"


def test_no_restart_is_suggested_while_software_is_changed(monkeypatch, tmp_path):
    from backend.services import package_work

    monkeypatch.setattr(package_work, "update_at_work", lambda: False)
    monkeypatch.setattr(package_work, "_held", lambda path: False)
    monkeypatch.setattr(main, "SERVICES", str(tmp_path))
    assert main.without_kiboto() == main.WITHOUT_KIBOTO
    (tmp_path / "apt-daily-upgrade.service").mkdir()  # Debian's daily fixes are at work
    assert main.without_kiboto() == main.UPDATING
    (tmp_path / "apt-daily-upgrade.service").rmdir()
    monkeypatch.setattr(package_work, "update_at_work", lambda: True)
    assert main.without_kiboto() == f"Not now: {package_work.UPDATE_SAID}"


def test_what_is_logged_names_no_code(rig, capsys):
    rig.answer["boxes"] = [{"edge": "teal", "lines": [["ABCD-EFGH-JKLM", "code"]]}]
    st = rig.go()
    assert "ABCD-EFGH-JKLM" in json.dumps(st["boxes"])
    out = capsys.readouterr()
    assert "ABCD" not in out.out + out.err + "".join(rig.written)


# --- the program as systemd starts it --------------------------------------------------------------
@pytest.fixture
def program(monkeypatch, short):
    """main() on a console of its own; `turn` is called each time it has said that it is well."""
    keyboard, console = pty.openpty()
    was, term = os.dup(0), signal.getsignal(signal.SIGTERM)
    os.dup2(console, 0)
    (short / "old").mkdir()
    (short / "current").symlink_to(short / "old")
    (short / "active").write_text("tty1\n")
    monkeypatch.setattr(main, "CURRENT", str(short / "current"))
    monkeypatch.setattr(main, "IN_FRONT", str(short / "active"))
    monkeypatch.setattr(main.Leaving, "WAIT", 0.0)
    monkeypatch.setattr(main, "ASK", str(short / "nobody"))
    monkeypatch.setattr(main, "updating", lambda: False)
    here_now = [True]
    monkeypatch.setattr(here, "screen_there", lambda: here_now[0])
    drawn, went = [], []
    real = main.Screen
    keys = select.poll()  # a plain file in place of the console's name: macOS says it changes all the time
    keys.register(0, select.POLLIN)
    monkeypatch.setattr(main.select, "poll", lambda: SimpleNamespace(register=lambda *_: None, poll=keys.poll))
    monkeypatch.setattr(
        main, "Screen", lambda: real(draw=lambda st: drawn.append(st) is None and program.draws, go=went.append)
    )

    class program:  # noqa: N801
        draws, said, folder, there, pictures, consoles = True, [], short, here_now, drawn, went

        @staticmethod
        def press(key):
            os.write(keyboard, key)

        @staticmethod
        def run(turn):
            def notify(said):
                program.said.append(said)
                assert len(program.said) < 20
                turn(len(program.said))

            monkeypatch.setattr(main, "notify", notify)
            return main.main()

    yield program
    os.dup2(was, 0)
    signal.signal(signal.SIGTERM, term)
    for fd in (was, keyboard, console):
        os.close(fd)


@pytest.mark.parametrize(("has_one", "end"), [(True, main.OTHER_VERSION), (False, 0)])
def test_the_program_draws_and_makes_way_for_another_version(program, has_one, end):
    if has_one:
        (program.folder / "new/backend/services").mkdir(parents=True)
        (program.folder / "new/backend/services/screen_program.py").touch()

    def turn(n):
        if n == 1:
            program.press(b"r")
        else:
            (program.folder / "current").unlink()
            (program.folder / "current").symlink_to(program.folder / "new")
            program.press(b"x")

    assert program.run(turn) == end
    assert program.said[:2] == ["READY=1\nWATCHDOG=1", "WATCHDOG=1"]
    assert program.pictures[0] == program.pictures[1] and program.consoles == [main.HELP]


def test_it_stays_until_the_other_versions_unit_is_in_place(monkeypatch, tmp_path):
    """The unit says which user the screen is: started again with this version's, the other could not ask."""
    monkeypatch.setattr(main, "CURRENT", str(tmp_path / "new"))
    monkeypatch.setattr(main, "UNIT_DIR", str(tmp_path))
    there = tmp_path / "new/backend/services/screen_program.py"
    there.parent.mkdir(parents=True)
    leaving = main.Leaving()
    assert leaving.now(10.0) == 0  # a version without such a screen: the login prompt, at once
    there.touch()
    unit = tmp_path / "new/packaging" / main.UNIT
    unit.parent.mkdir()
    unit.write_text("theirs")
    (tmp_path / main.UNIT).write_text("ours")
    assert leaving.now(20.0) is None and leaving.now(300.0) is None
    (tmp_path / main.UNIT).write_text("theirs")
    assert leaving.now(310.0) is None  # systemd has yet to read it
    assert leaving.now(315.0) == main.OTHER_VERSION
    (tmp_path / main.UNIT).write_text("ours")
    late = main.Leaving()
    assert late.now(20.0) is None and late.now(320.0) == main.OTHER_VERSION  # never for good


def test_the_program_ends_when_its_screen_goes(program, capsys):
    def turn(n):
        program.there[0] = False
        program.press(b"x")

    assert program.run(turn) == 0 and "the login prompt comes back" in capsys.readouterr().err


def test_without_a_screen_it_ends_well_and_at_once(program):
    program.there[0] = False
    assert program.run(lambda n: None) == 0 and program.pictures == []
    assert program.said == ["READY=1"]  # systemd takes an end before that for a failure


def test_a_picture_that_fails_is_a_failure_to_systemd(program):
    program.draws = False
    assert program.run(lambda n: None) == 3 and program.said == []


@pytest.mark.single_thread
def test_the_picture_is_drawn_by_a_child(machine, short, monkeypatch, capfd):
    fb = short / "fb"
    fb.write_bytes(b"")
    monkeypatch.setattr(here, "FB", str(fb))
    monkeypatch.setattr(here, "look_of", lambda fd: (1280, 800, (1280 * 4, 32, False)))
    monkeypatch.setattr(main, "in_front", lambda: "tty1")
    st = main.page(dict(KIBOTO), "", {}, "")
    assert main.paint(st) is True and fb.stat().st_size == 1280 * 800 * 4
    fb.write_bytes(b"")
    monkeypatch.setattr(main, "in_front", lambda: "tty2")
    assert main.paint(st) is True and fb.stat().st_size == 0  # not over the login prompt
    monkeypatch.setattr(here, "FB", str(short / "none"))
    assert main.paint(st) is False and "the picture was not drawn: FileNotFoundError" in capfd.readouterr().err


def test_what_it_needs_reads_none_of_kibotos_settings(tmp_path):
    """The service may not read Kiboto's data: a module that loads the settings would end it."""
    look = "import backend.machine_screen.draw, backend.services.screen_program as m, sys; "
    look += "from backend.services import package_work; print({'backend.config', 'backend.door'} & set(sys.modules))"
    root = Path(main.__file__).parents[2]
    env = {"PATH": os.environ["PATH"], "DATA_DIR": str(tmp_path), "PYTHONPATH": os.pathsep.join([str(root), *sys.path])}
    done = subprocess.run([sys.executable, "-c", look], env=env, capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "set()"  # nor the way to the root service, which would not let it in
