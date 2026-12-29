"""Kiboto's own installer from a phone: the code, the tries, one phone at a time, and what the network gets to see."""

import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
from urllib.parse import urlencode

import pytest

from backend.os_installer import pages, phone, phone_pages, phone_side
from tests.test_os_installer_flow import HASH, PASSWORD, Bench, pool, ssd, windows


@pytest.fixture
def bench(tmp_path):
    (tmp_path / "own").mkdir(mode=0o700)
    b = Bench(tmp_path / "own")
    b.phones = b.core.phones
    b.phones.there = True
    b.phones.fresh()
    return b


def wrong_code(code):
    return "".join("A" if ch != "A" else "B" for ch in code)


def let_in(b, **more):
    return b.phones.answer({"code": b.s.code, **more})["token"]


# --- the code


def test_the_code_is_new_each_time_and_easy_to_read(bench):
    seen = {phone.new_code() for _ in range(200)}
    assert len(seen) == 200
    assert all(re.fullmatch("[A-HJ-NP-Z2-9]{6}", code) for code in seen)


def test_the_right_code_is_used_up(bench):
    code = bench.s.code
    token = let_in(bench)
    assert len(token) >= 40
    assert bench.s.phone
    assert bench.s.code == ""
    assert bench.phones.answer({"code": code})["view"]["head"] == "Go on at the machine"  # one phone at a time
    assert bench.phones.answer({"code": ""})["view"]["head"] == "Go on at the machine"


def test_the_code_may_be_typed_small_and_with_spaces(bench):
    code = bench.s.code
    assert "token" in bench.phones.answer({"code": f" {code[:3].lower()} {code[3:]} "})


def test_five_wrong_codes_make_a_new_one_and_three_of_those_end_it(bench):
    codes = set()
    for _round in range(phone.ROUNDS):
        code = bench.s.code
        codes.add(code)
        for n in range(phone.TRIES - 1):
            view = bench.phones.answer({"code": wrong_code(code)})["view"]
            assert f"{phone.TRIES - 1 - n} tries left" in view["wrong"]
            assert bench.s.code == code
        bench.phones.answer({"code": wrong_code(code)})
        assert bench.s.code != code
    assert len(codes) == phone.ROUNDS
    assert (bench.s.phone_off, bench.s.code) == (True, "")
    assert bench.phones.answer({"code": ""})["view"]["is"] == "word"
    assert any(b["is"] == "phone" and not b["scan"] for b in pages.page(bench.s)["blocks"])
    bench.press("f2")  # only somebody at the machine
    assert not bench.s.phone_off
    assert len(bench.s.code) == phone.SIGNS


def test_a_key_at_the_machine_takes_the_questions_back(bench):
    token = let_in(bench)
    assert pages.page(bench.s)["head"] == "A phone is answering the questions"
    bench.press("q")
    assert not bench.s.phone
    assert len(bench.s.code) == phone.SIGNS
    view = bench.phones.answer({"token": token, "form": {"do": "language", "language": "de", "keyboard": "de"}})["view"]
    assert view["is"] == "code"
    assert bench.s.a.language == "en"


def test_nothing_about_the_machine_is_told_without_the_code(bench):
    said = json.dumps(
        [
            bench.phones.answer(asked)
            for asked in ({}, {"code": "x"}, {"token": "x"}, None, [], {"form": {"do": "disk"}})
        ]
    )
    for secret in (bench.s.code, "Maker", "1111AAAA", "tank", "kiboto.local"):
        assert secret not in said


def test_strange_words_from_the_process_do_no_harm(bench):
    before = repr(bench.s)
    for asked in (
        None,
        1,
        "x",
        [],
        {"token": 5},
        {"token": ""},
        {"token": None, "form": 1},
        {"form": {"do": "check"}},
        {"code": 7},
        {"lang": {}},
        {"lang": "xx"},
    ):
        assert "view" in bench.phones.answer(asked)
    assert repr(bench.s).replace(bench.s.code, "") == before.replace(bench.s.code, "")
    assert not bench.folder.text("answers")


def test_the_page_speaks_the_phones_language_until_one_is_chosen(bench):
    assert bench.phones.answer({"lang": "fr"})["view"]["lang"] == "fr"
    bench.s.a.language = "de"
    assert bench.phones.answer({})["view"]["lang"] == "de"


