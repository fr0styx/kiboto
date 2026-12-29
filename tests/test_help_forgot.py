"""Help and repair on the machine's own screen: a one-time password for an administrator who forgot theirs."""

import inspect
import json
import subprocess

import pytest

from backend import reset_admin, runtime, totp, users_db
from backend.machine_screen import here
from backend.services import admin_second_steps as second_steps
from backend.services import as_data_owner, help_reset
from backend.services import help_guard as guard
from backend.services import help_program as main
from tests.test_help_password import RIGHT, WRONG, Desk, Made, places  # noqa: F401 (the fixture)
from tests.test_help_repair import _no_process_left_behind  # noqa: F401 (the fixture, for every test)

ONE_TIME = "Kb-Blaubeere_4711-7a"
CODE = "123456"
ROOT = guard.Who("", "root")
STEPS = {"u1": [], "u2": ["code", "key"], "u3": []}  # alex, kim and sam; u4, pat, is turned off
NAMES = [["u1", "alex", False], ["u2", "kim", True], ["u3", "sam", False]]


# --- the half that checks and acts ---------------------------------------------------------------
class Half(guard.Guard):
    """With a clock of its own, and everything outside it played by the test."""

    def __init__(self, by):
        self.by, self.steps, self.at, self.uptime, self.gives = by, STEPS, 5000.0, 100.0, True
        self.wrote, self.asked, self.did = [], [], []
        super().__init__(
            lambda p: self.by if p == RIGHT else None,
            Made(),
            lambda: self.at,
            lambda *line: self.wrote.append(line),
            self.about,
            self.make_it,
            lambda: self.uptime,
        )

    def about(self, request):
        self.asked.append(request["do"])
        return self.steps if request["do"] == "steps" else request["code"] == CODE

    def make_it(self, name, lost):
        self.did.append((name, lost))
        return guard.Made(ONE_TIME, True) if self.gives else None

    def forgot_(self, password=RIGHT):
        return self.answer({"do": "forgot", "password": password})

    def reset_(self, who="u2", lost=False):
        return self.answer({"do": "reset", "who": who, "lost": lost})


@pytest.fixture
def half(places):  # noqa: F811
    people = {"u2": "kim", "u1": "alex", "u4": "pat", "u3": "sam"}
    doc = {"admins": {k: {"username": n, "hash": "x"} for k, n in people.items()}}
    (places / "verifiers.json").write_text(json.dumps(doc))
    return lambda by=ROOT: Half(by if isinstance(by, guard.Who) else guard.Who(by, people[by]))


def test_the_names_only_after_a_password(half):
    one = half()
    assert one.forgot_(WRONG) == {"left": 4} and one.asked == [] and one.reset_() == {"why": "late"}
    assert one.forgot_() == {"why": "", "people": NAMES, "more": False}  # pat is turned off and not among them
    assert one.reset_() == {"password": ONE_TIME, "whole": True} and one.did == [("kim", False)]
    assert ONE_TIME not in str(one.wrote) and RIGHT not in str(one.wrote)
    assert one.wrote[1:] == [
        ("reset", "root", "begun: one-time password for kim"),
        ("reset", "root", "done: one-time password for kim"),
    ]


def test_the_password_that_was_right_ends(half):
    """After one use, when it is dropped, with the next password, and after a minute."""
    one = half()
    for ends in (
        one.reset_,
        lambda: one.answer({"do": "drop"}),
        lambda: one.forgot_(WRONG),
        lambda: one.reset_("nobody"),
        lambda: setattr(one, "uptime", one.uptime + 60),
    ):
        assert one.forgot_()["why"] == ""
        ends()
        one.did.clear()
        assert one.reset_() == {"why": "late"} and one.did == [] and one.allowed is None
    one.forgot_()
    one.uptime += 59
    one.at += 10**6  # the time of day changes nothing
    assert "password" in one.reset_()


def test_what_is_remembered_is_no_password(half):
    one = half()
    one.forgot_()
    assert one.allowed == (ROOT, 160.0, STEPS, False) and RIGHT not in str(vars(one))


