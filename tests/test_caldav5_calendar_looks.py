"""A phone recolours and reorders calendars (ADR 0026, PROPPATCH): scripted exchanges shaped as an
iPhone's Calendar (dataaccessd) and DAVx5 (dav4jvm) send them. The colour and order are the person's
own, never the shared calendar's; a kid on Family or a shared calendar, and anyone on Invitations,
is refused inside the multistatus (403 need-privileges); a PROPPATCH is kept whole or not at all;
Kiboto's Calendar window follows a phone's colour of the person's own calendar."""

import pytest

from backend import rate_limit
from backend.services import calendar_looks, firewall, ssrf_guard, user_data
from backend.services import calendar_store as cs
from backend.services.calendar_store import Who
from tests.test_caldav1_server import (
    DAV,
    _basic,
    _dav,
    _discover,
    _hrefs,
    _password,
    _person,
    _phone_client,
    _phones_on,
    _xml,
)
from tests.test_caldav1_server import _prop as _prop1

NS = {**DAV, "ic": "http://apple.com/ns/ical/"}
IOS = {"User-Agent": "iOS/18.1 (22B83) dataaccessd/1.0", "Content-Type": "text/xml"}
DAVX5 = {"User-Agent": "DAVx5/4.4.3-ose (dav4jvm; okhttp/4.12.0) Android/14", "Content-Type": "application/xml"}
LOOK = """<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:ic="http://apple.com/ns/ical/"><d:prop>
 <d:displayname/><ic:calendar-color/><ic:calendar-order/></d:prop></d:propfind>"""


@pytest.fixture(autouse=True)
def _home(monkeypatch):
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [])
    from backend.services import web_push

    monkeypatch.setattr(web_push, "notify", lambda *a, **k: {})
    rate_limit.reset()
    yield
    rate_limit.reset()


def _prop(tree, href, name):
    for resp in tree.findall("d:response", NS):
        if resp.find("d:href", NS).text == href:
            for stat in resp.findall("d:propstat", NS):
                if "200" in stat.find("d:status", NS).text:
                    found = stat.find(f"d:prop/{name}", NS)
                    if found is not None:
                        return found
    return None


def ios_colour(colour, symbolic="custom"):
    """What an iPhone sends when a calendar's colour is changed in Calendar › Calendars › (i)."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<A:propertyupdate xmlns:A="DAV:"><A:set><A:prop>'
        f'<B:calendar-color xmlns:B="http://apple.com/ns/ical/" symbolic-color="{symbolic}">{colour}</B:calendar-color>'
        "</A:prop></A:set></A:propertyupdate>"
    )


def ios_order(n):
    """What Apple's Calendar sends for each calendar moved in its list."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<A:propertyupdate xmlns:A="DAV:"><A:set><A:prop>'
        f'<B:calendar-order xmlns:B="http://apple.com/ns/ical/">{n}</B:calendar-order>'
        "</A:prop></A:set></A:propertyupdate>"
    )


def davx5(colour):
    """dav4jvm's PropPatch: default namespaces on each element."""
    return (
        "<?xml version='1.0' encoding='UTF-8' ?><propertyupdate xmlns=\"DAV:\"><set><prop>"
        f'<calendar-color xmlns="http://apple.com/ns/ical/">{colour}</calendar-color>'
        "</prop></set></propertyupdate>"
    )


def _statuses(r):
    """{property tag: (status code, precondition or None)} of a PROPPATCH's answer."""
    tree = _xml(r)
    out = {}
    for stat in tree.findall("d:response/d:propstat", NS):
        code = int(stat.find("d:status", NS).text.split()[1])
        err = stat.find("d:error", NS)
        broke = err[0].tag if err is not None and len(err) else None
        for p in stat.find("d:prop", NS):
            out[p.tag] = (code, broke)
    return out


COLOR = "{http://apple.com/ns/ical/}calendar-color"
ORDER = "{http://apple.com/ns/ical/}calendar-order"
REFUSED = (403, "{DAV:}need-privileges")


def _window(client, h):
    """The calendars as Kiboto's Calendar window lists them."""
    return client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=h).json()["calendars"]


def _calendars(phone, auth):
    _p, home, tree = _discover(phone, auth)
    by_name = {_prop1(tree, h, "d:displayname").text: h for h in _hrefs(tree) if h != home}
    return home, by_name


