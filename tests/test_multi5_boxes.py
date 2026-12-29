"""Several Kiboto boxes from one place (ADR 0030), batch M5: Kiboto's own update, restart and shut down, a
backup now, a drive's short self-test and a pool's scrub on another household box; Wake-on-LAN; Update all
boxes one at a time; the away alert held while a box restarts.

Every action is one more of boxes_act's, checked on the box that runs it with its own rights and the linked
account's (the lower of both), logged on both boxes with the person's name, and told to that box's
administrators for update, restart and shut down. Two boxes live in one test, as in the earlier batches."""

import ipaddress
import secrets
import types

import pytest

from backend.services import (
    boxes_act,
    boxes_ask,
    boxes_console,
    boxes_power,
    boxes_update_all,
    boxes_wake,
    boxes_watch,
    notifications,
    peer_link,
)
from tests.test_multi1_boxes import A, B
from tests.test_multi2_boxes import readings, said  # noqa: F401  (fixtures)
from tests.test_multi3_boxes import (  # noqa: F401  (fixtures)
    ACTOR,
    PERSON,
    _act,
    _confirm,
    _linked,
    _refused,
    _user,
    at_once,
    logged,
    two,
)

ROUTE = """Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT
eth0\t00000000\t010200C0\t0003\t0\t0\t0\t00000000\t0\t0\t0
eth0\t000200C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0
docker0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0
"""
MAC = "aa:bb:cc:00:11:22"


@pytest.fixture
def told(monkeypatch):
    """The security messages to the administrators (title key, params)."""
    sent: list[dict] = []
    monkeypatch.setattr(
        notifications,
        "send_notification",
        lambda *a, **k: str((k.get("text") or {}).get("title_key")).startswith("ev.boxes_") and sent.append(k) or {},
    )
    return sent


@pytest.fixture
def network(tmp_path, monkeypatch):
    """This machine's routes and ports: eth0 on 192.0.2.0/24 with a real port, docker0 beside it."""
    route = tmp_path / "route"
    route.write_text(ROUTE)
    net = tmp_path / "net"
    for iface, mac, real in (("eth0", MAC, True), ("docker0", "02:42:ac:11:00:01", False)):
        (net / iface).mkdir(parents=True)
        (net / iface / "address").write_text(mac + "\n")
        if real:
            (net / iface / "device").mkdir()
    monkeypatch.setattr(boxes_wake, "ROUTES", str(route))
    monkeypatch.setattr(boxes_wake, "NET_DIR", str(net))
    return route


@pytest.fixture
def on_os(monkeypatch):
    from backend import runtime

    monkeypatch.setattr(runtime, "edition", lambda: "os")


# --- the operations ---------------------------------------------------------------------------------------
def test_the_m5_actions_and_their_confirmations():
    from backend import confirmations

    assert {op: boxes_act.ACTIONS[op] for op in boxes_power.ACTIONS} == boxes_power.ACTIONS
    for op, (scopes, confirm) in boxes_power.ACTIONS.items():
        assert peer_link.OPS[op][1] == "manage" and scopes
        assert not confirm or confirm in confirmations.ACTIONS
    assert "boxes.update_all" in confirmations.ACTIONS
    assert boxes_power.ACTIONS["manage.backup.run"][1] == ""  # a backup now asks nothing more


@pytest.mark.parametrize(
    "op,target",
    [
        ("manage.power.restart", ""),
        ("manage.power.shutdown", ""),
        ("manage.update.apply", ""),
        ("manage.backup.run", "cloud-1"),
        ("manage.drive.smart_short", "sdb"),
        ("manage.pool.scrub", "tank"),
    ],
)
def test_each_runs_there_as_the_linked_account_and_is_logged_on_both_boxes(two, at_once, logged, op, target):
    two.managed()
    user = _linked(two)
    out = _act(two, op, target)
    assert out["state"] == "running"
    assert at_once == [(op, target, user["username"])]
    assert [d["op"] for ev, _a, d in logged if ev == "boxes.action"][-1] == op
    there = [(a, d) for ev, a, d in logged if ev == "boxes.remote_action"][-1]
    assert there[0] == user["username"] and there[1]["from_person"] == "sam" and there[1]["op"] == op