def test_their_own_code_comes_first(half):
    one = half("u2")
    assert one.forgot_() == {"why": "code"} and one.reset_("u1") == {"why": "late"} and one.did == []
    assert one.forgot_() == {"why": "code"}
    assert one.answer({"do": "code", "password": "000000"}) == {"left": 4}
    assert one.wrote[-1] == ("code", "kim", "wrong code")
    assert one.answer({"do": "code", "password": CODE}) == {"why": "", "people": NAMES, "more": False}
    assert one.reset_("u1")["password"] == ONE_TIME
    assert one.answer({"do": "code", "password": CODE}) == {"why": "late"}  # not without a password before it


def test_the_minute_starts_once_more_with_the_right_code(half):
    one = half("u2")
    one.forgot_()
    one.uptime += 59
    assert one.answer({"do": "code", "password": CODE})["why"] == ""
    one.uptime += 59
    assert one.answer({"do": "code", "password": CODE}) == {"why": "late"}  # and only once
    assert "password" in one.reset_("u1")
    one.forgot_()
    one.uptime += 60
    assert one.answer({"do": "code", "password": CODE}) == {"why": "late"}
    one.forgot_()
    one.answer({"do": "code", "password": CODE})
    one.uptime += 60
    assert one.reset_("u1") == {"why": "late"}


def test_codes_cannot_be_guessed_with_the_password_in_between(half):
    one = half("u2")
    for n in range(5):
        assert one.forgot_() == {"why": "code"}
        said = one.answer({"do": "code", "password": "000000"})
        assert said == ({"left": 4 - n} if n < 4 else {"wait": 900.0})
    assert one.forgot_() == {"wait": 900.0} and one.answer({"do": "code", "password": CODE}) == {"why": "late"}


@pytest.mark.parametrize("by", ["u1", "u2"])
def test_nobody_takes_away_their_own_second_step(half, by):
    one = half(by)

    def begin():
        if one.forgot_()["why"] == "code":
            one.answer({"do": "code", "password": CODE})

    begin()
    assert one.reset_(by, lost=True) == {"why": "own"} and one.did == [] and one.allowed is None
    begin()
    assert "password" in one.reset_(by, lost=False)
    begin()
    assert "password" in one.reset_("u3", lost=True)
    assert one.did[-1] == ("sam", True) and one.wrote[-1][2].endswith("sam, second sign-in step taken away")


def test_root_may_for_everybody(half):
    one = half()
    for who in STEPS:
        one.forgot_()
        assert "password" in one.reset_(who, lost=True)
    assert guard.may_clear(ROOT, guard.Who("u1", "alex")) and not guard.may_clear(*[guard.Who("u1", "alex")] * 2)


@pytest.mark.parametrize(
    ("by", "steps", "why"),
    [
        ("u1", {**STEPS, "u1": ["key"]}, "key"),  # a security key cannot be asked for here
        ("u1", {**STEPS, "u1": ["code", "key"]}, "code"),
        ("u4", STEPS, "off"),
        (ROOT, {}, "nobody"),
        (ROOT, {"web": []}, "nobody"),  # an administrator only the accounts know of
        (ROOT, None, "failed"),
    ],
)
def test_who_cannot_go_on(half, by, steps, why):
    one = half(by)
    one.steps = steps
    assert one.forgot_() == {"why": why} and one.reset_("u1") == {"why": "late"}


def test_only_who_was_offered(half):
    for who in ("u4", "web", "", None):  # turned off, not in root's copy
        one = half()
        one.forgot_()
        assert one.reset_(who)["why"] == "failed" and one.did == []


def test_no_more_than_eight(half, places):  # noqa: F811
    doc = {"admins": {f"n{i}": {"username": f"n{i}\x1b" + "y" * 60, "hash": "x"} for i in range(9)}}
    (places / "verifiers.json").write_text(json.dumps(doc))
    one = half()
    one.steps = {f"n{i}": [] for i in range(9)}
    said = one.forgot_()
    assert len(said["people"]) == 8 and said["more"] and said["people"][0] == ["n0", "n0" + "y" * 38, False]
    assert one.reset_("n8") == {"why": "failed"}