def test_no_code_is_offered_while_nobody_could_reach_the_page(bench):
    bench.phones.there = False
    bench.phones.fresh()
    assert bench.s.code == ""
    assert not any(b["is"] == "phone" for b in pages.page(bench.s)["blocks"])


def test_after_the_last_page_a_phone_may_only_watch(bench):
    token = let_in(bench)
    bench.to_go = None
    talk = bench.core.talk
    talk.go("disk")
    bench.phones.answer({"token": token, "form": {"do": "disk", "disk": ssd().id}})
    bench.phones.answer(
        {"token": token, "form": {"do": "name", "name": "den", "password": PASSWORD, "password2": PASSWORD}}
    )
    machine = pages.page(bench.s)
    assert [b["name"] for b in machine["blocks"] if b["is"] == "gone"] == [
        "Maker One, 250 GB"
    ]  # whoever stands there sees which disk
    shown = bench.phones.answer({"token": token})["view"]["sum"]
    bench.phones.answer({"token": token, "form": {"do": "check", "sum": shown}})
    assert bench.s.where == "work"
    assert bench.answers()["root"] == HASH
    assert bench.phones.answer({"token": token})["view"]["is"] == "work"
    before = repr(bench.s)
    for do in ("check", "disk", "work", "back", "erase"):
        bench.phones.answer({"token": token, "form": {"do": do, "disk": windows().id}})
    assert repr(bench.s) == before


def test_the_last_button_counts_only_for_the_disk_that_stood_beside_it(bench):
    """Two pages of one phone: an old one must not erase what was chosen on the other."""
    bench.s.phone = True
    talk, name = bench.core.talk, {"do": "name", "name": "den", "password": PASSWORD, "password2": PASSWORD}
    talk.go("disk")
    talk.phone({"do": "disk", "disk": ssd().id})
    talk.phone(name)
    old = phone_side.view(bench.s)["sum"]
    assert len(old) <= phone_side.LONGEST
    talk.phone({"do": "back"})
    talk.phone({"do": "back"})
    talk.phone({"do": "disk", "disk": windows().id})
    talk.phone(name)
    for said in ({"sum": old}, {"sum": ""}, {}):
        assert talk.phone({"do": "check", **said}) == ("", False)
        assert bench.s.where == "check"
    assert talk.phone({"do": "check", "sum": phone_side.view(bench.s)["sum"]}) == ("erase", False)


def test_an_older_page_installs_nothing_with_other_answers(bench):
    """It says "Encryption: On", and on a second page it was switched off since."""
    bench.s.phone = True
    talk = bench.core.talk
    name = {"do": "name", "name": "den", "password": PASSWORD, "password2": PASSWORD}
    crypt = {"do": "disk", "disk": ssd().id, "encrypt": "1", "passphrase": PASSWORD, "passphrase2": PASSWORD}
    talk.go("disk")
    talk.phone(crypt)
    talk.phone(name)
    sums = [phone_side.view(bench.s)["sum"]]
    assert PASSWORD not in repr(phone_side.view(bench.s))
    others = [
        ({"do": "disk", "disk": ssd().id}, name),
        ({**crypt, "passphrase": "another one 77", "passphrase2": "another one 77"}, name),
        (crypt, {**name, "name": "box"}),
        (crypt, {**name, "password": "another one 78", "password2": "another one 78"}),
    ]
    for disk, who in others:
        talk.phone({"do": "back"})
        talk.phone({"do": "back"})
        talk.phone(disk)
        talk.phone(who)
        assert bench.s.where == "check"
        for old in sums:
            assert talk.phone({"do": "check", "sum": old}) == ("", False)
        sums.append(phone_side.view(bench.s)["sum"])
    assert len(set(sums)) == 5
    assert talk.phone({"do": "check", "sum": sums[-1]}) == ("erase", False)


@pytest.mark.parametrize("where", ["disk", "name", "check"])
def test_a_code_counts_only_while_the_machine_shows_it(bench, where):
    code = bench.s.code
    bench.core.talk.go(where)
    assert "token" not in bench.phones.answer({"code": code})  # even before the program's next round
    bench.core.tick()
    assert bench.s.code == ""
    assert bench.phones.answer({"code": code})["view"]["head"] == "The questions are being answered at the machine now."
    bench.core.talk.go("language")
    bench.core.tick()
    assert len(bench.s.code) == phone.SIGNS
    assert bench.s.code != code
    assert not bench.s.phone