@pytest.mark.parametrize(
    "op,target",
    [
        ("manage.power.restart", "now"),
        ("manage.update.apply", "2.2.0"),
        ("manage.backup.run", "../x"),
        ("manage.backup.run", "Cloud"),
        ("manage.drive.smart_short", "/dev/sda"),
        ("manage.pool.scrub", "-x"),
        ("manage.pool.scrub", "a/../b"),
        ("manage.pool.scrub", "tank/photos"),
    ],
)
def test_targets_are_checked_there(two, at_once, op, target):
    two.managed()
    _linked(two)
    assert _refused(_act, two, op, target).key == "boxes_bad_request"
    assert at_once == []


def test_the_lower_of_both_rights_there(two, at_once):
    """A storage administrator there may check drives and pools, never restart or update the box."""
    two.managed()
    _linked(two, _user(role="storage_admin"))
    _act(two, "manage.pool.scrub", "tank")
    _act(two, "manage.drive.smart_short", "sda")
    for op in ("manage.power.restart", "manage.power.shutdown", "manage.update.apply", "manage.backup.run"):
        assert _refused(_act, two, op, "cloud" if "backup" in op else "").key == "boxes_no_right"
    assert [o for o, *_ in at_once] == ["manage.pool.scrub", "manage.drive.smart_short"]


def test_paused_refuses_a_restart_before_it_runs(two, at_once, logged):
    two.managed()
    _linked(two)
    two.be(B)
    from backend.services import boxes

    boxes.set_grants(A, True, True, True, "sam")
    assert _refused(_act, two, "manage.power.restart", "").key == "boxes_not_allowed"
    assert at_once == []
    assert [d["reason"] for ev, _a, d in logged if ev == "boxes.remote_refused"][-1] == "paused"


# --- what the actions do there ----------------------------------------------------------------------------
@pytest.fixture
def real(monkeypatch):
    """The doers as shipped, the restart or shut down run at once instead of 8 seconds later."""
    from backend.api import boxes_doers

    ran: list[str] = []
    monkeypatch.setattr(boxes_power, "later", lambda fn, delay=0: ran.append("later") or fn())
    doers = {
        "update": boxes_doers._update,
        "restart": boxes_doers._power("reboot"),
        "shutdown": boxes_doers._power("shutdown"),
        "scrub": boxes_doers._scrub,
        "backup": boxes_power._backup,
        "test": boxes_power._smart_short,
    }
    return types.SimpleNamespace(ran=ran, **doers)


ASKER = {**PERSON, "from_peer": A, "from_person": "sam"}


def _refusal(fn, *a):
    with pytest.raises(boxes_act.Refused) as e:
        fn(*a)
    return e.value


def test_restart_and_shut_down_tell_the_administrators_first_and_only_on_kiboto_os(two, real, told, monkeypatch, on_os):
    from backend.api import system
    from backend.services import host_power

    two.managed()
    two.be(B)
    went = []

    async def reboot():
        went.append("reboot")

    async def shutdown():
        went.append("shutdown")

    monkeypatch.setattr(system, "system_reboot", reboot)
    monkeypatch.setattr(system, "system_shutdown", shutdown)
    monkeypatch.setattr(host_power, "can", lambda action: {"ok": True})
    assert real.restart("", ASKER) == {"in": 8}
    assert real.shutdown("", ASKER) == {"in": 8}
    assert went == ["reboot", "shutdown"] and real.ran == ["later", "later"]
    assert [k["text"]["title_key"] for k in told] == ["ev.boxes_restart.title", "ev.boxes_shutdown.title"]
    assert told[0]["text"]["params"] == {"box": "attic", "person": "sam", "what": ""}
    monkeypatch.setattr(host_power, "can", lambda action: {"ok": False, "why": "No host command is mounted."})
    assert _refusal(real.restart, "", ASKER).key == "on_the_box" and len(told) == 2
    from backend import runtime

    monkeypatch.setattr(runtime, "edition", lambda: "companion")
    monkeypatch.setattr(host_power, "can", lambda action: {"ok": True})
    assert _refusal(real.shutdown, "", ASKER).key == "on_the_box" and went == ["reboot", "shutdown"]