def test_a_reset_that_does_not_work(half):
    one = half()
    one.gives = False
    one.forgot_()
    assert one.reset_() == {"why": "unknown"} and one.wrote[-1][2] == "failed: one-time password for kim"


def test_a_code_that_cannot_be_checked_is_not_a_right_one(half):
    one = half("u2")
    one.forgot_()
    one.accounts = lambda _request: None
    with pytest.raises(RuntimeError):
        one.answer({"do": "code", "password": CODE})
    assert one.reset_("u1") == {"why": "late"}


# --- what it starts ------------------------------------------------------------------------------
SAID = f"The password of kim is now: {ONE_TIME}\nSign in with it; Kiboto then asks for a new one.\n"


@pytest.mark.parametrize(
    ("code", "out", "wrong", "made"),
    [
        (0, SAID, "", (ONE_TIME, True)),
        (0, SAID, "The root service's copy of the password was not updated: allowing apps ...\n", (ONE_TIME, False)),
        (0, SAID, "The root service's own copy still has the account's authenticator (...).\n", (ONE_TIME, False)),
        (1, SAID, "", (ONE_TIME, False)),
        (1, "", "kim is not an administrator here.\n", None),
    ],
)
def test_the_typed_command_does_it(monkeypatch, code, out, wrong, made):
    ran = []
    monkeypatch.setattr(guard, "_outside", lambda *a: ran.append(a) or (code, out, wrong))
    assert guard.one_time_password("kim", True) == made
    guard.one_time_password("kim", False)
    assert [a[0][1:] for a in ran] == [["reset-admin", "--user=kim", "--clear-2fa"], ["reset-admin", "--user=kim"]]


def test_the_words_of_the_typed_command():
    """What one_time_password looks for is what `kiboto reset-admin` prints."""
    with open("packaging/kiboto-cli.sh", encoding="utf-8") as f:
        text = f.read()
    assert "The root service's copy of the password was not updated" in text
    assert 'out.write(f"The password of {name} is now: {password}\\n")' in inspect.getsource(reset_admin)
    from backend.services import console_reset

    assert "The root service's own copy still has" in inspect.getsource(console_reset)


def test_nothing_secret_in_a_command_line_or_the_journal(monkeypatch):
    ran = []

    def run(cmd, **more):
        ran.append((cmd, more))
        return subprocess.CompletedProcess(cmd, 0, b'"yes"', b"")

    monkeypatch.setattr(guard.subprocess, "run", run)
    assert guard.ask_accounts({"do": "code", "who": "u2", "code": CODE}) == "yes"
    cmd, more = ran[0]
    assert CODE not in " ".join(cmd) and CODE.encode() in more["input"] and more["capture_output"]
    assert cmd[0] == "systemd-run" and {"--pipe", "--wait", "--collect", "--quiet"} <= set(cmd)
    assert cmd[-2:] == ["-m", "backend.services.help_reset"]


@pytest.mark.parametrize("fails", [OSError, subprocess.TimeoutExpired("x", 1), ValueError])
def test_no_answer_about_the_accounts(monkeypatch, fails):
    def outside(*_a):
        raise fails

    monkeypatch.setattr(guard, "_outside", outside)
    assert guard.ask_accounts({"do": "steps"}) is None
    monkeypatch.setattr(guard, "_outside", lambda *_a: (1, "[]", ""))
    assert guard.ask_accounts({"do": "steps"}) is None


# --- the accounts --------------------------------------------------------------------------------
@pytest.fixture
def accounts(tmp_path, monkeypatch):
    """Real accounts, real copy; the run as the accounts' owner stays in this process."""
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    monkeypatch.setattr(second_steps, "PATH", str(tmp_path / "second-steps.json"))
    monkeypatch.setattr(as_data_owner, "run", lambda _m, asked: (0, json.dumps(help_reset.answer(asked))))
    ids = {}
    for name, role in (("alex", "superadmin"), ("kim", "superadmin"), ("pat", "superadmin"), ("lou", "share_user")):
        ids[name] = users_db.create_user(f"hf-{name}", name, "Sesame-open-4711", role_id=role)["id"]
    with users_db.users_db_session() as conn:
        conn.execute("UPDATE users SET status = 'disabled' WHERE id = ?", (ids["pat"],))
    yield ids
    for one in ids.values():
        users_db.delete_user(one)


