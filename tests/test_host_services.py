"""The services of Kiboto OS: how each one is, which may be started again, and why one stopped."""

import json
import os

import pytest

from backend.services import host_door, host_services, journal_log, services_page, vm_qemu

NOW = 1_767_000_000


def block(unit, active="active", sub="running", **more):
    info = {"Id": unit, "LoadState": "loaded", "ActiveState": active, "SubState": sub, "UnitFileState": "enabled"}
    info |= {"ActiveEnterTimestamp": f"@{NOW - 90_000}", "StateChangeTimestamp": f"@{NOW - 90_000}"}
    info |= {"ConditionResult": "yes", "ConditionTimestamp": f"@{NOW - 90_000}", "NRestarts": "0", **more}
    return "\n".join(f"{k}={v}" for k, v in info.items())


class Machine:
    def __init__(self, *blocks, units=(), restart=(0, "", ""), transient=(), gone=()):
        self.transient, self.gone = transient, gone
        self.shown, self.units, self.restart, self.ran = "\n\n".join(blocks), list(units), restart, []

    def __call__(self, cmd):
        self.ran.append(cmd)
        if "--property=Id,Transient,LoadState" in cmd:
            how = {u: ("yes", "loaded") for u in self.transient} | {u: ("no", "not-found") for u in self.gone}
            names = cmd[cmd.index("--") + 1 :]
            told = ["Id={}\nTransient={}\nLoadState={}".format(u, *how.get(u, ("no", "loaded"))) for u in names]
            return 0, "\n\n".join(told), ""
        if cmd[1] == "show":
            return 0, self.shown, ""
        if cmd[1] == "list-units":
            return 0, json.dumps(self.units), ""
        return self.restart


def states(*blocks):
    return {r["id"]: r for r in host_services.parse_systemctl_show("\n\n".join(blocks), NOW)}


def test_only_the_list_and_what_may_be_started_again():
    assert host_services.resolve_service("smbd.service")[0] == "smbd"
    for other in ("evil.service", "libvirtd", "cron", "", "smbd nmbd"):
        with pytest.raises(LookupError):
            host_services.resolve_service(other)
    again = {k for k, meta in host_services.CORE_SERVICES.items() if meta["restartable"]}
    # each of these is a right of the web process: a new one needs the owner's word
    assert again == {
        *("smbd", "nmbd", "nfs-server", "docker", "zfs-zed", "smartmontools"),
        *("kiboto-name", "systemd-resolved", "systemd-timesyncd", "kiboto-screen"),
    }


def test_the_page_word_for_each_state():
    seen = states(
        block("smbd.service"),
        block("nmbd.service", "failed", "failed"),
        block("kiboto-name.service", "activating", "auto-restart", NRestarts="1"),
        block("docker.service", NRestarts="7"),  # started again long ago: runs since
        block("zfs-zed.service", NRestarts="3", ActiveEnterTimestamp=f"@{NOW - 5}"),
        block("smartmontools.service", "inactive", "dead", ConditionResult="no"),
        block("ssh.service", "inactive", "dead", UnitFileState="disabled", ConditionResult="no", ConditionTimestamp=""),
        block("nfs-server.service", "inactive", "dead"),
        block("systemd-resolved.service", "activating", "start"),
        block("kiboto-screen.service", "inactive", "dead", UnitFileState="static"),
        "Id=systemd-timesyncd.service\nLoadState=not-found",
    )
    assert {k: r["state"] for k, r in seen.items()} == {
        "smbd": "running",
        "nmbd": "failed",
        "kiboto-name": "stopping",
        "docker": "running",
        "zfs-zed": "often",
        "smartmontools": "not_needed",
        "ssh": "off",
        "nfs-server": "stopped",
        "systemd-resolved": "starting",
        "kiboto-screen": "off",
    }
    assert seen["smbd"]["since"] == NOW - 90_000 and seen["nmbd"]["since"] == 0
    assert [k for k, r in seen.items() if not r["restartable"]] == ["kiboto-screen", "smartmontools", "ssh"]