def test_a_restart_that_does_not_start_is_logged_not_raised(monkeypatch):
    monkeypatch.setattr(boxes_power.time, "sleep", lambda s: None)
    started = []

    class Now:
        def __init__(self, target, daemon, name):
            self.target = target

        def start(self):
            started.append(1)
            self.target()

    monkeypatch.setattr(boxes_power.threading, "Thread", Now)
    boxes_power.later(lambda: (_ for _ in ()).throw(RuntimeError("no command")))
    assert started == [1]


def test_kiboto_update_checks_then_applies_as_settings_does(two, real, told, monkeypatch, on_os):
    from starlette.exceptions import HTTPException

    from backend import machine_key
    from backend.api import system
    from backend.errors import ApiError
    from backend.services import update_watch

    two.managed()
    two.be(B)
    monkeypatch.setattr(update_watch, "channel", lambda: "preview")
    asked = []

    async def check(force, channel):
        asked.append(("check", force, channel))
        return {"update_available": True, "latest_version": "2.2.0", "registry_digest": "sha256:abc"}

    async def apply(req, principal):
        asked.append(("apply", req.channel, req.confirmed_version, req.confirmed_digest, principal.username))
        return {"status": "restarting"}

    monkeypatch.setattr(system, "check_system_updates", check)
    monkeypatch.setattr(system, "post_apply_system_update", apply)
    assert real.update("", ASKER) == {"to": "2.2.0", "status": "restarting"}
    assert asked == [("check", True, "preview"), ("apply", "preview", "2.2.0", "sha256:abc", "den")]
    assert told[-1]["text"]["params"]["what"] == "2.2.0" and told[-1]["text"]["title_key"] == "ev.boxes_update.title"

    async def current(force, channel):
        return {"update_available": False}

    monkeypatch.setattr(system, "check_system_updates", current)
    assert _refusal(real.update, "", ASKER).key == "current"

    async def broken(force, channel):
        raise HTTPException(502, "GitHub did not answer")

    monkeypatch.setattr(system, "check_system_updates", broken)
    assert _refusal(real.update, "", ASKER).key == "failed"
    monkeypatch.setattr(system, "check_system_updates", check)
    for exc, key in (
        (ApiError(409, "Still running: a backup.", "busy_jobs"), "busy"),
        (ApiError(409, "From a copy.", "from_copy"), "failed"),
        (HTTPException(502, "Download failed"), "failed"),
        (ApiError(503, machine_key.CHIP_WAITS, "data_key"), "failed"),
        (HTTPException(502, "x" * 390), "failed"),
    ):

        async def refuse(req, principal, exc=exc):
            raise exc

        monkeypatch.setattr(system, "post_apply_system_update", refuse)
        no = _refusal(real.update, "", ASKER)
        assert (no.key, str(no)) == (key, exc.detail)  # the whole sentence

    async def asks(req, principal):
        return object()  # an answer that asks the person something here

    monkeypatch.setattr(system, "post_apply_system_update", asks)
    assert _refusal(real.update, "", ASKER).key == "on_the_box"


def test_kiboto_update_only_on_kiboto_os(real, monkeypatch):
    from backend import runtime

    monkeypatch.setattr(runtime, "edition", lambda: "companion")
    assert _refusal(real.update, "", ASKER).key == "on_the_box"