def with_code(one):
    secret, codes = totp.generate_totp_secret(), ["AAAA-BBBB", "CCCC-DDDD"]
    hashes = [totp.hash_recovery_code(c) for c in codes]
    users_db.enable_user_mfa(one, secret, hashes)
    second_steps._save({"people": {one: second_steps._entry(secret, hashes)}})
    return secret, codes


def test_who_is_turned_on_and_with_what(accounts):
    steps = help_reset.steps()
    assert steps[accounts["alex"]] == steps[accounts["kim"]] == []
    assert accounts["pat"] not in steps and accounts["lou"] not in steps
    with_code(accounts["kim"])
    with users_db.users_db_session() as conn:
        conn.execute("UPDATE users SET mfa_enabled = 0 WHERE id = ?", (accounts["kim"],))
    assert help_reset.steps()[accounts["kim"]] == ["code"]  # root's own copy still has it


def test_a_recovery_code_is_used_up_in_both(accounts):
    kim = accounts["kim"]
    _secret, codes = with_code(kim)
    assert not help_reset.code_right(kim, "EEEE-FFFF") and users_db.get_user_mfa(kim)["recovery_codes_count"] == 2
    assert help_reset.code_right(kim, codes[0])
    assert second_steps.codes_left_here(kim) == users_db.get_user_mfa(kim)["recovery_codes_count"] == 1
    assert not help_reset.code_right(kim, codes[0])
    assert not users_db.consume_user_recovery_code(kim, codes[0])


def test_the_apps_code(accounts):
    kim = accounts["kim"]
    secret, _codes = with_code(kim)
    assert help_reset.code_right(kim, totp.generate_totp_code(secret)) and second_steps.codes_left_here(kim) == 2
    assert not help_reset.code_right(accounts["alex"], "123456")  # who has none is never "right" here


def test_its_answers(monkeypatch, capsys):
    monkeypatch.setattr(help_reset, "steps", lambda: {"u1": []})
    for text, code in (('{"do": "steps"}', 0), ('{"do": "else", "code": "geheim"}', 1), ("x", 1), ("[]", 1)):
        monkeypatch.setattr(help_reset.sys, "stdin", type("I", (), {"read": lambda _s, _n, text=text: text})())
        assert help_reset.main() == code
    said = capsys.readouterr()
    assert said.out == '{"u1": []}\n' and "geheim" not in said.err


# --- the pages and the keys ----------------------------------------------------------------------
class Front(Desk):
    def __init__(self):
        super().__init__()
        self.said |= {"forgot": {"why": "", "people": NAMES, "more": False}, "drop": True}
        self.said |= {"code": {"why": "", "people": NAMES, "more": False}}
        self.said |= {"reset": {"password": ONE_TIME, "whole": True}}
        self.more = []

    def guard(self, what, limit, password="", **more):
        self.more.append(more)
        return super().guard(what, limit, password)

    def at_password(self):
        self.menu.menu()  # Esc would leave it
        assert self.press(b"2") == "Get back in without the password"
        assert self.press(b"\r") == "Type a password"
        return self

    def everything(self):
        return json.dumps(self.shown[-1]) + str({k: v for k, v in vars(self.menu).items() if k != "st"})


@pytest.fixture
def front():
    return Front().at_password()


def test_from_the_menu_to_a_password(front):
    assert front.type_("x\r") == "Who gets a new password?" and "alex" not in json.dumps(front.shown[:-1])
    assert front.press(main.DOWN, b"\r") == "A one-time password for kim?"
    assert front.press(b"\r") == "Did you also lose your phone or security key?"
    assert front.shown[-1]["blocks"][0]["kind"] == "sel"  # No, and only a chosen Yes takes anything away
    assert front.press(b"\r") == "One-time password for kim" and front.more[-2] == {"who": "u2", "lost": False}
    assert front.shown[-2]["head"] == "Making a one-time password" and ONE_TIME in json.dumps(front.shown[-1])
    assert "as before" in json.dumps(front.shown[-1])