def test_other_failed_parts_of_the_system_show_up():
    units = [
        {"unit": "cups.service", "active": "failed", "sub": "failed", "description": "CUPS password=Hunter2"},
        {"unit": "smbd.service", "active": "failed", "sub": "failed", "description": "ours"},
        {"unit": "cron.service", "active": "active", "sub": "running", "description": "Cron"},
        {"unit": "x.mount", "active": "active", "sub": "mounted", "description": "x"},
        {"unit": "a b;reboot", "active": "failed", "sub": "failed", "description": "?"},
        "nonsense",
    ]
    seen = host_services.list_services_here(do=Machine(block("smbd.service", "failed", "failed"), units=units))
    assert [u["unit"] for u in seen["others"]] == ["cups.service"] and "Hunter2" not in str(seen["others"])
    assert (seen["others_running"], seen["failed_count"], seen["total_count"]) == (1, 2, 1)
    assert host_services._others(lambda _cmd: (0, "no json", "")) == ([], 0)
    with pytest.raises(RuntimeError):
        host_services.list_services_here(do=lambda cmd: (1, "", "dbus error"))


def test_a_unit_that_runs_what_people_typed_says_only_that_it_failed():
    """The description of a command started by systemd-run is the command itself."""
    typed = "[systemd-run] /usr/bin/zebra --password-file x"
    names = ("run-p1-i2.service", "backup.service", "cups.service", "cron.service")
    units = [{"unit": u, "active": "failed", "sub": "failed", "description": typed} for u in names]
    seen = host_services.list_services_here(do=Machine(units=units, transient=("backup.service",)))
    assert {u["id"]: u["closed"] for u in seen["others"]} == dict(zip(names, (True, True, False, True), strict=True))
    assert [u["id"] for u in seen["others"] if "zebra" in str(u)] == ["cups.service"] and seen["failed_count"] == 4
    # when systemd does not say how they were made, none of them is shown
    silent = host_services._others(lambda cmd: (0, json.dumps(units), "") if cmd[1] == "list-units" else (1, "", "x"))
    assert all(u["closed"] and not u["description"] for u in silent[0])


def test_a_command_that_is_gone_when_systemd_is_asked_again_is_not_shown():
    """systemd says of a unit it does not know that nobody made it while the machine runs: its description, which is
    the command, stood on the page for one look."""
    units = [{"unit": u, "active": "failed", "description": "zebra --all"} for u in ("backup.service", "cups.service")]
    seen = host_services.list_services_here(do=Machine(units=units, gone=("backup.service",)))["others"]
    assert [(u["closed"], u["description"]) for u in seen] == [(True, ""), (False, "zebra --all")]


def test_a_virtual_machine_that_crashed_is_named_for_who_may_read_the_log(page, monkeypatch):
    names = ["kiboto-vm-ab12.service", "kiboto-vm-ab12-tpm.service", "kiboto-vm-ab12-fs0.service", "cron.service"]
    names.append("kiboto-vm-gone.service")
    page([], units=[{"unit": n, "active": "failed"} for n in names])
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [{"id": "ab12", "name": "Homelab"}, {"id": "cd34", "name": "X"}])
    assert [o.get("machine") for o in services_page.look(True)["others"]] == [*["Homelab"] * 3, None, "gone"]
    assert not [o for o in services_page.look(False)["others"] if "machine" in o]

    def broken():
        raise OSError("the list can't be read")

    monkeypatch.setattr(vm_qemu, "load_vms", broken)
    assert len(services_page.look(True)["others"]) == 5
    for damaged in ({"a": 1}, [1], None, [{"id": "ab12", "name": "  "}]):  # the page stays, with the machine's id
        monkeypatch.setattr(vm_qemu, "load_vms", lambda damaged=damaged: damaged)
        assert services_page.look(True)["others"][0]["machine"] == "ab12"


def test_one_without_a_reason_takes_none_from_the_others(page, monkeypatch):
    units = [{"unit": f"{n}.service", "active": "failed"} for n in ("a", "cron", "b", "c")]
    asked = page([row("no printer", n=1)], units=units)
    read = journal_log.read

    def refuses(service, *more):
        if service == "a.service":
            raise ValueError(journal_log.NO_SERVICE)
        return read(service, *more)

    monkeypatch.setattr(journal_log, "read", refuses)
    others = services_page.look(True)["others"]
    assert {o["id"]: "why" in o for o in others} == {
        **{"a.service": False, "cron.service": False},
        **{"b.service": True, "c.service": True},
    }
    assert "cron.service" not in [a[0] for a in asked]


