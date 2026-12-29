"""Restart at 03:00 when an update needs one (Kiboto OS): the plan, the night and what is left of it.

A made-up machine with a clock of its own: what waits for a restart, what is at work, and machines that
stop, stop late or not at all."""

import asyncio
import datetime as dt
import json

import pytest

from backend import config
from backend.api import containers
from backend.api import vms as vms_api
from backend.errors import SaidError
from backend.services import night_look, night_restart, night_state, power_schedule, vm_household

EVENING = dt.datetime(2026, 12, 28, 20, 0, 5)
KERNEL = ["linux-image-6.12.73-amd64"]


class Box:
    """The machine: its clock, its machines, and whether it restarts."""

    def __init__(self):
        self.now, self.boot = EVENING, "boot-1"
        self.needs, self.never, self.work = KERNEL, None, None
        self.vms, self.light = {"v1": "media", "v2": "office"}, {"notes": True, "print": False}
        self.up, self.stubborn, self.started = {*self.vms, *self.light}, set(), []
        self.asked, self.restarts, self.takes_it, self.apt = [], 0, True, False
        self.told, self.events, self.during = [], [], None

    def running(self):
        return {
            "vms": [{"id": i, "name": n} for i, n in self.vms.items() if i in self.up],
            "light": [{"name": n, "autostart": a, "wait": 60} for n, a in self.light.items() if n in self.up],
        }

    def shut_down(self, machines):
        self.asked.append(self.now)
        self.now += dt.timedelta(seconds=40)
        self.up &= self.stubborn
        if self.during:
            self.during()
        return self.running()

    def start_vm(self, vm_id):
        self.started.append(vm_id)
        self.up.add(vm_id)
        return ""

    def start_light(self, name):
        self.started.append(name)
        self.up.add(name)
        return {}

    def reboot(self, action):
        assert action == "reboot" and not self.up & {*self.vms, *self.light}, "a machine was still running"
        self.restarts += 1
        return {"started": self.takes_it, "how": "", "error": "" if self.takes_it else "refused"}

    def comes_back(self):
        """The machine restarted: another boot, nothing waits any more, only what starts by itself runs."""
        self.boot, self.needs = self.boot + "+", None
        self.now += dt.timedelta(minutes=2)
        self.up = {*self.vms, *(n for n, auto in self.light.items() if auto)}

    def run_until(self, hour, minute=0, day=29):
        """The loop, once a minute, as far as this time of the night."""
        end, did = dt.datetime(2026, 12, day, hour, minute), []
        while self.now < end:
            self.now += dt.timedelta(seconds=61)
            did.append(night_restart.tick(self.start_vm))
            if did[-1] == "restarting":
                break
        return [d for d in did if d]