def test_f2_goes_to_the_page_with_the_code_also_from_a_phone(bench):
    token = let_in(bench)
    bench.core.talk.go("check")
    bench.press("f2")
    assert (bench.s.where, bench.s.phone, len(bench.s.code)) == ("language", False, phone.SIGNS)
    assert bench.phones.answer({"token": token})["view"]["is"] == "code"


def test_phones_stay_off_until_a_key_is_pressed_at_the_machine(bench):
    for _ in range(phone.TRIES * phone.ROUNDS):
        bench.phones.answer({"code": wrong_code(bench.s.code)})
    bench.phones.fresh()  # as with another address, or when the process began anew
    bench.core.tick()
    assert (bench.s.phone_off, bench.s.code) == (True, "")
    bench.press("f2")
    assert (bench.s.phone_off, len(bench.s.code)) == (False, phone.SIGNS)


def test_the_process_without_rights_does_not_hold_the_machines_screen(bench, monkeypatch):
    seen = {}

    class Started:
        def __init__(self, _cmd, **more):
            seen.update(more)

    monkeypatch.setattr(phone.subprocess, "Popen", Started)
    door = phone.Door(bench.phones, print, lambda: ("", ""))
    door.open()
    door.ours.close()
    assert seen["stdin"] == seen["stdout"] == phone.subprocess.DEVNULL
    assert seen["start_new_session"] is True


@pytest.mark.parametrize("said", [b'{"token": "\\ud800"}\n', b"[" * 60000 + b"\n"])
def test_words_no_browser_sends_do_not_end_the_program(bench, said):
    let_in(bench)
    door = phone.Door(bench.phones, print, lambda: ("", ""))
    door.ours, theirs = socket.socketpair()
    door.ours.settimeout(1)
    threading.Thread(target=theirs.sendall, args=(said,), daemon=True).start()
    end = time.monotonic() + 5
    while door.ours and time.monotonic() < end:
        door.read()
        if said.startswith(b"["):
            theirs.settimeout(0.05)
            try:
                if theirs.recv(9):
                    break  # it was answered like any other strange word
            except TimeoutError:
                pass
    door.close()
    theirs.close()
    assert bench.s.where == "language"


def test_an_error_while_a_phones_answer_is_taken_over_ends_the_program(bench):
    """Then the machine says so and the questions begin again, as after a key there."""
    token = let_in(bench)
    door = phone.Door(bench.phones, print, lambda: ("", ""))
    door.ours, theirs = socket.socketpair()
    bench.core.phones.do = lambda _what: (_ for _ in ()).throw(OSError("no hash"))
    theirs.sendall(json.dumps({"token": token, "form": {"do": "language", "language": "de", "keyboard": "de"}}).encode() + b"\n")  # fmt: skip
    with pytest.raises(OSError, match="no hash"):
        door.read()
    door.close()
    theirs.close()


def test_halves_of_a_sign_are_no_answer(bench):
    token = let_in(bench)
    bench.core.talk.go("name")
    bench.phones.answer({"token": token, "form": {"do": "name", "name": "\ud800", "password": "", "password2": ""}})
    assert bench.s.a.name == "kiboto"


def test_the_process_goes_with_a_program_that_ended_before_it_was_ready(tmp_path):
    """The number of its program is told to it: one that asks later finds whoever took it over."""
    code = f"""
import os, sys
sys.path.insert(0, {str(phone_side.__file__.rsplit("/backend/", 1)[0])!r})
from backend.os_installer import phone
door = phone.Door.__new__(phone.Door)
door.at, door.ports = ("127.0.0.1", "127.0.0.0/8"), (0, 0)
door.open()
print(door.process.pid, flush=True)
os.kill(os.getpid(), 9)
"""
    said = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False).stdout
    pid = int(said)
    end = time.monotonic() + 20
    while time.monotonic() < end:
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
                stat = f.read()
        except (FileNotFoundError, ProcessLookupError):
            return
        if stat.rsplit(")", 1)[-1].split(None, 1)[0] == "Z":
            return
        time.sleep(0.1)
    try:
        os.kill(pid, 9)
    except ProcessLookupError:
        return
    pytest.fail("it is still there")


@pytest.mark.parametrize("where", ["stopped", "stuck", "refused", "disk"])
def test_a_phone_that_can_go_no_further_is_sent_to_the_machine(bench, where):
    bench.s.where, bench.s.stick = where, "11"
    if where == "disk":
        bench.s.disks = [pool(0)]
    page = phone_pages.html(phone_side.view(bench.s))
    assert "Go on at the machine" in page
    assert "Its screen says what to do next." in page