def test_starting_one_again():
    machine = Machine(block("smbd.service"))
    assert host_services.restart_service_here("smbd", do=machine)["status"] == "restarted"
    assert machine.ran[0] == ["systemctl", "restart", "smbd.service"]
    for never in ("kiboto", "kiboto-door", "ssh", "kiboto-firewall", "kiboto-pools", "unattended-upgrades"):
        with pytest.raises(ValueError, match="cannot be restarted"):
            host_services.restart_service_here(never, do=machine)
        with pytest.raises(ValueError, match="cannot be restarted"):
            host_services.restart_service(never)
    with pytest.raises(RuntimeError):
        host_services.restart_service_here("smbd", do=Machine(restart=(1, "", "denied")))


class Screen(Machine):
    """systemd with the machine's own screen: whether it runs, and whether the start script brings it back."""

    def __init__(self, runs=True, comes_back=True):
        super().__init__(block("kiboto-screen.service"))
        self.runs, self.comes_back = runs, comes_back

    def __call__(self, cmd):
        if cmd[1] == "is-active":
            self.ran.append(cmd)
            return (0 if self.runs else 3), "", ""
        if cmd[1] == "stop":
            self.runs = False
        if cmd[0] == "/bin/sh":
            self.runs = self.comes_back
        return super().__call__(cmd)


def test_the_machines_own_screen_comes_back_and_never_over_a_login_prompt_in_use(monkeypatch):
    # tried on a machine: `systemctl restart` leaves the login prompt there, for the unit starts it when it ends
    machine = Screen()
    assert host_services.restart_service_here("kiboto-screen", do=machine)["status"] == "restarted"
    start = next(c for c in machine.ran if c[0] == "/bin/sh")[1]
    assert start.endswith("/packaging/kiboto-screen.sh") and os.path.isfile(start)
    assert machine.ran.index(["systemctl", "stop", "kiboto-screen.service"]) < machine.ran.index(["/bin/sh", start])
    assert not [c for c in machine.ran if "restart" in c[1]]
    # given up or taken off by its administrator: the login prompt is there, and somebody may use it
    off = Screen(runs=False)
    with pytest.raises(RuntimeError, match="does not run, so it was not started"):
        host_services.restart_service_here("kiboto-screen", do=off)
    assert [c[1] for c in off.ran] == ["is-active"]
    assert not states(block("kiboto-screen.service", "failed", "failed"))["kiboto-screen"]["restartable"]
    # somebody signs in there in that moment: the script leaves it to them, and the page says so
    monkeypatch.setattr(host_services, "SCREEN_SECS", 0)
    with pytest.raises(RuntimeError, match="did not come back"):
        host_services.restart_service_here("kiboto-screen", do=Screen(comes_back=False))


def test_through_the_door(monkeypatch):
    monkeypatch.setattr(host_services.door, "via", lambda op, fn, **kw: {"op": op, **kw})
    assert host_services.restart_service("smbd") == {"op": "host.restart_service", "service_id": "smbd"}
    monkeypatch.setattr(host_services, "restart_service_here", lambda sid: {"service_id": sid})
    assert host_door.OPERATIONS["host.restart_service"].run(service_id="smbd") == {"service_id": "smbd"}


# ---- why one stopped


@pytest.fixture
def page(monkeypatch):
    monkeypatch.setattr(services_page.time, "time", lambda: NOW)
    monkeypatch.setattr(host_services.time, "time", lambda: NOW)
    asked = []

    def make(rows, *blocks, units=()):
        machine = Machine(*blocks, units=units)
        monkeypatch.setattr(host_services, "list_services", lambda: host_services.list_services_here(do=machine))

        def read(service="", level="problems", since=0, before=0, skip=0, find=""):
            asked.append((service, level, since, before, find))
            if isinstance(rows, Exception):
                raise rows
            return {"rows": rows if not find else rows * 3, "ended": True}

        monkeypatch.setattr(journal_log, "read", read)
        return asked

    return make


def row(text, n=24, first=NOW - 130, at=NOW - 5):
    return {"text": text, "n": n, "first": first * 1_000_000, "at": at * 1_000_000, "level": 3, "who": "x"}


STOPPING = block("kiboto-name.service", "activating", "auto-restart", NRestarts="24")


def test_one_that_keeps_stopping_says_why_since_when_and_what_helps(page):
    page(
        [row("x.service: Failed with result 'exit-code'."), row("OSError: [Errno 98] Address already in use")], STOPPING
    )
    seen = services_page.look(True)
    (it,) = seen["services"]
    assert it["state"] == "stopping" and it["restarts"] == 24 and seen["failed_count"] == 1
    assert it["why"]["help"] == "port" and it["why"]["since"] == NOW - 130
    assert [line["text"][:7] for line in it["why"]["lines"]] == ["OSError", "x.servi"]  # as they happened
    assert "why" not in services_page.look(False)["services"][0]


