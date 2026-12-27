"""Kiboto OS: the first setup's name becomes the machine's address, once."""

import json

import pytest

from backend import runtime
from backend.services import host_basics, nas_name


@pytest.fixture
def managed(monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)


@pytest.fixture
def name_file(tmp_path, monkeypatch):
    state = tmp_path / "nas_name.json"
    monkeypatch.setattr(nas_name, "STATE_FILE", str(state))
    monkeypatch.setattr(nas_name, "ensure", lambda: {"address": f"{nas_name.config()['name']}.local"})
    monkeypatch.setattr("backend.settings.current", lambda key, *a: "")
    return state


def test_the_first_setup_names_a_new_machine_and_the_old_name_answers(managed, name_file):
    assert nas_name.never_named() is True
    assert nas_name.save(name="beach-house", first=True) == {"address": "beach-house.local"}
    assert json.loads(name_file.read_text())["previous"] == ["kiboto"]
    assert nas_name.never_named() is False


def test_the_first_setup_never_changes_a_chosen_name(managed, name_file):
    nas_name.save(name="attic")
    assert nas_name.save(name="beach-house", first=True) == {"address": "attic.local"}
    nas_name.save(name="kiboto")  # named back by hand: chosen, too
    assert nas_name.save(name="beach-house", first=True) == {"address": "kiboto.local"}
    assert nas_name.save(name="beach-house") == {"address": "beach-house.local"}  # About and name still can


def test_a_guest_is_never_named_by_setup(name_file):
    assert nas_name.never_named() is False
    assert nas_name.save(name="beach-house", first=True) == {"address": "kiboto.local"}


def test_setup_reads_the_address_with_the_machine(client, auth_headers, managed, name_file, monkeypatch):
    monkeypatch.setattr(host_basics, "status", lambda: {"managed": True, "host_name": "kiboto"})
    said = client.get("/api/system/machine", headers=auth_headers).json()
    assert said["network_name"] == {"address": "kiboto.local", "name": "kiboto", "free": True}
    monkeypatch.setattr(nas_name, "answers", lambda: {"answers": ["kiboto-2"], "taken": [], "asking": []})
    said = client.get("/api/system/machine", headers=auth_headers).json()
    assert said["network_name"]["address"] == "kiboto-2.local" and said["network_name"]["free"] is True
    r = client.put("/api/network/nas-name", headers=auth_headers, json={"name": "attic", "first": True})
    assert r.status_code == 200 and r.json()["address"] == "attic.local"


@pytest.fixture
def service(managed, name_file, monkeypatch):
    """The name service of a machine Kiboto runs; what it says of itself is `line`."""
    said = {"line": "", "looks": 0}

    def unit(*args):
        said["looks"] += "StatusText" in args
        return 0, said["line"] if "StatusText" in args else "active"

    monkeypatch.setattr(nas_name, "_unit", unit)
    monkeypatch.setattr(nas_name, "serves_windows", lambda: False)
    return said


def test_the_status_is_what_the_service_really_answers_to(service):
    nas_name.save(name="attic")
    st = nas_name.status()
    assert st["checked"] is False and st["address"] == "attic.local" and st["taken"] == []  # it is starting
    service["line"] = "answers=attic taken= asking=kiboto"
    assert nas_name.status()["checked"] is False and nas_name.status()["also_answers"] == []
    service["line"] = "answers=attic,kiboto taken= asking="
    st = nas_name.status()
    assert st["checked"] is True and st["also_answers"] == ["kiboto"] and st["taken"] == []
    service["line"] = "answers=attic-2 taken=kiboto asking="
    st = nas_name.status()
    assert st["address"] == "attic-2.local" and "attic-2.local" in st["url"] and st["name"] == "attic"
    assert st["also_answers"] == [] and st["taken"] == ["attic", "kiboto"]


def test_a_rename_waits_until_the_network_was_asked(service, monkeypatch):
    monkeypatch.setattr(nas_name, "SETTLE_SECS", 5)
    monkeypatch.setattr(nas_name, "ensure", lambda: nas_name.status(running=True))

    def sleep(secs):
        service["line"] = "answers=attic taken=kiboto asking="

    monkeypatch.setattr(nas_name.time, "sleep", sleep)
    st = nas_name.save(name="attic", first=True)
    assert st["checked"] is True and st["also_answers"] == [] and st["taken"] == ["kiboto"]


def test_the_address_it_was_opened_at_keeps_working_after_the_rename(service, name_file):
    service["line"] = "answers=kiboto-2 taken= asking="  # another device had kiboto.local
    nas_name.save(name="attic", first=True)
    assert json.loads(name_file.read_text())["previous"] == ["kiboto-2", "kiboto"]


def test_in_a_container_the_log_says_it(monkeypatch):
    from backend import docker_client

    log = b"\x01\x00[mdns] answers=attic taken= asking=kiboto\n[mdns] answers=attic taken=kiboto asking=\n"
    monkeypatch.setattr(docker_client, "raw_request", lambda method, path: (200, log))
    assert nas_name.answers() == {"answers": ["attic"], "taken": ["kiboto"], "asking": []}
    monkeypatch.setattr(docker_client, "raw_request", lambda method, path: (404, b"{}"))
    assert nas_name.answers() is None


def test_the_service_may_say_what_it_answers_to():
    # without it systemd gives the service no socket to say it on, and the page would wait for ever
    assert "NotifyAccess=main" in nas_name.SERVICE_LIMITS