def test_the_page_while_it_installs_promises_nothing_it_cannot_keep(bench):
    bench.s.where, bench.s.a.name = "work", "den"
    # the stick is still being checked: the machine can yet have a question or refuse
    assert "close this page" not in phone_pages.html(phone_side.view(bench.s))
    bench.s.erased = True
    page = phone_pages.html(phone_side.view(bench.s))
    assert "You can close this page" in page
    assert "den.local" in page


def test_a_phone_in_chinese_leaves_the_machines_screen_readable(bench):
    bench.s.a.language, bench.s.a.name, bench.s.phone = "zh", "den", True
    for where in ("language", "disk", "name", "check"):
        bench.s.where = where
        for by_phone in (True, False):
            bench.s.phone = by_phone
            shown = pages.page(bench.s)
            assert shown["lang"] == "en"
            assert not re.search("[\u3000-\u9fff\uff00-\uffef]", json.dumps(shown, ensure_ascii=False)), where
        assert phone_side.view(bench.s)["lang"] == "zh"
    assert "Chinese · English (US)" in json.dumps(pages.page(bench.s), ensure_ascii=False)
    bench.s.chinese = True
    assert pages.page(bench.s)["lang"] == "zh"


# --- the pages


@pytest.mark.parametrize("where", list(pages.PAGES))
def test_pages_hold_only_text_and_nothing_from_elsewhere(bench, where):
    bench.s.where, bench.s.a.disk = where, ssd().id
    bench.found[2].label = bench.s.disks[2].label = '<img src=x onerror="alert(1)">'
    bench.s.disks[0].model = "<script>x</script>&"
    for language in ("en", "de", "es", "fr", "zh"):
        bench.s.a.language = language
        page = phone_pages.html(phone_side.view(bench.s, True))
        assert "<script" not in page
        assert "<img src=x" not in page
        assert not re.findall(r'(?:src|href|action)="(?!/|http://kiboto\.local/)', page)
        assert 'style="' not in page


def test_only_disks_that_can_be_used_can_be_chosen_on_the_page(bench):
    bench.s.where = "disk"
    page = phone_pages.html(phone_side.view(bench.s))
    assert re.findall(r'name="disk" value="([^"]+)"', page) == [ssd().id, windows().id]
    assert "2 × Maker Big, 8 TB" in page
    assert pool(0).id not in page


@pytest.mark.parametrize(
    ("address", "network", "home"),
    [("192.168.1.5", "192.168.1.0/24", True), ("10.0.0.9", "10.0.0.0/8", True), ("169.254.3.4", "169.254.0.0/16", True), ("192.168.2.5", "192.168.1.0/24", False),
     ("8.8.8.8", "8.8.8.0/24", False), ("127.0.0.1", "127.0.0.0/8", False), ("fe80::1", "fe80::/64", False), ("", "", False), ("x", "192.168.1.0/24", False)],
)  # fmt: skip
def test_only_the_home_network_is_answered(address, network, home):
    assert phone.at_home(address, network) is home


# --- the process without rights, over a real connection


class Wire:
    def __init__(self, bench, monkeypatch):
        self.bench, self.said = bench, []
        # the tests' own network is the machine itself
        env = phone.subprocess.Popen

        def popen(cmd, **more):
            code = cmd[3].replace(
                "from backend.os_installer.phone import serve;",
                "from backend.os_installer import phone; phone.at_home = lambda a, n: True; serve = phone.serve;",
            )
            return env([*cmd[:3], code, *cmd[4:]], **more)

        monkeypatch.setattr(phone.subprocess, "Popen", popen)
        monkeypatch.setattr(phone, "at_home", lambda a, n: bool(a))
        self.ports = tuple(self._free() for _ in range(2))
        self.door = phone.Door(bench.phones, self.said.append, lambda: ("127.0.0.1", "127.0.0.0/8"), self.ports)
        self.door.tick()
        self.stop = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.cookie = ""

    @staticmethod
    def _free():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def _run(self):
        import select

        while not self.stop:
            if self.door.fileno() >= 0 and select.select([self.door.fileno()], [], [], 0.05)[0]:
                self.door.read()

    def ask(self, method="GET", path="/", body=None, headers=None, wait=20.0):
        end = time.monotonic() + wait
        while True:
            c = http.client.HTTPSConnection(
                "127.0.0.1", self.ports[0], timeout=10, context=ssl._create_unverified_context()
            )
            try:
                own = {"Cookie": self.cookie} if self.cookie else {}
                if body is not None:
                    own |= {
                        "Content-Type": "application/x-www-form-urlencoded",
                        "Origin": f"https://127.0.0.1:{self.ports[0]}",
                    }
                c.request(method, path, urlencode(body) if isinstance(body, dict) else body, {**own, **(headers or {})})
                r = c.getresponse()
                r.text = r.read().decode("utf-8", "replace")
                if r.getheader("Set-Cookie"):
                    self.cookie = r.getheader("Set-Cookie").split(";")[0]
                return r
            except ConnectionRefusedError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.1)
            finally:
                c.close()


