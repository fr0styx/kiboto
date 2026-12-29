"""Several Kiboto boxes from one place (ADR 0030), batch M3: account linking, actions on another box, jobs,
`req` ids, and the security log and notices on both boxes.

Every action is checked on the box that runs it with that box's own rights: the link has `manage`, is not
paused, the person there is linked to an active account here that is not a kid, guest or helper and holds
the action's scope now. A friend's box never gets any of it. Two boxes live in one test, as in
tests/test_multi1_boxes.py; actions run at once instead of in the background."""

import json
import secrets
import time

import pytest

from backend import users_db
from backend.machine_key import CHIP_WAITS
from backend.services import boxes, boxes_act, boxes_ask, boxes_console, notifications, peer_link
from tests.test_multi1_boxes import PASSWORD, A, B
from tests.test_multi2_boxes import Boxes, readings, said  # noqa: F401  (fixtures)

ADMIN_ID = "admin-00000000-0000-0000-0000-000000000001"


class Three(Boxes):
    """Two boxes, each with its own linked accounts and last actions."""

    def be(self, who):
        super().be(who)
        d = self.dirs[who] / "federation"
        boxes_act.ACCOUNTS_FILE = str(d / "box_accounts.json")
        boxes_act.LINKED_FILE = str(d / "box_linked.json")
        boxes_act.DONE_FILE = str(d / "box_actions.json")

    def managed(self, manage=True, watch=True):
        """Linked, Manage several boxes on both, and B lets A watch and manage it."""
        self.link()
        self.give(watch=watch, manage=manage)
        self.be(A)


@pytest.fixture
def two(tmp_path, monkeypatch):
    for name in ("ACCOUNTS_FILE", "LINKED_FILE", "DONE_FILE"):
        monkeypatch.setattr(boxes_act, name, getattr(boxes_act, name))
    monkeypatch.setattr(boxes_console, "CACHE_FILE", boxes_console.CACHE_FILE)
    return Three(tmp_path, monkeypatch)


@pytest.fixture(autouse=True)
def at_once(monkeypatch):
    """Actions run at once (not in a thread); what they would do is recorded."""
    done: list[tuple[str, str, str]] = []
    monkeypatch.setattr(boxes_act, "_spawn", lambda fn, *a: fn(*a))
    for op in boxes_act.ACTIONS:
        monkeypatch.setitem(
            boxes_act.DOERS, op, lambda target, person, op=op: done.append((op, target, person["username"])) or {}
        )
    return done


@pytest.fixture
def logged(monkeypatch):
    """The security log lines both boxes wrote (event, actor, details)."""
    lines: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(
        users_db,
        "log_security_event",
        lambda event, status, actor_id=None, actor_username=None, actor_ip=None, details=None, **k: lines.append(
            (event, actor_username or "", details or {})
        ),
    )
    return lines


def _user(role="superadmin", status="active"):
    name = "den" + secrets.token_hex(3)
    user = users_db.create_user(username=name, display_name=name, password="Den-Pass-12345", role_id=role)
    if status != "active":
        with users_db.users_db_session(None) as conn:
            conn.execute("UPDATE users SET status = ? WHERE id = ?", (status, user["id"]))
    return user


ACTOR = {"uid": ADMIN_ID, "username": "sam"}


def _linked(two, user=None):
    """Sam on A is linked to `user` on B (made with the link request, as the pages do)."""
    user = user or _user()
    two.be(A)
    url = boxes_ask.link(B, ACTOR)["url"]
    request = url.split("#/boxes/link.", 1)[1]
    two.be(B)
    boxes_act.accept(request, user["id"])
    two.be(A)
    return user


def _act(two, op="manage.app.start", target="immich", req=None):
    two.be(A)
    return boxes_ask.act(B, op, target, ACTOR, req or boxes_ask.new_req())


def _refused(fn, *a):
    with pytest.raises(boxes_ask.AskError) as e:
        fn(*a)
    return e.value