def test_backup_self_test_and_scrub_use_the_boxes_own_code(real, monkeypatch):
    from backend.api import storage
    from backend.hardware import disks
    from backend.services import offsite_backup

    calls = []
    monkeypatch.setattr(offsite_backup, "start_backup", lambda r, owner=None: calls.append((r, owner)) or {"job": "j1"})
    assert real.backup("cloud", ASKER) == {"started": True} and calls == [("cloud", "den")]
    monkeypatch.setattr(offsite_backup, "start_backup", lambda r, owner=None: (_ for _ in ()).throw(KeyError(r)))
    assert _refusal(real.backup, "nope", ASKER).key == "failed"
    busy = offsite_backup.BusyError("cloud is running")
    monkeypatch.setattr(offsite_backup, "start_backup", lambda r, owner=None: (_ for _ in ()).throw(busy))
    assert _refusal(real.backup, "cloud", ASKER).key == "busy"

    monkeypatch.setattr(disks, "run_disk_smart_test", lambda d, t: calls.append((d, t)) or {"success": True})
    assert real.test("sdb", ASKER) == {} and calls[-1] == ("sdb", "short")
    monkeypatch.setattr(disks, "run_disk_smart_test", lambda d, t: {"success": False, "error": "no such drive"})
    assert _refusal(real.test, "sdz", ASKER).key == "failed"

    monkeypatch.setattr(storage, "trigger_storage_scrub", lambda req: calls.append((req.pool_id, req.action)) or {})
    assert real.scrub("tank", ASKER) == {} and calls[-1] == ("tank", "start")
    from starlette.exceptions import HTTPException

    monkeypatch.setattr(
        storage, "trigger_storage_scrub", lambda req: (_ for _ in ()).throw(HTTPException(403, "disabled"))
    )
    assert _refusal(real.scrub, "tank", ASKER).key == "failed"
    monkeypatch.undo()
    assert _refusal(real.scrub, "/etc", ASKER).key == "failed"  # never a path


# --- Wake-on-LAN --------------------------------------------------------------------------------------------
def test_the_box_reads_its_wake_address_without_running_anything(network):
    assert boxes_wake.home_nets() == {"eth0": ipaddress.IPv4Network("192.0.2.0/24")}
    assert boxes_wake.my_wake() == {"mac": MAC, "net": "192.0.2.0/24"}
    network.write_text(ROUTE.replace("eth0\t00000000", "docker0\t00000000"))  # default route through a container
    assert boxes_wake.my_wake() is None
    network.write_text("Iface\tDestination\nbad line\neth0\tzz\t0\t0\t0\t0\t0\tzz\n")
    assert boxes_wake.routes() == [] and boxes_wake.my_wake() is None
    assert boxes_wake.routes(str(network) + ".gone") == []


def test_a_port_without_hardware_gives_no_address(network, tmp_path):
    import shutil

    shutil.rmtree(tmp_path / "net" / "eth0" / "device")
    assert boxes_wake.my_wake() is None
    (tmp_path / "net" / "eth0" / "bridge").mkdir()
    (tmp_path / "net" / "eth0" / "address").write_text("00:00:00:00:00:00\n")
    assert boxes_wake.my_wake() is None


def test_the_magic_packet():
    data = boxes_wake.packet(MAC)
    assert len(data) == 102 and data[:6] == b"\xff" * 6 and data[6:12] == bytes.fromhex("aabbcc001122")
    assert data[6:] == bytes.fromhex("aabbcc001122") * 16


def test_the_address_is_given_only_to_a_box_that_may_manage(two, network):
    two.link()
    two.give(watch=True, manage=False)
    two.be(A)
    assert "wake" not in peer_link.call(B, "manage.caps")
    two.give(watch=True, manage=True)
    two.be(A)
    caps = peer_link.call(B, "manage.caps")
    assert caps["wake"] == {"mac": MAC, "net": "192.0.2.0/24"} and caps["features"]["wol"] is True
    boxes_console.look(B, force=True)
    card = boxes_console.listing()["boxes"][0]
    assert card["wakeable"] is True and MAC not in str(card)  # the address itself stays on the server
    assert boxes_console.kept_caps(B)["wake"]["mac"] == MAC


def test_waking_sends_the_packet_on_the_shared_home_network(two, network, monkeypatch, logged):
    sent = []
    monkeypatch.setattr(boxes_wake, "_send", lambda data, to: sent.append((data, to)))
    two.managed()
    two.be(A)
    boxes_console.look(B, force=True)
    with pytest.raises(boxes_ask.AskError) as e:
        boxes_ask.wake(B, ACTOR)
    assert e.value.key == "boxes_not_linked_account"
    _linked(two)
    boxes_console.look(B, force=True)
    assert boxes_ask.wake(B, ACTOR, "192.0.2.50") == {"sent": True, "box": "cellar"}
    assert sent == [(boxes_wake.packet(MAC), "192.0.2.255")]
    line = [d for ev, a, d in logged if ev == "boxes.action"][-1]
    assert line["op"] == "manage.wake" and line["result"] == "sent"
    network.write_text(ROUTE.replace("000200C0\t00000000", "000300C0\t00000000"))  # this box on another network
    with pytest.raises(boxes_ask.AskError) as e:
        boxes_ask.wake(B, ACTOR)
    assert e.value.key == "boxes_not_same_network" and len(sent) == 1
    network.write_text(ROUTE)
    monkeypatch.setattr(boxes_wake, "_send", lambda data, to: (_ for _ in ()).throw(OSError("no route")))
    with pytest.raises(boxes_ask.AskError) as e:
        boxes_ask.wake(B, ACTOR)
    assert e.value.key == "boxes_wake_failed" and e.value.status == 502
    assert [d["result"] for ev, a, d in logged if ev == "boxes.action"][-1] == "failed"