@pytest.fixture
def wire(bench, monkeypatch):
    w = Wire(bench, monkeypatch)
    yield w
    w.stop = True
    w.thread.join(5)
    w.door.close()


def test_the_whole_way_over_the_network(wire, bench, capfd):
    first = wire.ask(headers={"Accept-Language": "de-DE,de;q=0.9"})
    assert first.status == 200
    assert "Geben Sie den Code" in first.text
    assert "default-src 'none'" in first.getheader("Content-Security-Policy")
    assert first.getheader("Cache-Control") == "no-store"
    assert wire.ask("POST", body={"do": "code", "code": "AAAAAA"}).status == 200
    assert not wire.cookie
    code = bench.s.code
    got = wire.ask("POST", body={"do": "code", "code": code})
    assert got.status == 303
    assert got.getheader("Location") == "/"
    for part in ("__Host-k=", "Secure", "HttpOnly", "SameSite=Strict", "Path=/"):
        assert part in got.getheader("Set-Cookie")
    assert "Which language" in wire.ask().text
    for form in (
        {"do": "language", "language": "en", "keyboard": "gb"},
        {"do": "disk", "disk": windows().id, "encrypt": "1", "passphrase": PASSWORD, "passphrase2": PASSWORD},
        {"do": "name", "name": "den", "password": PASSWORD, "password2": PASSWORD},
    ):
        assert wire.ask("POST", body=form).status == 303
    last = wire.ask().text
    assert "Erased for good" in last
    assert "Maker Two, 500 GB" in last
    assert PASSWORD not in last
    wire.ask("POST", body={"do": "check"})
    assert bench.s.where == "check"  # not without saying which disk
    wire.ask("POST", body={"do": "check", "sum": re.search(r'name="sum" value="([^"]+)"', last)[1]})
    assert bench.answers()["disk"] == "/dev/sdb"
    assert "Installing Kiboto" in wire.ask().text
    out = capfd.readouterr()
    for secret in (PASSWORD, code, wire.cookie.split("=")[1]):
        assert secret not in out.out + out.err + "".join(wire.said)


def test_requests_that_are_not_from_our_page_are_refused(wire, bench):
    wire.ask()
    let = wire.ask("POST", body={"do": "code", "code": bench.s.code})
    assert let.status == 303
    form = {"do": "language", "language": "fr", "keyboard": "fr"}
    assert wire.ask("POST", body=form, headers={"Origin": "https://elsewhere.example"}).status == 400
    assert wire.ask("POST", body=form, headers={"Origin": "null"}).status == 400
    assert wire.ask("GET", headers={"Host": "elsewhere.example"}).status == 403
    assert wire.ask("POST", body="do=language&" + "x" * 5000).status == 400
    assert wire.ask("POST", body="&".join(f"a{i}=1" for i in range(40))).status == 400
    assert wire.ask("POST", "/other", body=form).status == 400
    assert wire.ask("GET", "/../etc/passwd").status == 404
    assert bench.s.a.language == "en"
    wire.cookie = "__Host-k=guessed"
    assert "Go on at the machine" in wire.ask().text


def test_the_plain_address_only_leads_to_the_encrypted_one(wire):
    wire.ask()
    c = http.client.HTTPConnection("127.0.0.1", wire.ports[1], timeout=10)
    c.request("GET", "/?code=AAAAAA")
    r = c.getresponse()
    assert r.status == 302
    assert r.getheader("Location") == f"https://127.0.0.1:{wire.ports[0]}/"
    assert r.read() == b""
    c.close()


def test_slow_and_many_connections_hold_up_nobody(wire, bench):
    wire.ask()
    slow = [socket.create_connection(("127.0.0.1", wire.ports[0])) for _ in range(phone.AT_ONCE - 2)]
    try:
        begun = time.monotonic()
        assert wire.ask().status == 200
        assert time.monotonic() - begun < 5
    finally:
        for s in slow:
            s.close()