# --- the operations -----------------------------------------------------------------------------------
def test_the_registered_operations_are_the_approved_ones():
    """The whole manage.* table (ADR 0030): a new operation needs the approved table and this test
    changed deliberately. Passwords, people, keys, files and storage that can be erased are not in it."""
    from backend.services import boxes_pass  # noqa: F401  (M4: Open Box B's pass)

    found = {op: need for op, (_, need) in peer_link.OPS.items() if op.startswith("manage.")}
    actions = {op: "manage" for op in boxes_act.ACTIONS}
    assert found == {
        "manage.caps": "known",
        "manage.overview": "watch",
        "manage.alerts": "watch",
        "manage.job": "known",
        "manage.link_request": "manage",
        "manage.linked": "known",
        "manage.unlink": "known",
        "manage.pass": "manage",
        **actions,
    }
    assert set(boxes_act.ACTIONS) == {
        "manage.app.start",
        "manage.app.stop",
        "manage.app.restart",
        "manage.app.update",
        "manage.apps.check",
        "manage.vm.start",
        "manage.vm.shutdown",
        "manage.vm.restart",
        "manage.vm.force_off",
        "manage.alert.ack",
        # M5: Kiboto's own update, restart and shut down, a backup now, a short self-test, a scrub
        "manage.update.apply",
        "manage.power.restart",
        "manage.power.shutdown",
        "manage.backup.run",
        "manage.drive.smart_short",
        "manage.pool.scrub",
    }
    for never in ("password", "user", "role", "key", "erase", "snapshot", "share", "file", "terminal", "restore"):
        assert not any(never in op for op in found), never
    # a pool may only be checked (scrub): never made, erased, removed, grown or brought in from another box
    assert [op for op in found if ".pool." in op] == ["manage.pool.scrub"]


def test_every_action_has_its_doer_and_the_confirmations_exist():
    from backend import confirmations
    from backend.api import boxes as boxes_api  # noqa: F401  (adds the machines' doers)

    for op, (scopes, confirm) in boxes_act.ACTIONS.items():
        assert scopes and op in boxes_act.DOERS
        assert not confirm or confirm in confirmations.ACTIONS


# --- linking --------------------------------------------------------------------------------------------
def test_linking_end_to_end(two, logged):
    two.managed()
    user = _user()
    out = boxes_ask.link(B, ACTOR)
    assert out["url"].startswith("https://cellar.tail1234.ts.net/#/boxes/link.")  # the fragment: no server sees it
    assert "?" not in out["url"]
    request = out["url"].split("link.", 1)[1]
    two.be(B)
    info = boxes_act.request_info(request)
    assert info["box"] == "attic" and info["person"] == "sam" and info["fingerprint"].startswith("kb-")
    said_ = boxes_act.accept(request, user["id"], "192.0.2.7")
    assert said_ == {"box": "attic", "person": "sam", "as": user["username"]}
    assert boxes_act.mapping(A, ADMIN_ID)["local"] == user["id"]
    assert [a["their_name"] for a in boxes_act.accounts(A)] == ["sam"]
    two.be(A)
    assert boxes_act.linked_as(B, ADMIN_ID) == user["username"]  # B told A
    # used up: a second accept is refused; asking again says linked already
    two.be(B)
    with pytest.raises(peer_link.LinkError) as e:
        boxes_act.accept(request, user["id"])
    assert e.value.key == "no_request" and boxes_act.request_info(request) is None
    two.be(A)
    assert boxes_ask.link(B, ACTOR) == {"linked_as": user["username"]}
    events = [ev for ev, *_ in logged]
    assert "boxes.account_linked" in events and "boxes.link_started" in events
    assert request not in json.dumps(logged)  # the request never reaches a log


def test_a_request_lasts_ten_minutes(two, monkeypatch):
    two.managed()
    request = boxes_ask.link(B, ACTOR)["url"].split("link.", 1)[1]
    two.be(B)
    later = time.time() + boxes_act.REQUEST_SECS + 1
    monkeypatch.setattr(boxes_act.time, "time", lambda: later)
    assert boxes_act.request_info(request) is None
    with pytest.raises(peer_link.LinkError) as e:
        boxes_act.accept(request, _user()["id"])
    assert e.value.key == "no_request"


@pytest.mark.parametrize("role", ["kid", "guest", "helper"])
def test_kids_guests_and_helpers_are_never_linked(two, role):
    two.managed()
    request = boxes_ask.link(B, ACTOR)["url"].split("link.", 1)[1]
    two.be(B)
    with pytest.raises(peer_link.LinkError) as e:
        boxes_act.accept(request, _user(role)["id"])
    assert e.value.key == "not_linkable"
    assert boxes_act.request_info(request)  # not used up by a refused account
    assert boxes_act.linkable(None) is False


def test_linking_needs_manage_and_the_household(two):
    two.managed(manage=False)
    e = _refused(boxes_ask.link, B, ACTOR)
    assert e.key == "boxes_not_allowed" and e.status == 403
    two.friends_on(A, B)  # a friend's link holds only while Friends' Kiboto is on
    two.be(B)
    two.write_link(B, A, origin="federation", grants=["manage"])  # a friend's box, by hand
    assert peer_link.link(A)["origin"] == "federation"
    two.be(A)
    assert _refused(boxes_ask.link, B, ACTOR).key == "boxes_not_allowed"