def test_waking_needs_manage_an_address_and_the_household(two, network, monkeypatch):
    monkeypatch.setattr(boxes_wake, "_send", lambda data, to: None)
    with pytest.raises(boxes_ask.AskError) as e:
        boxes_ask.wake("0000000000000000", ACTOR)
    assert e.value.key == "not_linked" and e.value.status == 404
    two.link()
    two.give(watch=True, manage=False)
    two.be(A)
    boxes_console.look(B, force=True)
    with pytest.raises(boxes_ask.AskError) as e:
        boxes_ask.wake(B, ACTOR)
    assert e.value.key == "boxes_not_allowed"
    two.give(watch=True, manage=True)
    _linked(two)
    network.write_text(ROUTE.replace("eth0\t00000000", "docker0\t00000000"))  # that box said no address
    boxes_console.look(B, force=True, fresh_caps=True)
    with pytest.raises(boxes_ask.AskError) as e:
        boxes_ask.wake(B, ACTOR)
    assert e.value.key == "boxes_no_wake"


@pytest.mark.parametrize(
    "wake",
    [None, "x", {"mac": "nope", "net": "192.0.2.0/24"}, {"mac": MAC, "net": "8.8.8.0/24"}, {"mac": MAC, "net": "x"}],
)
def test_a_wake_address_that_was_not_sent_right_is_not_used(wake):
    assert boxes_wake.what_wakes({"wake": wake}) is None


# --- the away alert is held --------------------------------------------------------------------------------
def test_a_restart_asked_from_here_holds_the_away_alert(two, at_once, said, monkeypatch):
    two.managed()
    _linked(two)
    two.be(A)
    boxes_console.look(B, force=True)
    _act(two, "manage.power.restart", "")
    entry = two.cache(A)[B]
    assert entry["held"]["why"] == "restarting" and entry["held"]["until"] > entry["held"]["at"]

    def away(*a, **k):
        raise peer_link.LinkError("unreachable", "gone")

    monkeypatch.setattr(peer_link, "call", away)
    now = entry["held"]["at"]
    boxes_console.look(B, now + 20 * 60, force=True)  # held
    boxes_console.look(B, now + 45 * 60, force=True)  # the hold ended 15 minutes ago: not 30 yet
    away_told = [s for s in said if s["text"]["title_key"] == "ev.boxes_away.title"]
    assert away_told == [] and boxes_console.listing()["boxes"][0]["held"] == "restarting"
    boxes_console.look(B, now + 61 * 60, force=True)  # still away 30 minutes after the hold: told
    assert [s["text"]["title_key"] for s in said if s["text"]["title_key"] == "ev.boxes_away.title"] == [
        "ev.boxes_away.title"
    ]
    monkeypatch.undo()


def test_a_shut_down_holds_until_it_answers_again(two, at_once, monkeypatch):
    two.managed()
    _linked(two)
    two.be(A)
    boxes_console.look(B, force=True)
    _act(two, "manage.power.shutdown", "")
    at = two.cache(A)[B]["held"]["at"]
    assert two.cache(A)[B]["held"]["until"] is None
    assert boxes_console.held_for(two.cache(A)[B], at + 86400 * 3) == "shut_down"
    boxes_console.look(B, at + 1, force=True)  # still answers just after: the hold stays
    assert two.cache(A)[B]["held"]["why"] == "shut_down"
    real_call = peer_link.call
    monkeypatch.setattr(
        peer_link, "call", lambda *a, **k: (_ for _ in ()).throw(peer_link.LinkError("unreachable", ""))
    )
    boxes_console.look(B, at + 60, force=True)
    monkeypatch.setattr(peer_link, "call", real_call)
    boxes_console.look(B, at + 3600, force=True)  # answers again after it went away
    assert "held" not in two.cache(A)[B]