def test_the_process_that_ends_is_started_again_with_a_new_code(wire, bench):
    wire.ask()
    token_before, code = bench.phones.token, bench.s.code
    os.kill(wire.door.process.pid, 9)
    time.sleep(0.3)
    wire.door.tick()
    if wire.door.process is None:
        wire.door.tick()
    assert "Type the code" in wire.ask().text
    assert bench.s.code != code
    assert bench.phones.token == token_before == ""


def test_a_process_that_says_too_much_is_ended(bench):
    door = phone.Door(bench.phones, lambda _t: None, lambda: ("", ""))
    door.ours, theirs = socket.socketpair()
    theirs.sendall(b"x" * 100)
    door.read()
    assert door.ours
    door.rest = b"x" * phone.LINE
    theirs.sendall(b"x")
    door.read()
    assert door.ours is None
    theirs.close()


def test_the_certificate_is_for_this_address_only():
    from cryptography import x509

    made, key = phone.certificate("192.0.2.20")
    read = x509.load_pem_x509_certificate(made)
    names = read.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert [str(ip) for ip in names.get_values_for_type(x509.IPAddress)] == ["192.0.2.20"]
    assert b"PRIVATE KEY" in key
    assert phone.certificate("192.0.2.20")[1] != key


@pytest.fixture
def plain_wire(bench, monkeypatch):
    """The pages without the encryption and without the process of their own: what they answer, and with which headers."""
    from http.server import ThreadingHTTPServer

    monkeypatch.setattr(phone, "at_home", lambda _a, network: network == "home")
    ours, theirs = socket.socketpair()

    def program_side():
        rest = b""
        while got := ours.recv(65536):
            rest += got
            while b"\n" in rest:
                asked, rest = rest.split(b"\n", 1)
                ours.sendall(json.dumps(bench.phones.answer(json.loads(asked))).encode() + b"\n")

    threading.Thread(target=program_side, daemon=True).start()
    servers = []

    def serve(network, which):
        server = ThreadingHTTPServer(("127.0.0.1", 0), None)
        port = server.server_address[1]
        server.RequestHandlerClass = phone.handler("127.0.0.1", port, network, phone.Line(theirs))[which]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)

        def ask(method="GET", path="/", body=None, **headers):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request(
                method, path, urlencode(body) if body else None, {"Origin": f"https://127.0.0.1:{port}", **headers}
            )
            r = c.getresponse()
            return r, r.read().decode("utf-8", "replace")

        return ask

    yield serve
    for server in servers:
        server.shutdown()
        server.server_close()
    theirs.close()


def test_the_pages_give_a_cookie_for_the_code_and_take_forms(plain_wire, bench, capfd):
    ask = plain_wire("home", 0)
    first, text = ask(**{"Accept-Language": "xx, fr-CA;q=0.8"})
    assert first.status == 200 and 'lang="fr"' in text
    assert ask(path="/font.ttf")[0].getheader("Content-Type") == "font/ttf"
    assert ask(path="/none")[0].status == 404
    let = ask("POST", body={"do": "code", "code": bench.s.code})[0]
    assert let.status == 303
    cookie = {"Cookie": "a=b; " + let.getheader("Set-Cookie").split(";")[0]}
    done = ask("POST", body={"do": "language", "language": "de", "keyboard": "de"}, **cookie)[0]
    assert (done.status, bench.s.a.language, bench.s.where) == (303, "de", "disk")
    assert "Wo soll Kiboto wohnen?" in ask(**cookie)[1]
    assert ask("POST", body={"do": "x"}, Origin="null")[0].status == 400
    assert ask("POST", body={f"a{n}": "1" for n in range(20)})[0].status == 400
    assert capfd.readouterr().err.count("127.0.0.1") == 0  # who asked is written nowhere


def test_nobody_from_another_network_gets_an_answer(plain_wire, bench):
    for which in (0, 1):
        answer, text = plain_wire("elsewhere", which)()
        assert (answer.status, text) == (403, "")
    assert plain_wire("home", 0)("POST", body={"do": "code", "code": bench.s.code}, Host="other")[0].status == 403
    assert plain_wire("home", 1)()[0].getheader("Location").startswith("https://127.0.0.1:")


def test_the_encryption_is_not_an_old_one():
    context = phone._tls("192.0.2.20")
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