@pytest.mark.parametrize(
    ("text", "help_with"),
    [
        ("write failed: No space left on device", "full"),
        ("cannot import 'den': no such pool available", "pool"),
        ("Bind for 0.0.0.0:53 failed: port is already allocated", "port"),
        ("Segmentation fault", ""),
    ],
)
def test_help_only_where_it_is_certain(page, text, help_with):
    page([row(text, n=1)], block("docker.service", "failed", "failed", StateChangeTimestamp=f"@{NOW - 1_000_000}"))
    why = services_page.look(True)["services"][0]["why"]
    assert why["help"] == help_with and why["since"] == NOW - 1_000_000


def test_a_failure_of_weeks_ago_is_looked_for_where_it_happened(page):
    asked = page([], block("docker.service", "failed", "failed", StateChangeTimestamp=f"@{NOW - 1_000_000}"))
    services_page.look(True)
    assert asked == [("docker", "problems", (NOW - 1_000_300) * 10**6, (NOW - 999_995) * 10**6, "")]


def test_started_again_just_now_is_only_bad_when_it_happens_again_and_again(page):
    again = block("docker.service", NRestarts="9", ActiveEnterTimestamp=f"@{NOW - 5}")
    asked = page([row("docker.service: Scheduled restart job, restart counter is at 9.")], again)
    assert services_page.look(False)["services"][0]["state"] == "stopping"
    assert asked[0] == ("docker", "all", (NOW - 600) * 10**6, NOW * 10**6, "Scheduled restart job")
    page([], again)
    assert services_page.look(False)["services"][0]["state"] == "running"


@pytest.mark.parametrize(
    ("runs_for", "every", "state"),
    [(20, 5, "stopping"), (70, 5, "running"), (150, 120, "stopping"), (250, 120, "running")],
)
def test_it_is_well_again_once_it_runs_longer_than_between_its_stops(page, monkeypatch, runs_for, every, state):
    up = NOW - runs_for
    page([], block("kiboto-name.service", NRestarts="17", ActiveEnterTimestamp=f"@{up}"))
    rows = [row("Scheduled restart job", at=up - n * every) for n in range(4)]
    monkeypatch.setattr(journal_log, "read", lambda *_a: {"rows": rows, "ended": True})
    assert services_page.look(False)["services"][0]["state"] == state


def test_the_list_is_there_even_when_the_log_is_not(page):
    page(RuntimeError("busy"), STOPPING, block("docker.service", NRestarts="9", ActiveEnterTimestamp=f"@{NOW - 5}"))
    seen = services_page.look(True)
    assert {s["id"]: s["state"] for s in seen["services"]} == {"docker": "running", "kiboto-name": "stopping"}


def test_other_failed_units_get_their_lines_too(page):
    page([row("no printer", n=1)], block("smbd.service"), units=[{"unit": "cups.service", "active": "failed"}])
    assert services_page.look(True)["others"][0]["why"]["lines"][0]["text"] == "no printer"


# ---- the API


def test_the_api(client, auth_headers, monkeypatch):
    services, restart = "/api/system/machine/services", "/api/system/machine/services/smbd/restart"
    monkeypatch.setattr(host_services.runtime, "managed_host", lambda: False)
    assert client.get(services, headers=auth_headers).json()["managed"] is False
    assert client.post(restart, headers=auth_headers).status_code == 409
    monkeypatch.setattr(host_services.runtime, "managed_host", lambda: True)
    assert client.get(f"{services}/smbd/logs", headers=auth_headers).status_code == 404  # the old one

    def fails(e):
        def do(*_a):
            raise e

        return do

    monkeypatch.setattr(services_page, "look", fails(RuntimeError("zebra")))
    failed = client.get(services, headers=auth_headers)
    assert failed.status_code == 500 and "zebra" not in failed.text
    monkeypatch.setattr(host_services, "restart_service", lambda sid: {"status": "restarted", "service_id": sid})
    assert client.post(restart, headers=auth_headers).json()["status"] == "restarted"
    for error, status in ((LookupError("zebra"), 404), (ValueError("no"), 400), (RuntimeError("zebra"), 502)):
        monkeypatch.setattr(host_services, "restart_service", fails(error))
        got = client.post(restart, headers=auth_headers)
        assert got.status_code == status and "zebra" not in got.text