def test_unlinking_from_either_side(two, logged):
    two.managed()
    user = _linked(two)
    out = boxes_ask.unlink(B, ACTOR)
    assert out == {"ok": True, "told": True} and boxes_act.linked_as(B, ADMIN_ID) == ""
    two.be(B)
    assert boxes_act.mapping(A, ADMIN_ID) is None
    _linked(two, user)
    two.be(B)
    assert boxes_act.drop_mapping(A, ADMIN_ID, "den") is True  # B's administrator unlinks: A is told
    assert boxes_act.drop_mapping(A, ADMIN_ID, "den") is False
    two.be(A)
    assert boxes_act.linked_as(B, ADMIN_ID) == ""
    assert "boxes.account_unlinked" in [ev for ev, *_ in logged]


def test_unlinking_here_while_that_box_is_away(two, monkeypatch):
    two.managed()
    _linked(two)
    monkeypatch.setattr(
        peer_link, "_post", lambda url, env: (_ for _ in ()).throw(peer_link.LinkError("unreachable", "x"))
    )
    assert boxes_ask.unlink(B, ACTOR) == {"ok": True, "told": False}
    assert boxes_act.linked_as(B, ADMIN_ID) == ""


def test_a_person_removed_is_unlinked_on_both_boxes(two):
    two.managed()
    user = _linked(two)
    two.be(B)
    assert boxes_act.forget_person(user["id"]) == 1  # removed on B: A forgets it
    assert boxes_act.mapping(A, ADMIN_ID) is None
    two.be(A)
    assert boxes_act.linked_as(B, ADMIN_ID) == ""
    _linked(two, user)
    assert boxes_act.forget_person(ADMIN_ID) == 1  # removed on A: B drops the link
    two.be(B)
    assert boxes_act.mapping(A, ADMIN_ID) is None
    assert boxes_act.forget_person("") == 0


def test_the_notes_need_a_person_and_the_household(two):
    two.managed()
    for op in ("manage.linked", "manage.unlink"):
        with pytest.raises(peer_link.LinkError) as e:
            peer_link.call(B, op, {"uid": "../x"})
        assert e.value.theirs == "bad_request"
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.call(B, "manage.link_request", {"actor": {"uid": ""}})
    assert e.value.theirs == "bad_request"


# --- actions ----------------------------------------------------------------------------------------------
def test_an_action_runs_there_as_the_linked_account_and_is_logged_on_both_boxes(two, at_once, logged):
    two.managed()
    user = _linked(two)
    out = _act(two, "manage.app.restart", "immich")
    assert out["state"] == "running" and len(out["job"]) == 16 and len(out["req"]) == 32
    assert at_once == [("manage.app.restart", "immich", user["username"])]
    assert boxes_ask.job(B, out["job"]) == {"state": "done", "error": "", "text": "", "result": {}}
    mine = [d for ev, _a, d in logged if ev == "boxes.action"]
    assert mine[-1]["op"] == "manage.app.restart" and mine[-1]["box"] == "cellar" and mine[-1]["fingerprint"]
    there = [(a, d) for ev, a, d in logged if ev == "boxes.remote_action"]
    assert there[-1][0] == user["username"]  # the account there acted
    assert there[-1][1]["from_person"] == "sam" and there[-1][1]["from_box"] == "attic"
    assert there[-1][1]["result"] == "done" and there[-1][1]["from_fingerprint"].startswith("kb-")
    two.be(B)
    assert boxes_act.done_from(A)[0]["op"] == "manage.app.restart"
    assert boxes.status()["boxes"][0]["done"][0]["as"] == user["username"]
    assert boxes.status()["boxes"][0]["accounts"][0]["local_name"] == user["username"]


def test_the_same_req_never_runs_twice(two, at_once):
    two.managed()
    _linked(two)
    req = boxes_ask.new_req()
    first = _act(two, req=req)
    again = _act(two, req=req)
    assert again == first and len(at_once) == 1
    assert _act(two)["job"] != first["job"] and len(at_once) == 2
    assert _refused(boxes_ask.act, B, "manage.app.start", "immich", ACTOR, "nothex").key == "boxes_bad_request"