@pytest.mark.parametrize("keys", [(b"2",), (main.DOWN, b"\r"), (main.UP, b"\r")])
def test_only_a_yes_takes_the_second_step_away(front, keys):
    front.type_("x\r")
    front.press(b"2", b"\r", *keys)
    assert {"who": "u2", "lost": True} in front.more and "are gone" in json.dumps(front.shown[-1])


@pytest.mark.parametrize("ends", [main.ESC, "away", "idle"])
def test_no_answer_takes_nothing_away(front, ends):
    front.type_("x\r")
    front.press(b"2", b"\r")
    if ends == "away":
        front.menu.away()
    elif ends == "idle":
        front.pass_(60)
    else:
        front.press(ends)
    assert "reset" not in front.asked and front.asked[-1] == "drop"
    assert front.menu.until == 0 and front.menu.people == front.menu.one == [] and "kim" not in str(front.menu.st)


def test_without_a_second_step_nothing_is_asked_about_it(front):
    front.type_("x\r")
    assert front.press(b"1") == "A one-time password for alex?"
    assert front.shown[-1]["foot"]["button"] == ["Enter", "Make it"] and len(front.shown[-1]["blocks"]) == 2
    assert front.press(b"\r") == "One-time password for alex" and "second step" not in json.dumps(front.shown[-1])


def test_one_administrator_is_not_asked_for(front):
    front.said["forgot"]["people"] = NAMES[:1]
    assert front.type_("x\r") == "A one-time password for alex?"


def test_the_code_after_the_password(front):
    front.said["forgot"] = {"why": "code"}
    assert front.type_("x\r") == "Type a code"
    front.said["code"] = {"left": 1}
    assert front.type_("12\r") == "Type a code" and front.asked[-2] == ("code", "12")
    assert front.shown[-1]["blocks"][0]["words"].startswith("One try left. Wait")
    front.said["code"] = {"why": "", "people": NAMES, "more": False}
    front.type_(CODE)
    assert front.field["shown"] == CODE
    assert front.type_(b"\r") == "Who gets a new password?"
    front.at_password().type_("x\r")
    front.said["code"] = {"wait": 60}
    assert front.type_("1\r") == "Too many wrong tries" and front.asked[-1] == "drop"
    assert front.at_password().type_("y\r") == "Type a code" and front.asked[-2] == ("forgot", "y")


def test_too_long(front):
    """It says so, nothing has happened, and it begins again at the password."""
    front.type_("x\r")
    front.press(b"1")
    assert front.pass_(58) == "A one-time password for alex?"
    assert front.pass_(1) == "That took too long" and "reset" not in front.asked
    assert front.shown[-1]["title"] == "Nothing has happened." and "alex" not in json.dumps(front.shown[-1])
    front.now += 0.9
    front.menu.typed(b"\r")  # it was meant for the page before
    assert front.shown[-1]["head"] == "That took too long"
    front.now += 1.1
    front.menu.typed(b"\r")
    assert front.shown[-1]["head"] == "Type a password" and front.asked[-1] == "waits"
    assert front.type_("x\r") == "Who gets a new password?" and front.asked[-1] == ("forgot", "x")


@pytest.mark.parametrize("page", ["who", "sure", "lost", "code"])
def test_a_key_after_the_minute_does_nothing_else(front, page):
    """Also when it arrives before the clock was looked at."""
    front.said["forgot"] = {"why": "code"} if page == "code" else front.said["forgot"]
    front.type_("x\r")
    front.press(*{"who": [], "sure": [b"2"], "lost": [b"2", b"\r"], "code": []}[page])
    asked = len(front.asked)
    front.now += 60
    front.menu.typed(b"1\r" if page == "code" else b"\r")
    assert front.shown[-1]["head"] == "That took too long" and front.asked[asked:] == ["drop"]


def test_the_menus_minute_starts_once_more_with_the_code(front):
    front.said["forgot"] = {"why": "code"}
    front.type_("x\r")
    front.pass_(50)
    front.type_("1\r")
    front.press(b"1")
    assert front.pass_(50) == "A one-time password for alex?" and front.pass_(10) == "That took too long"