def test_a_hold_that_never_went_ends_after_ten_minutes(two, at_once):
    two.managed()
    _linked(two)
    two.be(A)
    boxes_console.look(B, force=True)
    _act(two, "manage.update.apply", "")
    at = two.cache(A)[B]["held"]["at"]
    boxes_console.look(B, at + 11 * 60, force=True)
    assert "held" not in two.cache(A)[B]
    boxes_console.hold_away(B, "manage.app.start")  # not a heavy one: nothing held
    assert "held" not in two.cache(A)[B]
    assert boxes_console.held_for({"held": {"why": "elsewhere"}}, 0) == ""


# --- Update all boxes ---------------------------------------------------------------------------------------
@pytest.fixture
def run_here(monkeypatch):
    """Update all boxes runs at once (not in a thread), without waiting between its looks."""
    clock = {"t": 0.0}
    monkeypatch.setattr(boxes_update_all, "_sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    monkeypatch.setattr(boxes_update_all, "_clock", lambda: clock["t"])
    monkeypatch.setattr(
        boxes_update_all,
        "threading",
        types.SimpleNamespace(Thread=lambda target, args, **k: types.SimpleNamespace(start=lambda: target(*args))),
    )
    monkeypatch.setattr(boxes_update_all, "_run", {**boxes_update_all._run, "running": False, "steps": []})
    return clock


def _ready(two, on_new=None):
    """Cellar lets attic manage it, sam is linked there, Kiboto OS there says 2.2.0 waits."""
    two.managed()
    _linked(two)
    two.be(A)
    boxes_console.look(B, force=True)


def test_update_all_takes_only_boxes_that_may_and_wait(two, on_os, at_once, run_here):
    _ready(two)
    found = boxes_update_all.candidates(ACTOR["uid"])
    assert [(s["id"], s["name"], s["to"]) for s in found] == [(B, "cellar", "2.2.0")]
    assert boxes_update_all.candidates("someone-else") == []  # not linked there


def test_update_all_one_box_back_on_the_new_version(two, on_os, at_once, run_here, monkeypatch, logged):
    _ready(two)
    monkeypatch.setattr(
        boxes_act,
        "DOERS",
        {
            **boxes_act.DOERS,
            "manage.update.apply": lambda target, person: (
                monkeypatch.setattr(boxes_watch, "__version__", "2.2.0") or {}
            ),
        },
    )
    out = boxes_update_all.start(ACTOR)
    assert out["running"] is True or out["steps"][0]["state"] == "done"
    st = boxes_update_all.state()
    assert st["running"] is False and st["stopped"] == ""
    assert [(s["name"], s["state"]) for s in st["steps"]] == [("cellar", "done")]
    results = [d["result"] for ev, _a, d in logged if ev == "boxes.update_all"]
    assert results == ["started", "done"]
    assert boxes_console.listing()["boxes"][0]["version"] == "2.2.0"


def test_update_all_stops_when_a_box_comes_back_on_its_old_version(two, on_os, at_once, run_here):
    _ready(two)
    boxes_update_all.start(ACTOR)
    st = boxes_update_all.state()
    assert st["stopped"] == B and st["steps"][0]["state"] == "failed" and st["steps"][0]["why"] == "kept_old"


def test_update_all_stops_at_the_first_failure_and_asks_no_more(run_here, monkeypatch):
    steps = [
        {"id": c * 16, "name": n, "from": "2.1.5", "to": "2.2.0", "state": "waiting", "why": ""}
        for c, n in (("c", "cellar"), ("d", "shed"), ("e", "garage"))
    ]
    asked = []
    monkeypatch.setattr(boxes_update_all, "candidates", lambda uid: [dict(s) for s in steps])
    monkeypatch.setattr(
        boxes_update_all,
        "_one",
        lambda step, actor, ip: asked.append(step["name"]) or ("urgent" if step["name"] == "shed" else ""),
    )
    boxes_update_all.start(ACTOR)
    st = boxes_update_all.state()
    assert asked == ["cellar", "shed"]
    assert [(s["name"], s["state"], s["why"]) for s in st["steps"]] == [
        ("cellar", "done", ""),
        ("shed", "failed", "urgent"),
        ("garage", "skipped", ""),
    ]
    assert st["stopped"] == "d" * 16
    monkeypatch.setattr(boxes_update_all, "_one", lambda step, actor, ip: (_ for _ in ()).throw(OSError("x")))
    boxes_update_all.start(ACTOR)
    assert boxes_update_all.state()["steps"][0]["why"] == "failed"


def test_update_all_refuses_a_second_run_and_an_empty_one(run_here, monkeypatch):
    monkeypatch.setattr(boxes_update_all, "candidates", lambda uid: [])
    with pytest.raises(boxes_update_all.UpdateAllError) as e:
        boxes_update_all.start(ACTOR)
    assert e.value.key == "boxes_nothing_to_update"
    boxes_update_all._run["running"] = True
    with pytest.raises(boxes_update_all.UpdateAllError) as e:
        boxes_update_all.start(ACTOR)
    assert e.value.key == "boxes_update_running"


def _one_with(monkeypatch, act=None, job=None, call=None, look=None):
    if act:
        monkeypatch.setattr(boxes_ask, "act", act)
    if job:
        monkeypatch.setattr(boxes_ask, "job", job)
    if call:
        monkeypatch.setattr(peer_link, "call", call)
    monkeypatch.setattr(
        boxes_console,
        "look",
        look or (lambda peer, force=False, fresh_caps=False: {"state": "ok", "alerts": {"items": []}}),
    )
    return boxes_update_all._one({"id": B, "name": "cellar", "from": "2.1.5", "state": "waiting"}, ACTOR, "")


def _raise(key):
    def fn(*a, **k):
        raise boxes_ask.AskError(key, "no")

    return fn


def test_one_box_each_way_it_can_go(run_here, monkeypatch):
    ok_act = lambda *a: {"job": "0123456789abcdef"}  # noqa: E731
    back = lambda peer, op, args=None: {"kiboto_version": "2.2.0"}  # noqa: E731
    done = lambda peer, job: {"state": "done"}  # noqa: E731
    assert _one_with(monkeypatch, ok_act, done, back) == ""
    assert _one_with(monkeypatch, _raise("boxes_no_right")) == "no_right"
    tries = []

    def unsure_once(*a):
        tries.append(a[4])
        if len(tries) == 1:
            raise boxes_ask.AskError("boxes_not_sure", "no answer")
        return {"job": "0123456789abcdef"}

    assert _one_with(monkeypatch, unsure_once, done, back) == "" and tries[0] == tries[1]  # the same req
    assert _one_with(monkeypatch, ok_act, lambda p, j: {"state": "failed", "error": "busy"}, back) == "busy"
    assert _one_with(monkeypatch, ok_act, _raise("boxes_not_sure"), back) == ""  # gone to restart
    assert _one_with(monkeypatch, ok_act, lambda p, j: {"state": "running"}, back) == "too_long"

    def away(*a, **k):
        raise peer_link.LinkError("unreachable", "")

    assert _one_with(monkeypatch, ok_act, done, away) == "not_back"
    looks = iter([{"alerts": {"items": []}}, {"state": "away"}])
    assert (
        _one_with(monkeypatch, ok_act, done, back, lambda peer, force=False, fresh_caps=False: next(looks))
        == "not_back"
    )
    urgent = {"state": "ok", "alerts": {"items": [{"id": "pool:tank", "level": "critical"}]}}
    looks = iter([{"alerts": {"items": []}}, urgent, urgent])
    assert (
        _one_with(monkeypatch, ok_act, done, back, lambda peer, force=False, fresh_caps=False: next(looks)) == "urgent"
    )


# --- the routes --------------------------------------------------------------------------------------------
@pytest.mark.real_confirmations
def test_shut_down_needs_the_box_name_typed_and_a_confirmation(client, auth_headers, two, at_once):
    two.managed()
    _linked(two)
    url = f"/api/boxes/{B}/actions"
    r = client.post(url, json={"op": "manage.power.shutdown", "typed": "attic"}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "boxes_name_mismatch" and at_once == []
    r = client.post(url, json={"op": "manage.power.shutdown", "typed": "cellar"}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "boxes.power_shutdown"
    headers = _confirm(client, auth_headers, "boxes.power_shutdown", "cellar")
    r = client.post(url, json={"op": "manage.power.shutdown", "typed": " cellar "}, headers=headers)
    assert r.status_code == 200, r.text
    assert at_once[-1][0] == "manage.power.shutdown"
    r = client.post(url, json={"op": "manage.power.restart"}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "boxes.power_restart"
    r = client.post(url, json={"op": "manage.backup.run", "target": "cloud"}, headers=auth_headers)
    assert r.status_code == 200  # a backup now asks no confirmation


def test_a_storage_administrator_here_may_not_restart_there(client, two, at_once):
    from tests.test_docker_unmask import _token_for

    two.managed()
    _linked(two)
    headers = _token_for(client, "sto" + secrets.token_hex(3), "storage_admin")
    r = client.post(f"/api/boxes/{B}/actions", json={"op": "manage.power.restart"}, headers=headers)
    assert r.status_code == 403 and r.json()["error"] == "boxes_no_right_here"
    assert client.post(f"/api/boxes/{B}/wake", headers=headers).json()["error"] == "boxes_no_right_here"
    r = client.post("/api/boxes/all/update", headers=headers)
    assert r.status_code == 403 and at_once == []


def test_the_wake_route(client, auth_headers, two, network, monkeypatch):
    sent = []
    monkeypatch.setattr(boxes_wake, "_send", lambda data, to: sent.append(to))
    two.managed()
    _linked(two)
    two.be(A)
    boxes_console.look(B, force=True)
    assert client.post("/api/boxes/nope/wake", headers=auth_headers).status_code == 404
    r = client.post(f"/api/boxes/{B}/wake", headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"sent": True, "box": "cellar"} and sent == ["192.0.2.255"]
    network.write_text(ROUTE.replace("000200C0\t00000000", "000300C0\t00000000"))
    r = client.post(f"/api/boxes/{B}/wake", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "boxes_not_same_network"
    from backend import rate_limit

    monkeypatch.setattr(rate_limit, "hit", lambda *a: 30)
    assert client.post(f"/api/boxes/{B}/wake", headers=auth_headers).status_code == 429


@pytest.mark.real_confirmations
def test_the_update_all_routes(client, auth_headers, two, on_os, at_once, run_here):
    _ready(two)
    r = client.get("/api/boxes/all/update", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["ready"] == [{"id": B, "name": "cellar", "to": "2.2.0"}] and r.json()["can"] is True
    r = client.post("/api/boxes/all/update", headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "boxes.update_all"
    headers = _confirm(client, auth_headers, "boxes.update_all", "cellar")
    r = client.post("/api/boxes/all/update", headers=headers)
    assert r.status_code == 200, r.text
    assert client.get("/api/boxes/all/update", headers=auth_headers).json()["steps"][0]["why"] == "kept_old"
    two.be(B)
    from backend.services import boxes

    boxes.set_grants(A, True, False, False, "sam")  # managing taken back: nothing to update from here
    two.be(A)
    boxes_console.look(B, force=True)
    r = client.post("/api/boxes/all/update", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "boxes_nothing_to_update"


def test_a_session_opened_from_a_box_confirms_before_updating_all():
    from backend import box_session

    assert box_session.sensitive("POST", "/api/boxes/all/update")
    assert not box_session.sensitive("GET", "/api/boxes/all/update")
    assert not box_session.sensitive("POST", f"/api/boxes/{B}/wake")


def test_no_secret_in_the_m5_records(two, network, logged, monkeypatch):
    """The wake address stays in the console's cache; the log lines carry names, ops and targets."""
    monkeypatch.setattr(boxes_wake, "_send", lambda data, to: None)
    two.managed()
    _linked(two)
    two.be(A)
    boxes_console.look(B, force=True)
    boxes_ask.wake(B, ACTOR)
    assert MAC not in str(logged)