def test_twenty_actions_a_minute(two, at_once):
    two.managed()
    _linked(two)
    boxes_act._acts.clear()  # the link request counted too
    for _ in range(boxes_act.ACTS_PER_MIN):
        _act(two)
    e = _refused(_act, two)
    assert e.key == "boxes_busy" and e.status == 429


@pytest.mark.parametrize(
    "case,reason,status",
    [
        ("unlinked", "not_linked_account", 403),
        ("off", "account_off", 403),
        ("no_scope", "no_right", 403),
        ("now_a_kid", "no_right", 403),
        ("gone", "not_linked_account", 403),
    ],
)
def test_the_managed_box_checks_its_own_rights(two, at_once, logged, case, reason, status):
    two.managed()
    if case != "unlinked":
        user = _linked(two, _user({"no_scope": "share_user"}.get(case, "app_operator")))
        with users_db.users_db_session(None) as conn:
            if case == "off":
                conn.execute("UPDATE users SET status = 'disabled' WHERE id = ?", (user["id"],))
            elif case == "now_a_kid":
                conn.execute("UPDATE users SET role_id = 'kid' WHERE id = ?", (user["id"],))
            elif case == "gone":
                conn.execute("DELETE FROM users WHERE id = ?", (user["id"],))
    e = _refused(_act, two)
    assert e.key == f"boxes_{reason}" and e.status == status and at_once == []
    refusals = [d for ev, _a, d in logged if ev == "boxes.remote_refused"]
    assert refusals[-1]["reason"] == reason and refusals[-1]["from_person"] == "sam"
    if reason == "not_linked_account":
        assert boxes_act.linked_as(B, ADMIN_ID) == ""  # this box forgets the link too


def test_an_app_operator_there_may_restart_apps_but_not_machines(two, at_once):
    two.managed()
    _linked(two, _user("app_operator"))
    _act(two, "manage.app.stop", "immich")
    assert _refused(_act, two, "manage.vm.force_off", "v1").key == "boxes_no_right"
    assert _refused(_act, two, "manage.alert.ack", "drive:sdb").key == "boxes_no_right"
    assert [o for o, *_ in at_once] == ["manage.app.stop"]


def test_targets_are_checked_there(two, at_once):
    two.managed()
    _linked(two)
    for op, bad in (
        ("manage.app.start", "../etc"),
        ("manage.vm.start", "a b"),
        ("manage.alert.ack", "pool:tank"),
        ("manage.alert.ack", "drive:../x"),
        ("manage.apps.check", "x"),
    ):
        assert _refused(_act, two, op, bad).key == "boxes_bad_request", (op, bad)
    _act(two, "manage.apps.check", "")
    assert at_once == [("manage.apps.check", "", at_once[0][2])]


def test_paused_and_not_given_are_refused_before_anything_runs_and_logged(two, at_once, logged):
    two.managed()
    _linked(two)
    two.be(B)
    boxes.set_grants(A, True, True, True, "sam")  # Pause
    assert _refused(_act, two).key == "boxes_not_allowed" and at_once == []
    refusals = [d for ev, _a, d in logged if ev == "boxes.remote_refused"]
    assert refusals[-1]["reason"] == "paused" and refusals[-1]["from_box"] == "attic"
    two.be(B)
    boxes.set_grants(A, True, False, False, "sam")  # managing taken back
    assert _refused(_act, two).key == "boxes_not_allowed"
    assert [d for ev, _a, d in logged if ev == "boxes.remote_refused"][-1]["reason"] == "not_allowed"
    # watch alone still reads how an earlier action went
    assert _refused(boxes_ask.job, B, "0" * 16).key == "boxes_no_job"


def test_a_friends_box_never_acts_even_when_its_file_says_manage(two, at_once):
    two.managed()
    _linked(two)
    two.friends_on(A, B)  # a friend's link holds only while Friends' Kiboto is on
    two.be(B)
    two.write_link(B, A, origin="federation")
    two.be(A)
    e = _refused(_act, two)
    assert e.key == "boxes_not_allowed" and at_once == []  # peer_link: not a household link
    two.be(B)
    rec = peer_link.link(A)
    for fn, args in (
        (boxes_act.act, ("manage.app.start", A, {}, rec)),
        (boxes_act.job, (A, {}, rec)),
        (boxes_act.link_request, (A, {"actor": ACTOR}, rec)),
    ):
        with pytest.raises(peer_link.LinkError) as e:
            fn(*args)
        assert e.value.key == "not_household"