def _looks(phone, auth, home):
    tree = _xml(_dav(phone, "PROPFIND", home, auth, LOOK, depth="1"))
    return {
        _prop(tree, h, "d:displayname").text: (
            _prop(tree, h, "ic:calendar-color").text,
            _prop(tree, h, "ic:calendar-order").text,
        )
        for h in _hrefs(tree)
        if h != home
    }


def test_an_iphone_recolours_its_own_calendar_and_the_window_follows(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    home, cals = _calendars(phone, auth)
    mine = cals["My calendar"]
    assert "PROPPATCH" in phone.options("/dav/").headers["allow"]
    assert _looks(phone, auth, home) == {"My calendar": ("#33CDB8FF", "0"), "Family": ("#F2A76BFF", "1")}

    r = _dav(phone, "PROPPATCH", mine, auth, ios_colour("#FF2968FF"), **IOS)
    assert r.status_code == 207 and _statuses(r) == {COLOR: (200, None)}
    assert _hrefs(_xml(r)) == [mine]
    assert _looks(phone, auth, home)["My calendar"] == ("#FF2968FF", "0")
    # Kiboto's window has its seven colours: the nearest to the phone's red
    own = next(c for c in _window(client, sam_h) if c.get("main"))
    assert own["colour"] == "coral"
    # renamed in the window, the phone's own colour stays; recoloured there, the phone follows the window
    cal_id = mine.split("/")[-2]
    assert client.patch(f"/api/calendar/calendars/{cal_id}", json={"colour": "coral"}, headers=sam_h).status_code == 200
    assert _looks(phone, auth, home)["My calendar"][0] == "#FF2968FF"
    assert client.patch(f"/api/calendar/calendars/{cal_id}", json={"colour": "blue"}, headers=sam_h).status_code == 200
    assert _looks(phone, auth, home)["My calendar"][0] == "#5B9CF0FF"
    assert calendar_looks.look(cs.load(), sam["id"], cal_id) == {}


def test_colour_and_order_on_family_are_each_persons_own(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    alex, alex_h = _person(client)
    sam_auth = _basic(sam["username"], _password(client, sam_h))
    alex_auth = _basic(alex["username"], _password(client, alex_h))
    phone = _phone_client()
    home, cals = _calendars(phone, sam_auth)
    family = cals["Family"]
    before = cs.calendar(cs.load(), family.split("/")[-2])

    for body in (ios_colour("#1BADF8FF", "blue"), ios_order(0)):
        r = _dav(phone, "PROPPATCH", family, sam_auth, body, **IOS)
        assert set(_statuses(r).values()) == {(200, None)}
    r = _dav(phone, "PROPPATCH", cals["My calendar"], sam_auth, ios_order(1), **IOS)
    assert _statuses(r) == {ORDER: (200, None)}
    assert _looks(phone, sam_auth, home) == {"Family": ("#1BADF8FF", "0"), "My calendar": ("#33CDB8FF", "1")}

    # Alex's phone, the Calendar window and the calendar itself are as they were
    alex_home, _c = _calendars(phone, alex_auth)
    assert _looks(phone, alex_auth, alex_home)["Family"] == ("#F2A76BFF", "1")
    assert cs.calendar(cs.load(), family.split("/")[-2]) == before
    window = _window(client, sam_h)
    assert next(c for c in window if c.get("family"))["colour"] == "amber"
    # the person's data export holds their own look
    looks = user_data._calendar(sam)["phone_looks"]
    assert looks[family.split("/")[-2]] == {"colour": "#1BADF8FF", "order": 0}

    # taken away again: back to Kiboto's
    remove = (
        '<A:propertyupdate xmlns:A="DAV:"><A:remove><A:prop><B:calendar-color xmlns:B="http://apple.com/ns/ical/"/>'
        '<B:calendar-order xmlns:B="http://apple.com/ns/ical/"/></A:prop></A:remove></A:propertyupdate>'
    )
    r = _dav(phone, "PROPPATCH", family, sam_auth, remove, **IOS)
    assert _statuses(r) == {COLOR: (200, None), ORDER: (200, None)}
    assert _looks(phone, sam_auth, home)["Family"] == ("#F2A76BFF", "1")
    assert family.split("/")[-2] not in calendar_looks._mine(cs.load(), sam["id"])


def test_davx5_recolours_a_shared_calendar_it_may_change(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    shared = client.post(
        "/api/calendar/shared", json={"name": "Football", "members": [sam["id"]]}, headers=auth_headers
    )
    assert shared.status_code == 200, shared.text
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    home, cals = _calendars(phone, auth)
    r = _dav(phone, "PROPPATCH", cals["Football"], auth, davx5("#3f51b5"), **DAVX5)
    assert _statuses(r) == {COLOR: (200, None)}
    assert _looks(phone, auth, home)["Football"] == ("#3F51B5FF", "2")
    club = cs.calendar(cs.load(), cals["Football"].split("/")[-2])
    assert club["colour"] == "violet"  # the administrator's colour stays the household's


def test_a_kid_recolours_their_own_but_only_looks_at_family_and_shared(client, auth_headers):
    _phones_on(client, auth_headers)
    kid, kid_h = _person(client, "kid")
    shared = client.post(
        "/api/calendar/shared", json={"name": "Football", "members": [kid["id"]]}, headers=auth_headers
    )
    assert shared.status_code == 200, shared.text
    auth = _basic(kid["username"], _password(client, kid_h))
    phone = _phone_client()
    home, cals = _calendars(phone, auth)
    for name in ("Family", "Football"):
        for body, headers in ((ios_colour("#FF2968FF"), IOS), (ios_order(5), IOS), (davx5("#FF0000"), DAVX5)):
            r = _dav(phone, "PROPPATCH", cals[name], auth, body, **headers)
            assert r.status_code == 207 and set(_statuses(r).values()) == {REFUSED}, name
    # Invitations is everyone's to answer in, not to recolour
    r = _dav(phone, "PROPPATCH", f"{home}invited/", auth, ios_colour("#FF2968FF"), **IOS)
    assert _statuses(r) == {COLOR: REFUSED}
    assert calendar_looks._mine(cs.load(), kid["id"]) == {}
    r = _dav(phone, "PROPPATCH", cals["My calendar"], auth, ios_colour("#FF2968FF"), **IOS)
    assert _statuses(r) == {COLOR: (200, None)}
    assert _looks(phone, auth, home)["My calendar"][0] == "#FF2968FF"


def test_a_proppatch_is_kept_whole_or_not_at_all(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    home, cals = _calendars(phone, auth)
    mine = cals["My calendar"]

    def both(colour, other):
        return (
            '<A:propertyupdate xmlns:A="DAV:" xmlns:B="http://apple.com/ns/ical/" '
            'xmlns:C="urn:ietf:params:xml:ns:caldav"><A:set><A:prop>'
            f"<B:calendar-color>{colour}</B:calendar-color>{other}</A:prop></A:set></A:propertyupdate>"
        )

    # a property Kiboto does not keep: it is refused, the colour fails with it
    r = _dav(phone, "PROPPATCH", mine, auth, both("#FF2968FF", "<C:calendar-description>Mine</C:calendar-description>"))
    desc = "{urn:ietf:params:xml:ns:caldav}calendar-description"
    assert _statuses(r) == {COLOR: (424, None), desc: (403, "{DAV:}cannot-modify-protected-property")}
    # a colour or order that is not one
    r = _dav(phone, "PROPPATCH", mine, auth, both("red", "<B:calendar-order>2</B:calendar-order>"))
    assert _statuses(r) == {COLOR: (409, None), ORDER: (424, None)}
    r = _dav(phone, "PROPPATCH", mine, auth, both("#FF2968FF", "<B:calendar-order>first</B:calendar-order>"))
    assert _statuses(r) == {COLOR: (424, None), ORDER: (409, None)}
    # a new name is refused; the name sent back as it is passes
    r = _dav(phone, "PROPPATCH", mine, auth, both("#FF2968FF", "<A:displayname>Work</A:displayname>"))
    assert _statuses(r)["{DAV:}displayname"] == (403, "{DAV:}cannot-modify-protected-property")
    assert _looks(phone, auth, home)["My calendar"] == ("#33CDB8FF", "0")  # nothing was kept
    r = _dav(phone, "PROPPATCH", mine, auth, both("#FF2968FF", "<A:displayname>My calendar</A:displayname>"))
    assert set(_statuses(r).values()) == {(200, None)}
    assert _looks(phone, auth, home)["My calendar"] == ("#FF2968FF", "0")


def test_proppatch_elsewhere_is_refused(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    alex, _alex_h = _person(client)
    ev = client.post(
        "/api/calendar/events", json={"title": "Swim", "date": "2026-12-07", "time": "18:00"}, headers=sam_h
    ).json()["event"]
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    home, cals = _calendars(phone, auth)
    mine = cals["My calendar"]
    for path in (f"{mine}{ev['id']}.ics", home, "/dav/", f"/dav/principals/{sam['id']}/", f"{home}inbox/"):
        r = _dav(phone, "PROPPATCH", path, auth, ios_colour("#FF2968FF"), **IOS)
        assert r.status_code == 403 and b"need-privileges" in r.content, path
    alexs = cs.personal_of(cs.load(), alex["id"])["id"]
    assert _dav(phone, "PROPPATCH", f"{home}{alexs}/", auth, ios_colour("#FF2968FF"), **IOS).status_code == 404
    assert (
        _dav(phone, "PROPPATCH", f"/dav/calendars/{alex['id']}/{alexs}/", auth, ios_colour("#FF2968FF")).status_code
        == 404
    )
    for body in ("", "<not xml", '<d:propfind xmlns:d="DAV:"/>', '<d:propertyupdate xmlns:d="DAV:"/>'):
        assert _dav(phone, "PROPPATCH", mine, auth, body).status_code == 400, body
    bad = '<d:propertyupdate xmlns:d="DAV:"><d:set><d:other/></d:set></d:propertyupdate>'
    assert _dav(phone, "PROPPATCH", mine, auth, bad).status_code == 400


# --- the parts on their own ------------------------------------------------------------------------


def test_values_as_kept():
    assert calendar_looks.checked_colour(" #ff2968 ") == "#FF2968FF"
    assert calendar_looks.checked_colour("#FF296880") == "#FF296880"
    for bad in ("", "red", "#FF29", "#FF2968FF00", "FF2968"):
        assert calendar_looks.checked_colour(bad) is None, bad
    assert calendar_looks.checked_order(" 3 ") == 3
    assert calendar_looks.checked_order("-2") == -2
    for bad in ("", "1.5", "one", "1" * 10):
        assert calendar_looks.checked_order(bad) is None, bad
    assert calendar_looks.nearest("#33CDB8FF") == "teal"
    assert calendar_looks.nearest("#000080") == "slate"
    assert calendar_looks.nearest("#FF2968FF") == "coral"


def test_keep_checks_rights_again_and_drops_deleted_calendars():
    sam, kid = Who("u-sam"), Who("u-kid", "kid")
    store = cs.empty()
    own, family = cs.personal_of(store, sam.uid), cs.family_of(store)
    store["looks"] = {sam.uid: {"gone": {"colour": "#000000FF"}}}
    assert calendar_looks.keep(store, sam, family["id"], [("order", 4)]) is True
    assert calendar_looks._mine(store, sam.uid) == {family["id"]: {"order": 4}}
    assert calendar_looks.keep(store, kid, family["id"], [("colour", "#FF2968FF")]) is False
    assert calendar_looks.keep(store, sam, "nothing", [("order", 1)]) is False
    assert calendar_looks.keep(store, kid, cs.personal_of(store, kid.uid)["id"], [("order", 1)]) is True
    assert calendar_looks.keep(store, sam, own["id"], [("colour", "#5B9CF0FF")]) is True
    assert own["colour"] == "blue" and family["colour"] == "amber"
    assert calendar_looks.order(store, sam.uid, family["id"], 9) == 4
    assert calendar_looks.order(store, sam.uid, own["id"], 9) == 9
    assert calendar_looks.colour(store, sam.uid, own) == "#5B9CF0FF"
    assert calendar_looks.colour(store, sam.uid, family) == "#F2A76BFF"
    calendar_looks.forget_colour(store, sam.uid, own["id"])
    calendar_looks.forget_colour(store, sam.uid, family["id"])  # no colour of theirs: nothing happens
    assert calendar_looks._mine(store, sam.uid) == {family["id"]: {"order": 4}}
    assert calendar_looks.keep(store, sam, family["id"], [("order", None)]) is True
    assert sam.uid not in store["looks"]
    assert calendar_looks.look(store, "nobody", own["id"]) == {}


def test_a_rights_change_between_reading_and_saving_refuses_it(client, auth_headers, monkeypatch):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    _home_path, cals = _calendars(phone, auth)
    monkeypatch.setattr(calendar_looks, "keep", lambda *_a, **_kw: False)
    r = _dav(phone, "PROPPATCH", cals["Family"], auth, ios_colour("#FF2968FF"), **IOS)
    assert _statuses(r) == {COLOR: REFUSED}
