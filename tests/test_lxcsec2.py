"""lxcsec-2: Add a desktop, Remove the desktop and Screen ask the same password as a light machine's terminal
(checked by the server: a permit for that purpose, the password remembered in this session, or the asking off),
and every light machine has a process limit (cgroup pids.max), changeable under Size, from its next start."""

import json
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from backend.api import containers as containers_api
from backend.api import elevation_auth, terminal
from backend.services import host_terminal, light_pass, lxc_desktop, lxc_host, lxc_machines, lxc_rules, terminal_gate
from backend.services import lxc_options as o
from backend.services.lxc_rules import Refused
from tests.test_lxc_host import _made, box  # noqa: F401 (the fixture)
from tests.test_terminal import _principal


def _person(created: float = 1000.0, **extra):
    return _principal("*", created_at=created, **extra)


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(host_terminal, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(terminal, "log_security_event", Mock())
    monkeypatch.setattr(containers_api, "log_security_event", Mock())
    monkeypatch.setattr(lxc_machines, "usable", Mock())
    monkeypatch.setattr(elevation_auth, "check_person", Mock(return_value=None))
    monkeypatch.setattr(terminal.elevation_password, "has_code", lambda uid: True)
    monkeypatch.setattr(terminal_gate, "_permits", {})
    monkeypatch.setattr(lxc_desktop, "start_add", Mock(return_value="job-1"))
    monkeypatch.setattr(lxc_desktop, "start_remove", Mock(return_value="job-2"))
    row = {"name": "lab", "state": "running", "desktop": {"state": "on"}}
    monkeypatch.setattr(lxc_machines, "one", lambda name: row)
    return _person()


def _asks(reply) -> bool:
    return getattr(reply, "status_code", 0) == 409 and json.loads(reply.body)["error"] == "elevation_needs_password"


async def _permit(principal, purpose, name="lab", **kw):
    req = terminal.LightPermitRequest(purpose=purpose, **kw)
    return await terminal.post_light_permit(name, req, principal)


def _add(permit=""):
    return containers_api.LightDesktopIn(user="sam", password="s3cret-pass", permit=permit)


# --- 1. Add a desktop, Remove the desktop and Screen ask the terminal's password -----------------------------


async def test_add_and_remove_the_desktop_ask_the_password_on_the_server(env):
    refused = await containers_api.add_desktop("lab", _add(), env)
    assert _asks(refused) and "desktop requires your password" in json.loads(refused.body)["detail"]
    assert _asks(await containers_api.remove_desktop("lab", None, env))
    lxc_desktop.start_add.assert_not_called()
    lxc_desktop.start_remove.assert_not_called()

    # the permit route asks with words of its own, then gives a permit for this machine and purpose only
    asked = await _permit(env, "desktop")
    assert _asks(asked) and "desktop" in json.loads(asked.body)["detail"]
    terminal_permit = (await _permit(env, "terminal", current_password="pw")).permit
    other_machine = (await _permit(env, "desktop", name="other", current_password="pw")).permit
    sams = (await _permit(_principal("*", username="sam", created_at=1.0), "desktop", current_password="pw")).permit
    for wrong in (terminal_permit, other_machine, sams, "made-up"):
        assert _asks(await containers_api.add_desktop("lab", _add(wrong), env))
    lxc_desktop.start_add.assert_not_called()

    permit = (await _permit(env, "desktop", current_password="pw")).permit
    assert await containers_api.add_desktop("lab", _add(permit), env) == {"job_id": "job-1"}
    assert containers_api.log_security_event.call_args.args[0] == "lxc.desktop.add"
    assert _asks(await containers_api.add_desktop("lab", _add(permit), env))  # used up
    permit = (await _permit(env, "desktop", current_password="pw")).permit
    got = await containers_api.remove_desktop("lab", containers_api.LightPermitIn(permit=permit), env)
    assert got == {"job_id": "job-2"}
    assert containers_api.log_security_event.call_args.args[0] == "lxc.desktop.remove"


async def test_remembered_or_switched_off_it_goes_on_without_asking(env):
    reply = await _permit(env, "desktop", current_password="pw", remember_seconds=900)
    event = terminal.log_security_event.call_args
    assert event.args[0] == "terminal.light.remembered" and event.kwargs["details"]["for"] == "desktop"
    assert "pw" not in json.dumps(event.kwargs["details"])
    assert reply.remembered_until
    elevation_auth.check_person.reset_mock()
    # remembered in this browser session: the terminal, the desktop and Screen alike, no password
    assert await containers_api.add_desktop("lab", _add(), env) == {"job_id": "job-1"}
    assert await containers_api.remove_desktop("lab", None, env) == {"job_id": "job-2"}
    assert (await containers_api.screen_token("lab", None, env))["ticket"]
    assert not (await _permit(env, "terminal")).asked
    elevation_auth.check_person.assert_not_called()
    # another sign-in of the same person is asked
    assert _asks(await containers_api.add_desktop("lab", _add(), _person(created=2000.0)))

    light_pass.set_ask_password(False)  # the switch off: no administrator is asked
    sam = _principal("*", username="sam", created_at=5.0)
    assert await containers_api.add_desktop("lab", _add(), sam) == {"job_id": "job-1"}
    assert (await containers_api.screen_token("lab", None, sam))["ticket"]
    light_pass.set_ask_password(True)
    assert _asks(await containers_api.add_desktop("lab", _add(), sam))


async def test_screen_asks_the_password_and_its_permit_opens_one_screen(env, monkeypatch):
    asked = await containers_api.screen_token("lab", None, env)
    assert _asks(asked) and "screen requires your password" in json.loads(asked.body)["detail"]
    desktop = (await _permit(env, "desktop", current_password="pw")).permit
    assert _asks(await containers_api.screen_token("lab", containers_api.LightPermitIn(permit=desktop), env))
    permit = (await _permit(env, "screen", current_password="pw")).permit
    got = await containers_api.screen_token("lab", containers_api.LightPermitIn(permit=permit), env)
    assert got["ws_url"] == f"/api/containers/lab/screen/ws?screen={got['ticket']}"
    assert _asks(await containers_api.screen_token("lab", containers_api.LightPermitIn(permit=permit), env))
    # no desktop: said first, and the permit is not used up by it
    monkeypatch.setattr(lxc_machines, "one", lambda name: {"name": "lab", "desktop": {"state": "none"}})
    permit = (await _permit(env, "screen", current_password="pw")).permit
    with pytest.raises(containers_api.ApiError) as err:
        await containers_api.screen_token("lab", containers_api.LightPermitIn(permit=permit), env)
    assert err.value.status_code == 409
    assert terminal_gate.take(permit, env.user_id, "light/lab/screen")


def test_purposes_and_scopes():
    assert light_pass.scope("lab") == "light/lab"  # a terminal's permit as before
    assert light_pass.scope("lab", "screen") == "light/lab/screen"
    with pytest.raises(ValueError):
        light_pass.scope("lab", "host")
    with pytest.raises(ValidationError):
        terminal.LightPermitRequest(purpose="host")
    with pytest.raises(ValidationError):
        containers_api.LightPermitIn(permit="x", other=1)
    assert set(terminal.LIGHT_ASKS) == set(light_pass.PURPOSES)


# --- 2. a process limit for every light machine ----------------------------------------------------------------


def _spec(**kw):
    base = {
        "name": "web-1",
        "distro": "debian",
        "release": "trixie",
        "cpus": 2,
        "memory_mb": 1024,
        "network": "nat",
        "shares": [],
        "nesting": False,
        "autostart": False,
    }
    return {**base, **kw}


def _pids(spec):
    return [v for k, v in o.size_lines(lxc_rules.checked_spec(spec)) if k == "lxc.cgroup2.pids.max"]


def test_every_light_machine_has_a_process_limit_made_before_too():
    assert o.DEFAULTS["pids_max"] == 4096
    assert _pids(_spec()) == ["4096"]  # a record without the key: the limit from its next start
    assert _pids(_spec(pids_max=128)) == ["128"] and _pids(_spec(pids_max=65536)) == ["65536"]
    for bad in (127, 65537, 0, -1, "4096", 4096.0, True, None):
        with pytest.raises(Refused, match="process limit"):
            lxc_rules.checked_spec(_spec(pids_max=bad))
    assert "pids_max" in lxc_rules.CHANGEABLE
    assert lxc_rules.line("lxc.cgroup2.pids.max", "2048") == "lxc.cgroup2.pids.max = 2048"
    with pytest.raises(Refused):
        lxc_rules.line("lxc.cgroup2.pids.max", "max")  # one shape only: a whole number
    for bad in (127, 65537):
        with pytest.raises(ValidationError):
            containers_api.LightMachineChange(pids_max=bad)
    assert containers_api.LightMachineChange(pids_max=8192).pids_max == 8192


def test_size_changes_the_limit_for_the_next_start_without_a_restart(box):  # noqa: F811 (the fixture)
    _made(box)
    assert "lxc.cgroup2.pids.max = 4096" in (box["lxc"] / "web-1" / "config").read_text()
    box["run"].answer(["lxc-info"], out="RUNNING\n")
    got = lxc_host.configure_here("web-1", {"pids_max": 2048})
    assert got["pids_max"] == 2048
    assert "lxc.cgroup2.pids.max = 2048" in (box["lxc"] / "web-1" / "config").read_text()
    for program in ("lxc-stop", "lxc-start", "systemd-run"):
        assert not box["run"].named(program)  # nothing is restarted: it applies at its next start
    with pytest.raises(Refused, match="process limit"):
        lxc_host.configure_here("web-1", {"pids_max": 100})