def test_three_refusals_in_ten_minutes_tell_the_administrators(two, monkeypatch):
    sent = []
    monkeypatch.setattr(
        notifications,
        "send_notification",
        lambda *a, **k: (
            str((k.get("text") or {}).get("title_key")).startswith("ev.boxes_") and sent.append((a, k)) or {}
        ),
    )
    two.managed()
    for _ in range(4):
        _refused(_act, two)
    assert len(sent) == 1
    (title, message), k = sent[0]
    assert k["text"]["title_key"] == "ev.boxes_refused.title" and k["event_type"] == "security"
    assert "attic" in title and k["url"] == "/#/away"


def test_turning_a_machine_off_from_there_tells_the_administrators(two, monkeypatch):
    sent = []
    monkeypatch.setattr(
        notifications,
        "send_notification",
        lambda *a, **k: str((k.get("text") or {}).get("title_key")).startswith("ev.boxes_") and sent.append(k) or {},
    )
    two.managed()
    _linked(two)
    _act(two, "manage.vm.start", "v1")
    assert sent == []
    _act(two, "manage.vm.force_off", "v1")
    assert [k["text"]["title_key"] for k in sent] == ["ev.boxes_force_off.title"]
    assert sent[0]["text"]["params"] == {"box": "attic", "person": "sam", "what": "Windows"}  # its name, not its id


def test_a_failed_action_says_why(two, monkeypatch):
    two.managed()
    _linked(two)

    def refuse(target, person):
        raise boxes_act.Refused("on_the_box", CHIP_WAITS)

    monkeypatch.setitem(boxes_act.DOERS, "manage.app.update", refuse)
    monkeypatch.setitem(boxes_act.DOERS, "manage.app.stop", lambda t, p: (_ for _ in ()).throw(OSError("docker")))
    monkeypatch.delitem(boxes_act.DOERS, "manage.app.start")
    out = _act(two, "manage.app.update")
    said = boxes_ask.job(B, out["job"])
    assert (said["error"], said["text"]) == ("on_the_box", CHIP_WAITS) and len(CHIP_WAITS) > 200  # to its end
    assert boxes_ask.job(B, _act(two, "manage.app.stop")["job"])["error"] == "failed"
    assert boxes_ask.job(B, _act(two, "manage.app.start")["job"])["text"]


def test_a_job_is_only_the_asking_boxes(two):
    two.managed()
    _linked(two)
    out = _act(two)
    two.be(B)
    rec = peer_link.link(A)
    boxes_act._jobs[out["job"]]["peer"] = "ffffffffffffffff"
    with pytest.raises(peer_link.LinkError) as e:
        boxes_act.job(A, {"job": out["job"]}, rec)
    assert e.value.key == "no_job"
    two.be(A)
    assert _refused(boxes_ask.job, B, "not-a-job").key == "boxes_no_job"


def test_old_jobs_and_ids_are_dropped(two, monkeypatch):
    monkeypatch.setattr(boxes_act, "JOBS_MAX", 3)
    monkeypatch.setattr(boxes_act, "SEEN_MAX", 2)
    two.managed()
    _linked(two)
    for _ in range(5):
        _act(two)
    assert len(boxes_act._jobs) <= 3 and len(boxes_act._seen) == 2
    later = time.time() + boxes_act.SEEN_SECS + 1
    monkeypatch.setattr(boxes_act.time, "time", lambda: later)
    assert boxes_act._was_seen(A, "0" * 32, later) is None and len(boxes_act._seen) == 0


def test_a_box_that_does_not_answer_may_have_done_it(two, monkeypatch):
    two.managed()
    _linked(two)
    monkeypatch.setattr(
        peer_link, "_post", lambda url, env: (_ for _ in ()).throw(peer_link.LinkError("unreachable", "x"))
    )
    e = _refused(_act, two)
    assert e.key == "boxes_not_sure" and e.status == 503
    monkeypatch.setattr(peer_link, "_post", lambda url, env: (_ for _ in ()).throw(peer_link.LinkError("busy", "x", 7)))
    e = _refused(_act, two)
    assert e.key == "boxes_busy" and e.wait == 7
    monkeypatch.setattr(peer_link, "_post", lambda url, env: (_ for _ in ()).throw(peer_link.LinkError("clock", "x")))
    assert _refused(_act, two).key == "boxes_clock"
    assert _refused(boxes_ask.act, B, "manage.users.delete", "x", ACTOR, "").key == "boxes_unknown_op"
    assert _refused(boxes_ask.act, "ffffffffffffffff", "manage.app.start", "x", ACTOR, "").key == "not_linked"


