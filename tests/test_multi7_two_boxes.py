"""Several Kiboto boxes from one place (ADR 0030), batch M7: two real boxes, end to end.

Two Kiboto processes (tests/two_boxes_server.py), each with its own data folder and port, talk to each
other over HTTP on this machine, as two boxes of one household on the home network: nothing between them
is stood in for. Den (the console) and Loft (the managed box) are paired with the invite and the check
numbers; Loft's SuperAdmin gives Den watch, then manage, with their own password and a confirmation; Den
sees Loft in the Boxes window, its person links their account on Loft and runs one action there; both
boxes keep a record of it; Loft pauses managing and then unpairs Den, which ends Den's access at once.
Then the same two boxes pair and unpair as friends' boxes (Friends' Kiboto), which never makes a friend's
box one of the household's."""

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASSWORD = "admin"  # tests/conftest.py's administrator, on both boxes
START_SECS = 90  # a busy shared runner can take long to import the app
# the starting test's own pytest run is not the boxes': its workers, coverage and options stay out
DROPPED = ("PYTEST_", "COV_CORE_", "COVERAGE_", "KIBOTO_", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Refused(Exception):
    def __init__(self, status: int, said: dict):
        super().__init__(f"{status} {said}")
        self.status, self.said = status, said


class Box:
    """One Kiboto process, signed in as its administrator the way its own page is."""

    def __init__(self, name: str, friend: int, peer_friend: int):
        self.name = name
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(DROPPED)}
        env["KIBOTO_TWO_BOXES_SERVE"] = json.dumps({"name": name, "friend": friend, "peer_friend": peer_friend})
        args = ["-m", "pytest", "-p", "no:cacheprovider", "-p", "no:cov", "-p", "no:randomly", "-o", "addopts="]
        self.proc = subprocess.Popen(
            [sys.executable, *args, "-q", "-s", "tests/two_boxes_server.py"],
            cwd=ROOT,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.lines: list[str] = []
        self.port = 0
        self._ready = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()
        self.token = self.page = ""

    def _read(self) -> None:
        for line in self.proc.stdout or ():
            self.lines.append(line.rstrip())
            found = re.match(r"^KB-BOX-PORT (\d+)$", line.strip())
            if found:
                self.port = int(found.group(1))
                self._ready.set()
        self._ready.set()

    def wait(self) -> None:
        self._ready.wait(START_SECS)
        assert self.port, f"{self.name} did not start:\n" + "\n".join(self.lines[-40:])
        said = self.call("POST", "/api/auth/login", {"username": "admin", "password": PASSWORD})
        self.token, self.page = said["token"], said["page_key"]

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def call(self, method: str, path: str, body: dict | None = None, confirm: str = "") -> dict:
        headers = {"Content-Type": "application/json", "Origin": self.base}
        if self.token:
            headers.update({"Authorization": f"Bearer {self.token}", "X-Kiboto-Page": self.page})
        if confirm:
            headers["X-Confirm-Token"] = confirm
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 (this test's own box)
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise Refused(e.code, json.loads(e.read() or b"{}")) from None

    def refused(self, method: str, path: str, body: dict | None = None) -> tuple[int, str]:
        with pytest.raises(Refused) as e:
            self.call(method, path, body)
        return e.value.status, str(e.value.said.get("error") or "")

    def confirmed(self, method: str, path: str, body: dict) -> dict:
        """A change that asks a confirmation (428): the page asks the person, gets a token and sends again."""
        with pytest.raises(Refused) as e:
            self.call(method, path, body)
        asked = e.value.said
        assert e.value.status == 428 and asked["error"] == "confirmation_required", asked
        token = self.call("POST", "/api/confirmations", {"action": asked["action"], "target": asked["target"]})
        return self.call(method, path, body, confirm=token["token"])

    def audit(self) -> list[dict]:
        return self.call("GET", "/api/auth/audit?limit=200")["audit_logs"]

    def events(self) -> list[str]:
        return [str(row["event_type"]) for row in self.audit()]

    def stop(self) -> None:
        if self.proc.poll() is None:
            try:
                self.proc.communicate(timeout=15)  # closes its input: it stops serving
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.communicate()


@pytest.fixture
def den_and_loft():
    ports = (_free_port(), _free_port())
    den, loft = Box("den", ports[0], ports[1]), Box("loft", ports[1], ports[0])
    try:
        den.wait()
        loft.wait()
        yield den, loft
    finally:
        den.stop()
        loft.stop()


def _job_done(den: Box, loft_id: str, job: str) -> dict:
    end = time.monotonic() + 20
    while True:
        said = den.call("GET", f"/api/boxes/{loft_id}/jobs/{job}")
        if said["state"] != "running" or time.monotonic() > end:
            return said
        time.sleep(0.2)


def _pair_household(den: Box, loft: Box) -> tuple[str, str, str]:
    for box in (den, loft):
        status, error = box.refused("POST", "/api/boxes/switch", {"enabled": True})
        assert (status, error) == (409, "admin_password_needed")  # the main administrator's password
        assert box.call("POST", "/api/boxes/switch", {"enabled": True, "current_password": PASSWORD})["enabled"]
    invite = den.call("POST", "/api/boxes/pairing/invites", {"where": "home", "current_password": PASSWORD})
    assert invite["where"] == "home"
    shown = loft.call("POST", "/api/boxes/pairing/join", {"invite": invite["invite"], "current_password": PASSWORD})
    den_id = shown["id"]
    assert shown["name"] == "den" and shown["role"] == "guest"
    waiting = {w["id"]: w for w in den.call("GET", "/api/boxes/pairing")["waiting"]}
    (loft_id,) = waiting
    assert waiting[loft_id]["numbers"] == shown["numbers"]  # the same check numbers on both screens
    assert waiting[loft_id]["name"] == "loft"
    assert den.call("POST", f"/api/boxes/pairing/waiting/{loft_id}", {"match": True}) == {"paired": True, "both": False}
    assert loft.call("POST", f"/api/boxes/pairing/waiting/{den_id}", {"match": True}) == {"paired": True, "both": True}
    # paired, and nothing given by pairing: Den may neither watch nor manage Loft yet
    (row,) = loft.call("GET", "/api/boxes/managers")["boxes"]
    assert row["id"] == den_id and not row.get("watch") and not row.get("manage")
    return den_id, loft_id, invite["invite"]


def test_two_boxes_pair_manage_pause_and_unpair(den_and_loft):
    den, loft = den_and_loft
    den_id, loft_id, household_invite = _pair_household(den, loft)

    # Loft's SuperAdmin gives Den watch, then manage: their own password, then a confirmation
    give = f"/api/boxes/managers/{den_id}"
    assert loft.refused("POST", give, {"watch": True, "manage": False}) == (409, "admin_password_needed")
    loft.confirmed("POST", give, {"watch": True, "manage": False, "current_password": PASSWORD})
    card = den.call("GET", f"/api/boxes/{loft_id}")
    assert card["state"] == "ok" and card["name"] == "loft"
    assert isinstance(card["overview"], dict)
    loft.confirmed("POST", give, {"watch": True, "manage": True, "current_password": PASSWORD})
    # the Boxes window on Den: its own card and Loft's, as last seen
    listing = den.call("GET", "/api/boxes")
    assert listing["enabled"] and [b["id"] for b in listing["boxes"]] == [loft_id]
    assert listing["boxes"][0]["state"] == "ok"

    # Den's person links their account on Loft: Loft's own page, signed in there, Loft's password
    url = den.call("POST", f"/api/boxes/{loft_id}/link")["url"]
    assert url.startswith(loft.base + "/#/boxes/link.")
    request = url.split("#/boxes/link.", 1)[1]
    info = loft.call("POST", "/api/boxes/link-info", {"request": request})
    assert info["as"] == "admin"
    assert loft.refused("POST", "/api/boxes/link-accept", {"request": request}) == (409, "admin_password_needed")
    loft.call("POST", "/api/boxes/link-accept", {"request": request, "current_password": PASSWORD})
    assert den.call("GET", f"/api/boxes/{loft_id}")["me"]["linked_as"]

    # one action on Loft from Den: look for app updates there (Loft has no Docker here: a job that ends)
    started = den.call("POST", f"/api/boxes/{loft_id}/actions", {"op": "manage.apps.check"})
    assert started["state"] == "running" and started["job"]
    ended = _job_done(den, loft_id, started["job"])
    assert ended["state"] in ("done", "failed")
    # recorded on both boxes, each naming the other by its fingerprint: Den's security log, Loft's own log
    # (as the account Den's person is linked to there) and its Away from home row
    den_fp, loft_fp = (box.call("GET", "/api/boxes/managers")["fingerprint"] for box in (den, loft))
    (asked,) = [r["details"] for r in den.audit() if r["event_type"] == "boxes.action"]
    assert asked["box"] == "loft" and asked["fingerprint"] == loft_fp and asked["op"] == "manage.apps.check"
    (done,) = [r for r in loft.audit() if r["event_type"] == "boxes.remote_action"]
    assert done["actor_username"] == "admin" and done["details"]["result"] == ended["state"]
    assert done["details"]["from_box"] == "den" and done["details"]["from_fingerprint"] == den_fp
    (row,) = loft.call("GET", "/api/boxes/managers")["boxes"]
    assert [(d["op"], d["from_box"], d["as"]) for d in row["done"]] == [("manage.apps.check", "den", "admin")]

    # Pause on Loft: at once, no password; Den still sees Loft but can do nothing there
    loft.call("POST", give, {"watch": True, "manage": True, "paused": True})
    paused = den.refused("POST", f"/api/boxes/{loft_id}/actions", {"op": "manage.apps.check"})
    assert paused == (403, "boxes_not_allowed")
    assert den.call("GET", f"/api/boxes/{loft_id}")["state"] == "ok"

    # Loft unpairs Den: Den is told, and nothing reaches Loft from Den any more
    assert loft.call("DELETE", f"/api/boxes/pairing/boxes/{den_id}") == {"told": True}
    assert loft.call("GET", "/api/boxes/managers")["boxes"] == []
    assert den.refused("GET", f"/api/boxes/{loft_id}") == (404, "boxes_not_linked")
    assert den.refused("POST", f"/api/boxes/{loft_id}/actions", {"op": "manage.apps.check"})[0] == 404
    assert den.call("GET", "/api/boxes")["boxes"] == []
    assert "boxes.unpaired" in den.events() and "boxes.unpaired" in loft.events()
    assert "boxes.manage_given" in loft.events() and "boxes.paused" in loft.events()
    for secret in (household_invite, request):  # neither the invite nor the link request is ever written down
        for box in (den, loft):
            assert secret not in json.dumps(box.audit()) and secret not in "\n".join(box.lines)

    # the same two as friends' boxes (Friends' Kiboto): pair, then unpair; never a household box
    for box in (den, loft):
        assert box.call("PUT", "/api/federation", {"enabled": True})["enabled"]
    invite = den.call("POST", "/api/federation/invites", {"how": "tailnet", "current_password": PASSWORD})
    shown = loft.call("POST", "/api/federation/join", {"invite": invite["invite"]})
    assert shown["id"] == den_id and shown["name"] == "den"
    waiting = {w["id"]: w for w in den.call("GET", "/api/federation")["waiting"]}
    assert waiting[loft_id]["numbers"] == shown["numbers"]
    assert den.call("POST", f"/api/federation/waiting/{loft_id}", {"match": True})["paired"]
    assert loft.call("POST", f"/api/federation/waiting/{den_id}", {"match": True}) == {"paired": True, "both": True}
    for box, other in ((den, loft_id), (loft, den_id)):
        links = {link["id"]: link for link in box.call("GET", "/api/federation")["links"]}
        assert links[other]["origin"] == "friend"
    assert den.call("GET", "/api/boxes")["boxes"] == [] and loft.call("GET", "/api/boxes/managers")["boxes"] == []
    assert den.refused("POST", f"/api/boxes/managers/{loft_id}", {"watch": True, "manage": False}) == (
        403,
        "boxes_not_household",
    )
    assert loft.call("DELETE", f"/api/federation/friends/{den_id}") == {"told": True}
    for box in (den, loft):
        assert box.call("GET", "/api/federation")["links"] == []
        box.call("PUT", "/api/federation", {"enabled": False})
