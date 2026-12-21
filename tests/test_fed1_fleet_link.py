"""Friends' Kiboto F1 (ADR 0028): boxes paired with a code (fleet, RES-9) move onto the sealed link
when both have the switch on, and behave exactly as before otherwise.

Two boxes live in one test: a call to the other box runs that box's route code on its own files,
over the token routes (fleet's opener) or the sealed one (peer_link._post)."""

import io
import json
import urllib.error

import pytest

from backend.services import fleet, fleet_buddy, peer_link

A = "https://attic.example-tailnet.ts.net"
B = "http://100.101.102.103:8082"


class Boxes:
    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path
        self.me = A
        self.calls: list[tuple[str, str]] = []
        self.events: list[tuple[str, str]] = []
        for name in ("SETTINGS_FILE", "IDENTITY_FILE", "LINKS_FILE", "PINS_FILE"):
            monkeypatch.setattr(peer_link, name, getattr(peer_link, name))
        monkeypatch.setattr(fleet, "STATE_FILE", fleet.STATE_FILE)
        monkeypatch.setattr(fleet, "my_address", lambda: self.me)
        monkeypatch.setattr(fleet, "my_name", lambda: "attic" if self.me == A else "cellar")
        monkeypatch.setattr(peer_link, "my_name", lambda: "attic" if self.me == A else "cellar")
        monkeypatch.setattr(fleet, "audit", lambda *a: None)
        monkeypatch.setattr(peer_link, "audit", lambda event, detail, actor: self.events.append((event, detail)))
        monkeypatch.setattr(fleet, "summary", lambda: {"name": fleet.my_name(), "storage": [1], "backups": [2]})
        monkeypatch.setattr(fleet, "_NO_REDIRECTS", type("O", (), {"open": staticmethod(self.token_route)})())
        monkeypatch.setattr(peer_link, "_post", self.sealed_route)
        monkeypatch.setattr(peer_link, "ID_SOURCE", [fleet.box_id])
        for kept in (fleet._cache, fleet._link_tried, peer_link._next, peer_link._reserved, peer_link._last):
            kept.clear()
        from backend import rate_limit

        rate_limit.reset()
        self.be(A)

    def be(self, who):
        self.me = who
        d = self.root / ("a" if who == A else "b")
        fleet.STATE_FILE = str(d / "fleet.json")
        peer_link.SETTINGS_FILE = str(d / "federation.json")
        peer_link.IDENTITY_FILE = str(d / "federation" / "identity.json")
        peer_link.LINKS_FILE = str(d / "federation" / "links.json")
        peer_link.PINS_FILE = str(d / "federation" / "pins.json")

    def switch(self, who, on):
        here = self.me
        self.be(who)
        peer_link.set_switch(on)
        self.be(here)

    def _as(self, target, work):
        caller = self.me
        self.be(target)
        try:
            return work()
        finally:
            self.be(caller)

    def token_route(self, req, timeout=10):
        url = req.full_url
        target = A if url.startswith(A) else B
        path = url[len(target) + len(fleet.PEER_PATH) :]
        body = json.loads(req.data) if req.data else {}
        auth = req.get_header("Authorization") or ""
        self.calls.append((target, path))

        def work():
            if path == "/pair":
                return fleet.accept_pairing(body["code"], body["box_id"], body["name"], body["address"], body["token"])
            box = fleet.peer_for_token(auth)
            if not box:
                raise _http(url, 401, {"detail": "Not a paired box."})
            if path == "/summary":
                return fleet.summary()
            if path == "/unpair":
                fleet.forget(box, tell=False)
                return {"ok": True}
            if path == "/buddy":
                return fleet_buddy.give_space(box)
            if path == "/link":
                try:
                    return fleet.accept_link(box, body)
                except peer_link.LinkError as e:
                    raise _http(
                        url, 409 if e.key == "off" else 403, {"detail": str(e), "error": f"fed_{e.key}"}
                    ) from None
            raise AssertionError(path)

        try:
            out = self._as(target, work)
        except fleet.FleetError as e:
            raise _http(url, 403, {"detail": str(e)}) from None

        class R(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return R(json.dumps(out).encode())

    def sealed_route(self, url, envelope):
        target = A if url.startswith(A) else B
        self.calls.append((target, url[len(target) :]))
        return self._as(target, lambda: peer_link.answer_call(envelope, "100.64.0.9"))


def _http(url, code, body):
    return urllib.error.HTTPError(url, code, "no", {}, io.BytesIO(json.dumps(body).encode()))


@pytest.fixture
def boxes(tmp_path, monkeypatch):
    return Boxes(tmp_path, monkeypatch)


def _pair(boxes):
    boxes.be(A)
    code = fleet.new_code()["code"]
    boxes.be(B)
    fleet.pair_with(A, code)
    boxes.be(A)
    return fleet.status()["peers"][0]["id"]


def _b_id(boxes):
    return boxes._as(B, fleet.box_id)


def test_with_the_switch_off_a_pair_works_exactly_as_before(boxes):
    b = _pair(boxes)
    assert fleet.peer_summary(b) == {"name": "cellar", "storage": [1], "backups": [2]}
    assert [p for _t, p in boxes.calls] == ["/pair", "/summary"]
    assert fleet.status()["peers"][0]["sealed"] is False
    assert not (boxes.root / "a" / "federation").exists() and not (boxes.root / "b" / "federation").exists()


def test_with_the_switch_on_one_side_only_the_pair_stays_on_its_tokens(boxes):
    b = _pair(boxes)
    boxes.switch(A, True)
    assert fleet.peer_summary(b)["name"] == "cellar"
    assert [p for _t, p in boxes.calls][1:] == ["/link", "/summary"]  # offered, refused (off there), tokens
    fleet._cache.clear()
    fleet.peer_summary(b)
    assert [p for _t, p in boxes.calls][3:] == ["/summary"]  # not offered again within the hour
    assert not peer_link.linked(b) and not boxes._as(B, lambda: peer_link.linked(fleet.box_id()))


def test_with_the_switch_on_both_sides_the_pair_moves_onto_the_sealed_link(boxes):
    b = _pair(boxes)
    boxes.switch(A, True)
    boxes.switch(B, True)
    a = fleet.box_id()
    got = fleet.peer_summary(b)
    assert got == {"name": "cellar", "storage": [1], "backups": [2]}  # the full summary, as before
    assert [p for _t, p in boxes.calls][1:] == ["/link", "/api/fleet/peer/call"]
    mine = peer_link.link(b)
    assert mine["origin"] == "fleet" and mine["grants"] == ["household"] and mine["url"] == B
    theirs = boxes._as(B, lambda: peer_link.link(a))
    assert theirs["url"] == A and theirs["box_pub"] == boxes._as(A, peer_link.box_public)
    assert fleet.status()["peers"][0]["sealed"] is True
    # the other way too, without a new offer
    boxes.be(B)
    fleet._cache.clear()
    assert fleet.peer_summary(a)["name"] == "attic"
    assert boxes.calls[-1] == (A, "/api/fleet/peer/call")
    assert sum(1 for _t, p in boxes.calls if p == "/link") == 1


def test_backup_space_and_unpairing_travel_sealed_with_the_same_answers(boxes):
    b = _pair(boxes)
    boxes.switch(A, True)
    boxes.switch(B, True)
    with pytest.raises(fleet.FleetError, match="hasn't allowed backups"):
        fleet.call_peer(b, "buddy", "POST", {})
    assert boxes.calls[-1][1] == "/api/fleet/peer/call"
    a = fleet.box_id()
    fleet.forget(b)
    assert boxes.calls[-1][1] == "/api/fleet/peer/call"
    assert fleet.status()["peers"] == [] and not peer_link.linked(b) and b not in peer_link._pins()
    boxes.be(B)
    assert fleet.status()["peers"] == [] and not peer_link.linked(a)


def test_a_box_that_lost_its_side_of_the_link_falls_back_and_links_again(boxes):
    b = _pair(boxes)
    boxes.switch(A, True)
    boxes.switch(B, True)
    fleet.peer_summary(b)
    boxes._as(B, lambda: (boxes.root / "b" / "federation" / "links.json").unlink())  # B restored
    boxes._as(B, lambda: (boxes.root / "b" / "federation" / "identity.json").unlink())  # a new box key too
    boxes._as(B, lambda: peer_link.set_switch(True))
    fleet._cache.clear()
    assert fleet.peer_summary(b)["name"] == "cellar"  # over the tokens this time
    assert [p for _t, p in boxes.calls][-2:] == ["/api/fleet/peer/call", "/summary"]
    assert not peer_link.linked(b)  # A dropped its side, to offer a link again later
    fleet._link_tried.clear()  # an hour later
    fleet._cache.clear()
    fleet.peer_summary(b)
    assert [p for _t, p in boxes.calls][-2:] == ["/link", "/api/fleet/peer/call"]
    assert any(event == "federation.key_changed" for event, _ in boxes.events)


def test_turning_the_switch_off_on_either_side_goes_back_to_the_tokens(boxes):
    b = _pair(boxes)
    boxes.switch(A, True)
    boxes.switch(B, True)
    fleet.peer_summary(b)
    boxes.switch(B, False)
    fleet._cache.clear()
    assert fleet.peer_summary(b)["name"] == "cellar"
    assert [p for _t, p in boxes.calls][-2:] == ["/api/fleet/peer/call", "/summary"]
    assert peer_link.linked(b)  # kept for when it is on again
    boxes.switch(A, False)
    fleet._cache.clear()
    fleet.peer_summary(b)
    assert [p for _t, p in boxes.calls][-1:] == ["/summary"]


def test_a_linked_box_that_is_not_the_households_sees_the_reduced_summary(boxes):
    b = _pair(boxes)
    boxes.switch(A, True)
    boxes.switch(B, True)
    fleet.peer_summary(b)
    a = fleet.box_id()

    def friend_only(data):
        data[a]["grants"] = []

    boxes._as(B, lambda: peer_link._change(friend_only))  # B gives A only "Known"
    said = peer_link.call(b, "fleet.summary")
    assert set(said) == {"name", "version", "at"} and said["name"] == "cellar"
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.call(b, "fleet.buddy")
    assert e.value.key == "refused"


def test_the_token_routes_still_answer_after_the_move(boxes):
    """For one release a box that is older, or switched off, still reaches a moved pair by token."""
    b = _pair(boxes)
    boxes.switch(A, True)
    boxes.switch(B, True)
    fleet.peer_summary(b)
    p = fleet.peer(b)
    out = fleet._call(f"{B}{fleet.PEER_PATH}/summary", token=fleet.secret_box.unseal(p["send"]))
    assert out["name"] == "cellar"


def test_a_link_offer_is_bound_to_the_pairing(boxes):
    b = _pair(boxes)
    boxes.switch(A, True)
    boxes.switch(B, True)
    a = fleet.box_id()

    def other_pairing(data):
        data["peers"][b]["accept"] = "0" * 64  # A remembers another token for B than B sends

    with fleet._lock:
        data = fleet._state()
        other_pairing(data)
        fleet._save(data)
    assert fleet.link_up(b) is False and not peer_link.linked(b)
    assert boxes._as(B, lambda: peer_link.linked(a))  # B answered; A refused B's proof, so it never talks sealed