def test_an_older_box_says_it_does_not_know_the_action(two, monkeypatch):
    two.managed()
    _linked(two)
    two.be(B)
    monkeypatch.delitem(peer_link.OPS, "manage.app.start")
    e = _refused(_act, two)
    assert e.key == "boxes_unknown_op" and e.status == 409


def test_no_box_address_no_link(two, monkeypatch):
    from backend.services import boxes_watch

    two.managed()
    monkeypatch.setattr(boxes_watch, "overview", lambda: {"addresses": []})
    url = boxes_ask.link(B, ACTOR)["url"]
    assert url.startswith("http://100.64.0.2:8082/#/boxes/link.")  # the link's own address
    assert _refused(boxes_ask._address, B, {"url": "javascript:alert(1)"}, {}).key == "boxes_no_address"


# --- what the actions do there -----------------------------------------------------------------------------
@pytest.fixture
def real_doers(monkeypatch, at_once):
    """The doers as shipped (the at_once fixture replaced them)."""
    from backend.api import boxes as boxes_api

    doers = {
        "manage.app.start": boxes_act._app_power("start"),
        "manage.app.update": boxes_act._app_update,
        "manage.apps.check": boxes_act._apps_check,
        "manage.alert.ack": boxes_act._ack,
        "manage.vm.force_off": boxes_api._vm_power("force_off"),
    }
    monkeypatch.setattr(boxes_act, "DOERS", doers)
    return doers


PERSON = {"user_id": "u1", "username": "den", "role_id": "superadmin"}


def test_the_app_doers(real_doers, monkeypatch):
    from backend.hardware import docker_stats
    from backend.services import docker_updates, elevation_password, safe_update, update_runs

    asked = []
    monkeypatch.setattr(docker_stats, "container_action", lambda c, a: asked.append((c, a)) or {"success": True})
    assert real_doers["manage.app.start"]("immich", PERSON) == {} and asked == [("immich", "start")]
    monkeypatch.setattr(docker_stats, "container_action", lambda c, a: {"success": False, "error": "Kiboto itself"})
    with pytest.raises(boxes_act.Refused) as e:
        real_doers["manage.app.start"]("kiboto", PERSON)
    assert e.value.key == "failed"
    ran = []
    monkeypatch.setattr(update_runs, "update_now", lambda name, owner, db, reauth: ran.append((name, owner)))
    assert real_doers["manage.app.update"]("immich", PERSON) == {} and ran == [("immich", "den")]
    for exc, key in (
        (elevation_password.PasswordNeeded(["full control"]), "on_the_box"),
        (docker_updates.DatabaseUpgradeWaiting("db", "15", "16"), "on_the_box"),
        (docker_updates.UpdateRunning("immich is updating"), "busy"),
    ):
        monkeypatch.setattr(update_runs, "update_now", lambda *a, exc=exc: (_ for _ in ()).throw(exc))
        with pytest.raises(boxes_act.Refused) as e:
            real_doers["manage.app.update"]("immich", PERSON)
        assert e.value.key == key
    rolled = safe_update.RolledBack.__new__(safe_update.RolledBack)
    RuntimeError.__init__(rolled, "went back")
    monkeypatch.setattr(update_runs, "update_now", lambda *a: (_ for _ in ()).throw(rolled))
    with pytest.raises(boxes_act.Refused) as e:
        real_doers["manage.app.update"]("immich", PERSON)
    assert e.value.key == "rolled_back"
    monkeypatch.setattr(
        docker_updates,
        "check_all_container_updates",
        lambda force: {"containers": {"a": {"has_update": True}, "b": {"has_update": False}, "c": "x"}},
    )
    assert real_doers["manage.apps.check"]("", PERSON) == {"waiting": 1}


def test_marking_a_drive_finding_as_seen_wakes_no_drive(real_doers, monkeypatch):
    from backend import drive_acks
    from backend.hardware import disks

    reads = []
    detail = {
        "serial": "Hidden while in standby",
        "drive_health": {
            "findings": [
                {"code": "reallocated_stable", "params": {"n": 8}, "severity": "soon", "title": "8 replaced"},
                {"code": "old", "params": {}, "severity": "watch", "acknowledged": {"at": 1}},
                {"code": "failed_test", "params": {}, "severity": "now"},
            ]
        },
    }
    monkeypatch.setattr(disks, "read_smart_detail", lambda dev, wake, max_age=0.0: reads.append((dev, wake)) or detail)
    monkeypatch.setattr(disks, "drive_serials_by_dev", lambda: {"sdb": "ZA1SERIAL"})
    acked = []
    monkeypatch.setattr(drive_acks, "acknowledge", lambda *a: acked.append(a) or "fp")
    assert real_doers["manage.alert.ack"]("drive:sdb", PERSON) == {"acked": 1}
    assert acked == [("ZA1SERIAL", "reallocated_stable", {"n": 8}, "soon", "8 replaced")]
    assert all(wake is False for _dev, wake in reads)
    detail["drive_health"]["findings"] = [{"code": "failed_test", "params": {}, "severity": "now"}]
    with pytest.raises(boxes_act.Refused) as e:
        real_doers["manage.alert.ack"]("drive:sdb", PERSON)
    assert e.value.key == "on_the_box"