@pytest.fixture
def box(tmp_path, monkeypatch):
    b = Box()
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(power_schedule, "STATE_FILE", str(tmp_path / "ps.json"))
    monkeypatch.setattr(vm_household, "PATH", str(tmp_path / "vmh.json"))
    monkeypatch.setitem(night_restart._blocked, "until", 0.0)
    monkeypatch.setattr(night_restart.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(night_restart, "_now", lambda: b.now)
    monkeypatch.setattr(night_restart, "boot_id", lambda: b.boot)
    monkeypatch.setattr(night_restart, "restart_needs", lambda: b.needs)
    monkeypatch.setattr(night_look, "never", lambda: b.never)
    monkeypatch.setattr(night_look, "work", lambda: b.work)
    monkeypatch.setattr(night_look, "passphrase", lambda: None)
    machines = night_restart.night_machines
    monkeypatch.setattr(machines, "running", b.running)
    monkeypatch.setattr(machines, "shut_down", b.shut_down)
    monkeypatch.setattr(machines, "_vms", lambda: b.running()["vms"])
    monkeypatch.setattr(machines, "_light", lambda: b.running()["light"])
    monkeypatch.setattr(machines.lxc_machines, "start", b.start_light)
    monkeypatch.setattr(
        machines.vm_qemu, "save_fields", lambda vm_id, fields, drop=(): b.events.append((vm_id, fields))
    )
    monkeypatch.setattr(night_restart.host_power, "run", b.reboot)
    monkeypatch.setattr(night_restart.host_power, "updates_hold_it", lambda: b.apt)
    monkeypatch.setattr(night_restart, "_event", lambda level, english, key, name="": b.events.append((key, name)))
    b.tell = night_restart._tell
    monkeypatch.setattr(
        night_restart,
        "_tell",
        lambda level, title, message, kind, words="msg", **params: b.told.append(
            (kind if kind != "not" else f"not_{words}", title, message)
        ),
    )
    return b


JOB = {"code": "job", "name": "Photos to the garage"}


# --- planning -------------------------------------------------------------------------------------------


def test_nothing_happens_by_itself_until_somebody_asks(box):
    assert box.run_until(6) == [] and box.restarts == 0 and box.asked == []
    assert night_restart.view()["auto"] is False


def test_tonight_restarts_after_two_free_looks_and_says_so_afterwards(box):
    shown = night_restart.plan("sam")
    assert (shown["phase"], shown["night"], shown["by"], shown["tonight"]) == ("planned", "2026-12-29", "person", True)
    assert shown["machines"] == 4 and shown["saved"] is False
    assert ("asked", "sam") in box.events
    assert box.run_until(6) == ["free", "restarting"]
    assert box.restarts == 1 and dt.time(3, 2) <= box.now.time() < dt.time(3, 6)
    asked_at = night_state.state()["acting"]["at"]
    box.comes_back()
    box.started.clear()
    assert night_restart.tick(box.start_vm) == "restarted"
    clock = dt.datetime.fromtimestamp(asked_at).strftime("%H:%M")
    assert [t[:2] for t in box.told] == [("ok", f"Restarted at {clock} to finish updates")]
    # the light machine that does not start with Kiboto ran before, so it runs again; the others are Kiboto's own start
    assert box.started == ["print"]
    st = night_state.state()
    assert st["plan"] is None and st["acting"] is None and st["stopped"] is None
    assert box.run_until(6) == [] and box.restarts == 1


@pytest.mark.parametrize(
    ("at", "night", "tonight"),
    [
        (dt.datetime(2026, 12, 28, 23, 59), "2026-12-29", True),
        (dt.datetime(2026, 12, 29, 0, 1), "2026-12-29", True),
        (dt.datetime(2026, 12, 29, 2, 59), "2026-12-29", True),
        (dt.datetime(2026, 12, 29, 3, 0), "2026-12-30", False),
        (dt.datetime(2026, 12, 29, 4, 59), "2026-12-30", False),
        (dt.datetime(2026, 12, 31, 5, 0), "2027-01-01", True),
    ],
)
def test_which_night_is_meant(box, at, night, tonight):
    box.now = at
    shown = night_restart.plan("sam")
    assert (shown["night"], shown["tonight"]) == (night, tonight)


def test_a_plan_outlives_a_restart_of_kiboto_but_not_one_of_the_machine(box, monkeypatch):
    night_restart.plan("sam")
    monkeypatch.setattr(night_restart, "RUN", "another run of Kiboto")
    assert box.run_until(6)[-1] == "restarting"
    night_state.change(acting=None, stopped=None)
    box.now, box.up = EVENING, set()
    night_restart.plan("sam")
    box.boot = "boot-2"  # somebody restarted it in the evening, and something new waits again
    assert box.run_until(6) == ["dropped"] and box.restarts == 1


def test_not_when_nothing_waits_any_more(box):
    night_restart.plan("sam")
    box.needs = None
    assert box.run_until(6) == ["dropped"] and box.restarts == 0
    with pytest.raises(SaidError):
        night_restart.plan("sam")


def test_called_off(box):
    night_restart.plan("sam")
    assert night_restart.call_off("alex")["phase"] == "offer"
    assert box.run_until(6) == [] and box.restarts == 0
    assert ("called_off", "alex") in box.events
    assert night_restart.call_off("alex")["phase"] == "offer"  # nothing to call off: no second line
    assert box.events.count(("called_off", "alex")) == 1


def test_a_missed_night_is_not_made_up(box):
    night_restart.plan("sam")
    box.now = dt.datetime(2026, 12, 29, 9, 0)  # Kiboto did not run between 03:00 and 05:00
    assert night_restart.tick(box.start_vm) == "not"
    assert box.restarts == 0 and box.asked == []
    assert box.told[0][0] == "not_missed" and night_restart.view()["last_night"] == {"code": "missed"}


# --- the setting ------------------------------------------------------------------------------------------


def test_the_setting_plans_and_says_so_hours_before(box):
    assert night_restart.set_auto(True)["phase"] == "planned"
    shown = night_restart.view()
    assert (shown["by"], shown["night"], shown["auto"]) == ("kiboto", "2026-12-29", True)
    assert [t[0] for t in box.told] == ["planned"] and "new Linux kernel" in box.told[0][2]
    assert box.run_until(6)[-1] == "restarting"


def test_the_setting_never_takes_a_night_that_has_begun(box):
    box.now = dt.datetime(2026, 12, 29, 0, 30)
    assert night_restart.set_auto(True)["phase"] == "offer"
    assert box.run_until(4, 59) == [] and box.told == []
    assert box.run_until(5, 5) == ["planned"]
    assert night_restart.view()["night"] == "2026-12-30"


def test_calling_one_off_skips_that_night_only(box):
    night_restart.set_auto(True)
    assert night_restart.call_off("sam")["phase"] == "called_off"
    assert box.run_until(4, 59) == [] and box.restarts == 0
    assert box.run_until(5, 5) == ["planned"] and night_restart.view()["night"] == "2026-12-30"


def test_after_calling_it_off_a_person_can_still_have_it(box):
    night_restart.set_auto(True)
    night_restart.call_off("sam")
    assert night_restart.plan("sam")["phase"] == "planned"
    assert box.run_until(6)[-1] == "restarting"


def test_switching_it_off_drops_its_own_plan_not_a_persons(box):
    night_restart.set_auto(True)
    assert night_restart.set_auto(False)["phase"] == "offer"
    night_restart.plan("sam")
    night_restart.set_auto(True)
    assert night_restart.set_auto(False)["phase"] == "planned"


def test_no_restart_every_night_for_the_same_packages(box):
    night_restart.set_auto(True)
    box.run_until(6)
    box.comes_back()
    box.needs = KERNEL  # asked for again right after it
    assert box.run_until(23, 50) == ["restarted"]
    box.needs, night_restart._blocked["until"] = [*KERNEL, "libc6"], 0.0
    assert night_restart.tick(box.start_vm) == "planned"


def test_nothing_is_planned_by_itself_where_nobody_could_type_the_passphrase(box):
    box.never = {"code": "passphrase"}
    shown = night_restart.set_auto(True)
    assert (shown["phase"], shown["why"]) == ("never", {"code": "passphrase"})
    assert box.run_until(6) == [] and box.told == [] and box.restarts == 0
    with pytest.raises(SaidError):
        night_restart.plan("sam")


# --- the night ---------------------------------------------------------------------------------------------


def test_it_waits_for_work_and_goes_on_when_that_is_done(box):
    night_restart.plan("sam")
    box.work = JOB
    did = box.run_until(4, 0)
    assert set(did) == {"waiting"} and 10 <= len(did) <= 13  # every five minutes
    shown = night_restart.view()
    assert (shown["phase"], shown["why"]) == ("waiting", JOB)
    box.work = None
    assert box.run_until(6) == ["free", "restarting"]
    assert box.now.time() < dt.time(4, 15) and len(box.asked) == 1


def test_work_until_five_means_not_that_night(box):
    night_restart.plan("sam")
    box.work = JOB
    assert box.run_until(6)[-1] == "not"
    assert box.restarts == 0 and box.asked == [] and box.told[0][0] == "not_busy"
    shown = night_restart.view()
    assert (shown["phase"], shown["last_night"]) == ("offer", JOB)
    box.work = None
    assert box.run_until(23, 0) == []  # a person's plan was for that one night


def test_work_that_starts_between_the_two_looks_is_seen(box):
    night_restart.plan("sam")
    assert box.run_until(3, 1) == ["free"]
    box.work = JOB
    assert set(box.run_until(3, 30)) == {"waiting"} and box.asked == []


def test_called_off_during_the_second_look_leaves_the_machines_alone(box, monkeypatch):
    night_restart.plan("sam")
    looks = []

    def work():
        looks.append(1)
        if len(looks) == 2:
            night_restart.call_off("sam")

    monkeypatch.setattr(night_look, "work", work)
    assert box.run_until(6) == ["free", "called off"]
    assert box.asked == [] and box.started == [] and box.restarts == 0


def test_called_off_while_the_machines_shut_down(box, monkeypatch):
    night_restart.plan("sam")
    box.during = lambda: night_restart.call_off("sam")
    after = []
    monkeypatch.setattr(night_look, "work", lambda: after.append(1) if box.asked else None)
    assert box.run_until(6) == ["free", "called off"]
    assert after == []  # it is over: nothing is looked at any more, the machines start at once
    assert box.restarts == 0 and sorted(box.started) == ["notes", "print", "v1", "v2"] and box.told == []


def test_work_that_starts_while_the_machines_shut_down_brings_them_back(box):
    night_restart.plan("sam")
    box.during = lambda: setattr(box, "work", JOB)
    did = box.run_until(3, 7)
    assert did[-1] == "waiting" and box.restarts == 0 and sorted(box.started) == ["notes", "print", "v1", "v2"]
    box.work = None
    assert box.run_until(6)[-1] == "not"  # it began again the second time: the machines are left alone now
    assert len(box.asked) == 2 and box.restarts == 0 and box.up == {*box.vms, *box.light}


def test_a_copy_chosen_after_planning_is_never_started_at_night(box):
    night_restart.plan("sam")
    box.never = {"code": "copy_next"}
    assert night_restart.view()["phase"] == "never"
    assert box.run_until(6) == ["not"] and box.asked == [] and box.told[0][0] == "not_cannot"


@pytest.mark.parametrize("who", ["v1", "print"])
def test_a_machine_that_does_not_stop_keeps_everything_running(box, who):
    night_restart.plan("sam")
    box.stubborn = {who}
    assert box.run_until(3, 10) == ["free", "not"]
    assert box.restarts == 0 and box.up == {*box.vms, *box.light} and who not in box.started
    name = box.vms.get(who, who)
    assert box.told[0][0] == ("not_light" if who == "print" else "not_machine") and name in box.told[0][2]
    minutes = 2 if who == "v1" else 1
    assert night_restart.view()["last_night"] == {
        "code": "machine",
        "name": name,
        "minutes": minutes,
        "light": who == "print",
    }
    # it stops after all, half an hour later: started again as well
    box.run_until(3, 40)
    box.up.discard(who)
    night_restart.tick(box.start_vm)
    assert box.started[-1] == who and night_state.state()["late"] is None


@pytest.mark.parametrize("who", ["v1", "print"])
def test_a_machine_turned_off_by_hand_afterwards_stays_off(box, who, monkeypatch):
    """The person presses the button that ends it: the real routes, as the page and the assistant call them."""
    night_restart.plan("sam")
    box.stubborn = {who}
    assert box.run_until(3, 10) == ["free", "not"] and night_state.state()["late"]

    async def gone(vm_id, force=False):
        box.up.discard(vm_id)
        return True

    def light_gone(name, force):
        box.up.discard(name)
        return {}

    dropped = []
    monkeypatch.setattr(vms_api.vm_qemu, "_load_vms", lambda: [{"id": "v1", "name": "media", "state": "running"}])
    monkeypatch.setattr(vms_api.vm_qemu, "save_fields", lambda vm_id, fields, drop=(): dropped.extend(drop))
    monkeypatch.setattr(vms_api.vm_qemu, "async_stop_qemu", gone)
    monkeypatch.setattr(containers, "_usable", lambda *a: None)
    monkeypatch.setattr(containers.lxc_machines, "stop", light_gone)
    if who == "v1":
        asyncio.run(vms_api.execute_vm_action(who, vms_api.VmActionRequest(action="force_off"), None))
        assert "start_again" in dropped  # nor does the next start of the NAS bring it back
    else:
        asyncio.run(containers.stop_container(who, containers.LightMachineStop(force=True)))
    started = list(box.started)
    box.run_until(5)
    assert box.started == started and who not in box.up and night_state.state()["late"] is None


def test_a_machine_that_never_stops_is_not_left_shutting_down(box):
    night_restart.plan("sam")
    box.stubborn = {"v1"}
    box.run_until(4, 30)
    assert ("v1", {"state": "running"}) in box.events and night_state.state()["late"] is None
    assert "v1" not in box.started


def test_by_itself_the_machines_are_not_shut_down_for_nothing_every_night(box):
    night_restart.set_auto(True)
    box.stubborn = {"v1"}
    assert box.run_until(6)[-1] == "not" and len(box.asked) == 1
    assert night_restart.view()["held_off"] is True  # the card says why nothing is planned
    assert box.run_until(23, 0, day=31) == [] and len(box.asked) == 1
    night_restart._blocked["until"] = 0.0
    box.now += dt.timedelta(days=7)
    assert night_restart.tick(box.start_vm) == "planned"


def test_a_restart_the_system_refuses(box):
    night_restart.plan("sam")
    box.takes_it = False
    assert box.run_until(6) == ["free", "not"]
    assert box.up == {*box.vms, *box.light} and box.told[0][0] == "not_refused"
    assert night_state.state()["acting"] is None


def test_apt_that_takes_its_lock_at_that_moment_is_waited_for(box):
    night_restart.plan("sam")
    box.takes_it, box.apt = False, True
    assert box.run_until(3, 7)[-1] == "waiting" and night_restart.view()["why"] == {"code": "debian"}
    box.takes_it = True
    assert box.run_until(6)[-1] == "restarting"


def test_a_restart_that_was_taken_and_never_came(box):
    night_restart.plan("sam")
    box.run_until(6)
    assert box.up == set()
    assert night_restart.tick(box.start_vm) == "restarting"  # it is going down: nothing is started now
    assert box.started == []
    box.now += dt.timedelta(minutes=11)
    assert night_restart.tick(box.start_vm) == "not"
    assert box.up == {*box.vms, *box.light} and box.told[0][0] == "not_refused"


def test_kiboto_restarted_in_the_middle_brings_the_light_machines_back(box, monkeypatch):
    night_restart.plan("sam")
    monkeypatch.setattr(box, "during", lambda: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        box.run_until(6)
    box.during = None
    monkeypatch.setattr(night_restart, "RUN", "another run of Kiboto")
    night_restart.tick(box.start_vm)
    # the virtual ones are marked to start again, which Kiboto's own start does: never two starts at once
    assert sorted(box.started) == ["notes", "print"]
    assert night_state.state()["stopped"] is None and len(box.asked) == 1
    box.up |= {"v1", "v2"}
    assert box.run_until(6) == ["free", "restarting"]  # it looks again, a few minutes later


def test_a_light_machine_whose_storage_comes_late_is_tried_again(box, monkeypatch):
    night_restart.plan("sam")
    box.run_until(6)
    box.comes_back()

    def not_yet(name):
        raise RuntimeError("its disk is not there")

    monkeypatch.setattr(night_restart.night_machines.lxc_machines, "start", not_yet)
    night_restart.tick(box.start_vm)
    assert [c["name"] for c in night_state.state()["stopped"]["light"]] == ["print"]
    for _ in range(12):
        box.now += dt.timedelta(seconds=61)
        night_restart.tick(box.start_vm)
    assert ("not_back", "print") in box.events and night_state.state()["stopped"] is None


def test_dont_start_any_machines_holds_after_the_restart(box):
    night_restart.plan("sam")
    box.run_until(6)
    box.comes_back()
    vm_household.update({"start_none": True})
    night_restart.tick(box.start_vm)
    assert box.started == [] and night_state.state()["stopped"] is None


def test_machines_that_cannot_be_listed_are_never_cut_off(box, monkeypatch):
    night_restart.plan("sam")

    def lost():
        raise RuntimeError("no answer")

    monkeypatch.setattr(night_restart.night_machines, "running", lost)
    assert night_restart.view()["machines"] == 0
    assert box.run_until(6) == ["free", "not"] and box.restarts == 0


# --- beside the power schedule -----------------------------------------------------------------------------


def _schedule(monkeypatch, tmp_path, off, days=range(7)):
    clock = tmp_path / "wakealarm"
    clock.write_text("")
    monkeypatch.setattr(power_schedule, "RTC_PATHS", (str(clock),))
    power_schedule.save(True, off, "07:00", list(days))


@pytest.mark.parametrize("off", ["23:30", "01:00", "04:30"])
def test_a_machine_that_switches_off_that_night_needs_no_restart_of_its_own(box, monkeypatch, tmp_path, off):
    night_restart.plan("sam")
    _schedule(monkeypatch, tmp_path, off)
    shown = night_restart.view()
    assert (shown["phase"], shown["power"]) == ("power", {"off_at": off, "wake_at": "07:00"})
    with pytest.raises(SaidError):
        night_restart.plan("sam")
    box.now = dt.datetime(2026, 12, 28, 23, 0)
    if off == "04:30":
        assert box.run_until(6) == ["dropped"] and box.restarts == 0 and box.told == []


def test_a_schedule_for_other_nights_or_later_changes_nothing(box, monkeypatch, tmp_path):
    _schedule(monkeypatch, tmp_path, "01:00", days=[1, 2])  # 28 December 2026 is a Monday
    assert night_restart.plan("sam")["phase"] == "planned"
    _schedule(monkeypatch, tmp_path, "06:30")
    assert night_restart.view()["phase"] == "planned"


def test_next_off_after_it_switched_off_or_was_put_back(monkeypatch, tmp_path):
    monkeypatch.setattr(power_schedule, "STATE_FILE", str(tmp_path / "ps.json"))
    assert power_schedule.next_off(EVENING) is None
    _schedule(monkeypatch, tmp_path, "01:00")
    at = dt.datetime(2026, 12, 29, 0, 30)
    assert power_schedule.next_off(at)["at"] == dt.datetime(2026, 12, 29, 1, 0)
    st = power_schedule.state()
    power_schedule.atomic_write_json(power_schedule.STATE_FILE, {**st, "postponed_min": 60})
    assert power_schedule.next_off(at)["at"] == dt.datetime(2026, 12, 29, 2, 0)
    power_schedule.atomic_write_json(power_schedule.STATE_FILE, {**st, "last_off": "2026-12-28"})
    assert power_schedule.next_off(at)["at"] == dt.datetime(2026, 12, 30, 1, 0)


# --- the loop, and Companion ---------------------------------------------------------------------------------


def test_an_error_never_ends_the_loop(box, monkeypatch):
    def broken(_start_vm=None):
        raise LookupError("x")

    monkeypatch.setattr(night_restart, "tick", broken)
    assert night_restart.loop_once() == "failed"


def test_companion_never_restarts_the_machine_it_is_a_guest_on(box, monkeypatch):
    night_restart.plan("sam")
    monkeypatch.setattr(night_restart.runtime, "managed_host", lambda: False)
    assert box.run_until(6) == [] and box.restarts == 0


def test_a_damaged_state_reads_as_nothing_planned(box, tmp_path):
    (tmp_path / "night_restart.json").write_text('{"auto": "yes", "plan": 3, "skip": null}')
    assert night_state.state() == night_state.EMPTY


@pytest.mark.parametrize("night", ["", "soon", 5, None])
def test_a_damaged_date_stops_neither_the_page_nor_the_nights(box, tmp_path, night):
    good = night_restart.plan("sam") and night_state.state()
    last = {"night": "2026-12-28", "at": "never", "result": "not"}
    broken = {**good, "plan": {**good["plan"], "night": night}, "skip": night, "last": last, "auto": True}
    broken |= {"late": {"vms": [{"id": "v1"}], "until": 1}, "stopped": {"light": "notes"}}
    (tmp_path / "night_restart.json").write_text(json.dumps(broken))
    assert night_state.state() == {**night_state.EMPTY, "auto": True}
    assert night_restart.view()["phase"] == "offer"
    assert night_restart.loop_once(box.start_vm) == "planned"  # and the night is planned afresh
    assert box.run_until(6)[-1] == "restarting"


# --- called off at the last moment --------------------------------------------------------------------------


@pytest.fixture
def last_look(box, monkeypatch):
    """Something a person does during the very last look, after which nothing else was asked before."""

    def at_that_moment(act):
        def work():
            if box.asked and not at_that_moment.done:
                at_that_moment.done = True
                act()

        monkeypatch.setattr(night_look, "work", work)

    at_that_moment.done = False
    return at_that_moment


def test_called_off_during_the_last_look_means_no_restart(box, last_look):
    night_restart.plan("sam")
    last_look(lambda: night_restart.call_off("kim"))
    assert box.run_until(6) == ["free", "called off"]
    assert box.restarts == 0 and box.up == {*box.vms, *box.light} and box.told == []
    assert ("now", "") not in box.events and night_state.state()["acting"] is None


def test_the_setting_turned_off_during_the_last_look_means_no_restart(box, last_look):
    night_restart.set_auto(True)
    last_look(lambda: night_restart.set_auto(False))
    assert box.run_until(6)[-1] == "called off"
    assert box.restarts == 0 and box.up == {*box.vms, *box.light}


def test_a_plan_kiboto_made_is_nothing_without_the_setting(box, last_look):
    """However it was turned off: the last word is the state at that moment."""
    night_restart.set_auto(True)
    last_look(lambda: night_state.change(auto=False))
    assert box.run_until(6, day=30)[-2:] == ["called off", "dropped"] and box.restarts == 0


def test_once_asked_for_it_is_too_late_to_call_it_off(box):
    night_restart.plan("sam")
    box.run_until(6)
    assert night_restart.call_off("kim")["phase"] == "waiting" and ("called_off", "kim") not in box.events


def test_a_night_that_ends_leaves_a_newer_plan_alone(box):
    night_restart.plan("sam")
    box.stubborn = {"v1"}

    def another():
        night_restart.call_off("alex")
        night_state.change(plan={"night": "2026-12-30", "by": "person", "boot": box.boot, "needs": KERNEL})

    box.during = another
    assert box.run_until(3, 10) == ["free", "called off"]
    st = night_state.state()
    assert st["plan"]["night"] == "2026-12-30" and st["last"] is None and box.told == []


def test_the_setting_writes_its_own_line_when_it_changes(box):
    for on in (True, True, False, False):
        night_restart.set_auto(on, "kim")
    assert [e for e in box.events if e[0].startswith("auto")] == [("auto_on", "kim"), ("auto_off", "kim")]


@pytest.mark.parametrize("says", [True, False, OSError("x")])
def test_the_page_knows_what_cannot_be_seen(box, monkeypatch, says):
    def unseen():
        if isinstance(says, OSError):
            raise says
        return says

    monkeypatch.setattr(night_restart.night_own_work, "unseen", unseen)
    assert night_restart.view()["unseen"] is bool(says)


# --- the bell when the setting plans it, and the page's requests ------------------------------------------------


def test_the_restart_is_told_once_by_the_one_who_plans_it(box, monkeypatch, tmp_path):
    from backend.services import security_updates

    told = []
    monkeypatch.setattr(security_updates, "restart_needs", lambda root="": box.needs)
    monkeypatch.setattr(security_updates, "last_run", lambda *a, **k: {"when": None, "failed": False})

    def look():
        security_updates.watch(run=lambda *a, **k: None, send=lambda **kw: told.append(kw["message"]))
        return len(told)

    night_state.change(auto=True)
    assert look() == 0  # found just now: the setting has not had its turn
    night_state.change(plan={"night": "2026-12-29", "by": "kiboto", "boot": "boot-1", "needs": KERNEL})
    assert look() == 0 and look() == 0  # its own note said so
    box.needs = None
    look()
    box.needs = KERNEL
    night_state.change(plan=None)
    assert look() == 0 and look() == 1 and look() == 1  # it could not be planned here: told as ever, once
    assert "tonight at 03:00" in told[0] and "new Linux kernel" in told[0]


def test_what_the_bell_said_beforehand_is_over_with_the_plan(box, monkeypatch):
    from backend import state

    monkeypatch.setattr(night_restart, "_tell", box.tell)

    def notes(kind="update_night_planned"):
        return [e["level"] for e in state.Z_STATE.event_log if e.get("kind") == kind]

    before = len(notes())
    night_restart.set_auto(True)
    assert notes()[0] == "warning" and len(notes()) == before + 1  # the bell shows what needs a look
    night_restart.set_auto(False)
    assert notes()[0] == "info" and state.settle_events("update_night_planned") == 0
    night_restart.set_auto(True)
    assert notes()[0] == "warning" and len(notes()) == before + 2  # within the half hour: told again
    night_restart.call_off("alex")
    assert "warning" not in notes()
    box.now = dt.datetime(2026, 12, 29, 12, 0)
    night_restart.tick()
    box.run_until(6, day=30)
    box.comes_back()
    night_restart.tick()
    assert "warning" not in notes() and notes("update_night_ok")[0] == "success"
    told = next(e for e in state.Z_STATE.event_log if e.get("kind") == "update_night_ok")
    assert told["details"]["bell"] is True  # the bell shows it although it asks for nothing
    over = next(e for e in state.Z_STATE.event_log if e.get("kind") == "update_night_planned")
    assert "bell" not in over["details"]  # a plan that is over must not stand there as if it still held


def test_an_alert_names_no_packages_and_the_two_kinds_stay_apart(box, monkeypatch):
    """What the bell and the household's channels get: words for people, in every language; "planned" is another
    alert than "did not restart", which is one alert whatever the reason."""
    from backend import event_groups, i18n
    from backend.services import notifications

    sent = []
    monkeypatch.setattr(notifications, "send_notification", lambda **kw: sent.append(kw))
    monkeypatch.setattr(night_restart, "_tell", box.tell)
    night_restart._tell_planned(["linux-image-6.12.73+deb13-amd64", "libc6"])
    night_restart._tell_planned(["libc6"])
    for code in ("machine", "refused", "missed", "job", "passphrase"):
        night_restart._tell_not({"code": code, "name": "print", "light": code == "machine"})
    night_restart._tell_not({"code": "machine", "name": "media", "minutes": 2})
    assert "light machine “print”" in sent[2]["message"] and "virtual machine “media”" in sent.pop()["message"]
    assert sent[0]["message"].startswith("A new Linux kernel is waiting.")
    assert sent[1]["message"].startswith("Updates are waiting for a restart. You can call it off")
    titles = [s["text"]["title_key"] for s in sent]
    assert titles == ["alert.update_night_planned.title"] * 2 + ["alert.update_night_not.title"] * 5
    # a name only where it is what the alert is about: that machine
    assert [s["text"]["params"] for s in sent] == [{}, {}, {"name": "print"}, {}, {}, {}, {}]
    cards = [event_groups.group_of({"level": s["level"], "message": s["message"], "details": s["text"]}) for s in sent]
    planned, machine, other = cards[0], cards[2], cards[3]
    assert cards == [planned, planned, machine, other, other, other, other] and len({planned, machine, other}) == 3
    for s in sent:
        assert "linux-image" not in str(s) and "libc6" not in str(s)
        for lang in ("en", "de", "es", "fr", "zh"):
            said = [i18n.text(s["text"][k], "", s["text"]["params"], lang) for k in ("title_key", "msg_key")]
            assert all(said) and "{" not in "".join(said)
            assert lang != "en" or said == [s["title"], s["message"]]


URL = "/api/system/night-restart"


def test_the_page_says_whether_the_start_asks_or_only_may(box, monkeypatch):
    seen = night_restart.view()
    assert (seen["auto_never"], seen["tpm"]) == (False, False)
    for tpm in (False, True):
        monkeypatch.setattr(night_look, "passphrase", lambda t=tpm: {"code": "passphrase", "tpm": t})
        seen = night_restart.view()
        assert (seen["auto_never"], seen["tpm"]) == (True, tpm)


def test_the_page_plans_and_calls_off(box, client, auth_headers):
    assert client.get(URL, headers=auth_headers).json()["phase"] == "offer"
    planned = client.post(URL, headers=auth_headers, json={"tonight": True})
    assert planned.status_code == 200 and planned.json()["phase"] == "planned"
    assert night_state.state()["plan"]["night"] == "2026-12-29"
    assert client.post(URL, headers=auth_headers, json={"tonight": False}).json()["phase"] == "offer"
    assert client.put(URL, headers=auth_headers, json={"auto": True}).json()["auto"] is True
    assert ("auto_on", "admin") in box.events
    box.never = {"code": "passphrase"}
    refused = client.post(URL, headers=auth_headers, json={"tonight": True})
    assert refused.status_code == 409 and refused.json()["error"] == "night_restart"
    assert refused.json()["text"]["msg_key"] == "srv.night_cannot"


def test_only_who_may_restart_plans_it_and_companion_has_none(box, client, auth_headers, monkeypatch):
    from backend.users_db import create_scoped_api_token, get_user_by_username

    raw, _ = create_scoped_api_token(get_user_by_username("admin")["id"], "looks", scopes=["system:config"])
    looks = {"Authorization": f"Bearer {raw}"}
    assert client.get(URL, headers=looks).status_code == 200
    assert client.post(URL, headers=looks, json={"tonight": True}).status_code == 403
    assert client.put(URL, headers=looks, json={"auto": True}).status_code == 403
    client.cookies.clear()  # the sign-in of auth_headers
    assert client.get(URL).status_code == 401
    assert night_state.state() == night_state.EMPTY
    monkeypatch.setattr(night_restart.runtime, "managed_host", lambda: False)
    for answer in (
        client.get(URL, headers=auth_headers),
        client.post(URL, headers=auth_headers, json={"tonight": True}),
        client.put(URL, headers=auth_headers, json={"auto": True}),
    ):
        assert answer.status_code == 404


def test_the_power_schedules_loop_asks_it_too(box, monkeypatch):
    import asyncio

    from backend.api import power_schedule as loop

    asked = []
    monkeypatch.setattr(loop.power_schedule, "sleep_seconds", lambda: 0)
    monkeypatch.setattr(loop.power_schedule, "loop_once", lambda _off: None)

    def once(start_vm):
        asked.append(start_vm)
        raise asyncio.CancelledError

    monkeypatch.setattr(loop.night_restart, "loop_once", once)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(loop.power_schedule_loop(box.start_vm))
    assert asked == [box.start_vm]