def test_the_other_half_says_it_is_too_late(front):
    front.type_("x\r")
    front.said["reset"] = {"why": "late"}
    assert front.press(b"1", b"\r") == "That took too long"


@pytest.mark.parametrize("ends", ["esc", "away", "time", "keys"])
def test_the_one_time_password_goes_from_the_screen(front, ends):
    front.type_("x\r")
    front.press(b"1", b"\r")
    assert ONE_TIME in json.dumps(front.menu.st) and "after ten minutes" in json.dumps(front.menu.st)
    if ends == "esc":
        front.press(main.ESC)
    elif ends == "away":
        front.menu.away()
    elif ends == "time":
        front.pass_(599)
        assert not front.menu.ended
        front.pass_(1)
    else:  # keys do not hold it there
        for _ in range(11):
            front.press(b"x", after=59)
        front.menu.tick()
    assert front.menu.ended or ONE_TIME not in json.dumps(front.menu.st) + front.everything()
    assert ONE_TIME not in str({k: v for k, v in vars(front.menu).items() if k != "st"})


def test_gone_with_somebody_who_left(front):
    front.type_("x\r")
    front.press(b"1", b"\r")
    front.menu.away()
    assert front.menu.st["head"] == "The one-time password is gone from here"


@pytest.mark.parametrize(
    ("what", "said", "head"),
    [
        ("forgot", None, "The password is as it was"),
        ("forgot", {"why": "key"}, "This needs somebody else"),
        ("forgot", {"why": "off"}, "This needs somebody else"),
        ("forgot", {"why": "nobody"}, "Not from here"),
        ("forgot", {"wait": 60}, "Too many wrong passwords"),
        ("reset", None, "No one-time password"),
        ("reset", {"why": "unknown"}, "No one-time password"),
        ("reset", {"why": "failed"}, "The password is as it was"),
        ("reset", {"why": "own"}, "This needs somebody else"),
        ("reset", {"password": ONE_TIME, "whole": False}, "One-time password for kim"),
    ],
)
def test_what_can_come_of_it(front, what, said, head):
    front.said[what] = said
    front.type_("x\r")
    if what == "reset":
        front.press(b"2", b"\r", b"2")
    assert front.shown[-1]["head"] == head and front.menu.until == 0 and "back" not in front.asked


def test_not_while_software_is_being_changed(front):
    front.type_("x\r")
    front.busy = "update"
    assert front.press(b"1", b"\r") == "Not now" and "reset" not in front.asked and front.asked[-1] == "drop"
    assert "No password can be reset" in json.dumps(front.shown[-1])
    front.busy = ""
    assert front.press(b"\r") == "Get back in without the password"


def test_the_numbers_of_a_french_keyboard():
    assert (
        [main.DIGITS[c.encode()] for c in "&é\"'(-è_"]
        == list(range(8))
        == [main.DIGITS[b"%d" % n] for n in range(1, 9)]
    )


def test_a_drawing_that_fails_does_not_say_the_one_time_password(front, monkeypatch, capfd):
    front.type_("x\r")
    front.press(b"1", b"\r")

    def picture(st, _console):
        raise ValueError(str(st))

    monkeypatch.setattr(main.screen_program, "picture", picture)
    assert not main.painted(front.shown[-1], main.CONSOLE)
    assert capfd.readouterr().err == "the picture was not drawn: ValueError\n"


def test_as_text_it_is_wiped_too_when_somebody_leaves(front, monkeypatch, capfdbinary):
    """Text stays on its console while another one is in front."""
    monkeypatch.setattr(main.screen_program, "in_front", lambda: "tty2")
    monkeypatch.setattr(here, "screen_there", lambda: False)
    main.Paper([]).show(front.shown[-1])
    assert capfdbinary.readouterr().out.startswith(b"\033[2J\033[H")


def test_the_page_names_kiboto_also_when_its_name_on_the_network_is_another_ones():
    from backend.machine_screen import help_pages as pages

    said = str(pages.made(main.checks.Facts(), 0.0, "alex", "x", "", True))
    assert "Open Kiboto’s page and sign in with it." in said and ":8082" not in said