def test_the_machine_doers_use_the_machine_routes_own_code(real_doers, monkeypatch):
    from starlette.exceptions import HTTPException

    from backend.api import vms

    asked = []

    async def action(vm_id, req, principal):
        asked.append((vm_id, req.action, principal.username))
        return {"status": "ok", "state": "stopped"}

    monkeypatch.setattr(vms, "execute_vm_action", action)
    assert real_doers["manage.vm.force_off"]("v1", PERSON) == {"state": "stopped"}
    assert asked == [("v1", "force_off", "den")]

    async def refuse(vm_id, req, principal):
        raise HTTPException(409, "Only a running machine can be restarted.")

    monkeypatch.setattr(vms, "execute_vm_action", refuse)
    with pytest.raises(boxes_act.Refused) as e:
        real_doers["manage.vm.force_off"]("v1", PERSON)
    assert e.value.key == "failed" and "running" in str(e.value)


# --- the routes ------------------------------------------------------------------------------------------
def _confirm(client, headers, action, target):
    r = client.post("/api/confirmations", json={"action": action, "target": target}, headers=headers)
    assert r.status_code == 200, r.text
    return {**headers, "X-Confirm-Token": r.json()["token"]}


@pytest.mark.real_confirmations
def test_the_action_route_checks_here_first_and_confirms(client, auth_headers, two, at_once, said):
    two.managed()
    _linked(two)
    url = f"/api/boxes/{B}/actions"
    r = client.post(url, json={"op": "manage.app.start", "target": "immich"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    job = r.json()["job"]
    assert client.get(f"/api/boxes/{B}/jobs/{job}", headers=auth_headers).json()["state"] == "done"
    r = client.post(url, json={"op": "manage.app.stop", "target": "immich"}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "boxes.app_stop" and len(at_once) == 1
    headers = _confirm(client, auth_headers, "boxes.app_stop", "cellar › immich")
    assert client.post(url, json={"op": "manage.app.stop", "target": "immich"}, headers=headers).status_code == 200
    assert client.post(url, json={"op": "manage.users.add"}, headers=auth_headers).json()["error"] == "boxes_unknown_op"
    assert (
        client.post("/api/boxes/nope/actions", json={"op": "manage.app.start"}, headers=auth_headers).status_code == 400
    )
    assert client.get(f"/api/boxes/nope/jobs/{job}", headers=auth_headers).status_code == 404
    r = client.post(url, json={"op": "manage.app.start", "target": "immich", "req": "zz"}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "boxes_bad_request"


def test_lower_of_both_a_person_without_the_right_here_is_refused_here(client, two, at_once):
    from tests.test_docker_unmask import _token_for

    two.managed()
    _linked(two)
    headers = _token_for(client, "aud" + secrets.token_hex(3), "auditor")  # system:view, no apps
    r = client.post(f"/api/boxes/{B}/actions", json={"op": "manage.app.start", "target": "immich"}, headers=headers)
    assert r.status_code == 403 and r.json()["error"] == "boxes_no_right_here" and at_once == []


def test_an_api_token_never_acts_on_another_box(client, auth_headers, two, at_once):
    two.managed()
    r = client.post(
        "/api/tokens",
        json={"name": "t" + secrets.token_hex(3), "scopes": ["*"], "role_id": "superadmin"},
        headers=auth_headers,
    )
    if r.status_code != 200:
        pytest.skip(f"no API tokens here: {r.status_code}")
    token = r.json().get("token") or r.json().get("raw_token")
    headers = {"Authorization": f"Bearer {token}"}
    r = client.post(f"/api/boxes/{B}/actions", json={"op": "manage.app.start", "target": "x"}, headers=headers)
    assert r.status_code == 403 and at_once == []
    assert client.post(f"/api/boxes/{B}/link", headers=headers).status_code == 403


def test_the_link_routes(client, auth_headers, two, logged):
    two.managed()
    r = client.post(f"/api/boxes/{B}/link", headers=auth_headers)
    assert r.status_code == 200, r.text
    request = r.json()["url"].split("link.", 1)[1]
    two.be(B)
    r = client.post("/api/boxes/link-info", json={"request": request}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["box"] == "attic" and r.json()["person"] == "admin"
    assert r.json()["as"] == "admin" and r.json()["can_link"] is True
    r = client.post("/api/boxes/link-accept", json={"request": request}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed"
    r = client.post(
        "/api/boxes/link-accept", json={"request": request, "current_password": "nope"}, headers=auth_headers
    )
    assert r.status_code == 403
    r = client.post(
        "/api/boxes/link-accept", json={"request": request, "current_password": PASSWORD}, headers=auth_headers
    )
    assert r.status_code == 200 and r.json()["as"] == "admin"
    r = client.post("/api/boxes/link-info", json={"request": request}, headers=auth_headers)
    assert r.status_code == 404
    r = client.post(
        "/api/boxes/link-accept", json={"request": request, "current_password": PASSWORD}, headers=auth_headers
    )
    assert r.status_code == 404 and r.json()["error"] == "boxes_no_request"
    managers = client.get("/api/boxes/managers", headers=auth_headers).json()
    assert managers["boxes"][0]["accounts"][0]["their_name"] == "admin"
    two.be(A)
    card = client.get(f"/api/boxes/{B}", headers=auth_headers).json()
    assert card["me"] == {"linked_as": "admin", "can_link": True}
    assert client.get("/api/boxes", headers=auth_headers).json()["boxes"][0]["me"]["linked_as"] == "admin"
    r = client.delete(f"/api/boxes/{B}/link", headers=auth_headers)
    assert r.status_code == 200 and r.json()["told"] is True
    text = json.dumps(logged)
    assert request not in text and "password" not in text.replace("boxes.password_refused", "")


def test_a_kid_or_guest_cannot_link(client, two):
    from tests.test_docker_unmask import _token_for

    two.managed()
    headers = _token_for(client, "sha" + secrets.token_hex(3), "share_user")
    assert client.post("/api/boxes/link-accept", json={"request": "x" * 40}, headers=headers).status_code == 409
    kid = _token_for(client, "kid" + secrets.token_hex(3), "kid")
    assert client.post(f"/api/boxes/{B}/link", headers=kid).status_code == 403
    assert client.post("/api/boxes/link-accept", json={"request": "x" * 40}, headers=kid).status_code == 403


def test_a_link_refusal_is_said(client, auth_headers, two, monkeypatch):
    two.managed()
    assert client.post("/api/boxes/nope/link", headers=auth_headers).status_code == 404
    monkeypatch.setattr(
        peer_link, "_post", lambda url, env: (_ for _ in ()).throw(peer_link.LinkError("unreachable", "x"))
    )
    r = client.post(f"/api/boxes/{B}/link", headers=auth_headers)
    assert r.status_code == 503 and r.json()["error"] == "boxes_not_sure"
    two.be(B)
    r = client.post(
        "/api/boxes/link-accept", json={"request": "y" * 40, "current_password": PASSWORD}, headers=auth_headers
    )
    assert r.status_code == 404


def test_unlinking_an_account_on_the_managed_box(client, auth_headers, two):
    from tests.test_docker_unmask import _token_for

    two.managed()
    _linked(two)
    two.be(B)
    other = _token_for(client, "oth" + secrets.token_hex(3), "share_user")
    url = f"/api/boxes/managers/{A}/accounts/{ADMIN_ID}"
    assert client.delete(url, headers=other).status_code == 403  # not theirs, not an administrator
    assert client.delete(url, headers=auth_headers).json() == {"ok": True}
    assert client.delete(url, headers=auth_headers).status_code == 404


def test_deleting_a_person_unlinks_them(client, auth_headers, two, monkeypatch):
    gone = []
    monkeypatch.setattr(boxes_act, "forget_person", lambda uid: gone.append(uid) or 0)
    user = _user("share_user")
    r = client.delete(f"/api/users/{user['id']}", headers=auth_headers)
    if r.status_code == 428:
        r = client.delete(
            f"/api/users/{user['id']}",
            headers=_confirm(client, auth_headers, r.json()["action"], r.json().get("target", "")),
        )
    assert r.status_code == 200, r.text
    assert gone == [user["id"]]
