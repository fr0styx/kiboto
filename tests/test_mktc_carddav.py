"""Phones and computers sync contacts at /dav/addressbooks/ (CardDAV, mkt-c), with Calendar's rules.

The client sessions below are the request shapes iOS Contacts, DAVx5 and Thunderbird send (their
PROPFIND and REPORT bodies, headers and vCards, with the server's names changed): discovery through
/.well-known/carddav, the principal's addressbook-home-set, the books, a first sync, then changes.
Then the rules: kids look at Household only, nobody reads another person's book, the caps, refused
vCards, sync-tokens across a delete and a restored file, the switch and the set-up file.
"""

import base64
import secrets
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from backend import rate_limit
from backend.services import contacts_store as ct
from backend.services import firewall, ssrf_guard
from backend.users_db import create_user

HOME = "192.0.2.20"
NS = {"d": "DAV:", "card": "urn:ietf:params:xml:ns:carddav", "cs": "http://calendarserver.org/ns/"}


@pytest.fixture(autouse=True)
def _home(monkeypatch):
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [])
    rate_limit.reset()
    yield
    rate_limit.reset()


def _phone(address=HOME, scheme="https"):
    import app as app_module

    return TestClient(app_module.app, base_url=f"{scheme}://testserver", client=(address, 50000))


def _person(client, role="share_user"):
    name = f"card{secrets.token_hex(3)}"
    user = create_user(name, name, "GoodPass123!", role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


def _switch(client, admin, contacts=True, calendars=None):
    r = client.patch("/api/calendar/phones/contacts", json={"on": contacts}, headers=admin)
    assert r.status_code == 200 and r.json()["on"] is contacts
    if calendars is not None:
        assert client.patch("/api/calendar/phones/household", json={"on": calendars}, headers=admin).status_code == 200


def _auth(client, person, h):
    r = client.post("/api/calendar/phones", json={"name": "Phone"}, headers=h)
    assert r.status_code == 200, r.text
    raw = f"{person['username']}:{r.json()['password']}"
    return {"Authorization": "Basic " + base64.b64encode(raw.encode()).decode()}


def _dav(phone, method, path, auth, body="", depth="0", **headers):
    hdrs = {**auth, "Depth": depth, "Content-Type": "application/xml; charset=utf-8", **headers}
    return phone.request(method, path, content=body.encode() or None, headers=hdrs)


def _put(phone, path, auth, card, ctype="text/vcard; charset=utf-8", **headers):
    data = card.encode() if isinstance(card, str) else card
    return phone.request("PUT", path, content=data or None, headers={**auth, "Content-Type": ctype, **headers})


def _tree(r):
    assert r.status_code == 207, (r.status_code, r.text)
    return ET.fromstring(r.content)  # our own answer: the stdlib reads it in tests


def _hrefs(tree):
    return [e.text for e in tree.findall("d:response/d:href", NS)]


def _prop(tree, href, name):
    for resp in tree.findall("d:response", NS):
        if resp.find("d:href", NS).text == href:
            for stat in resp.findall("d:propstat", NS):
                if "200" in stat.find("d:status", NS).text:
                    found = stat.find(f"d:prop/{name}", NS)
                    if found is not None:
                        return found
    return None


def _status(tree, href):
    for resp in tree.findall("d:response", NS):
        if resp.find("d:href", NS).text == href:
            found = resp.find("d:status", NS)
            return found.text if found is not None else "propstat"
    return None


def _card(uid, fn, version="3.0", extra=""):
    return f"BEGIN:VCARD\r\nVERSION:{version}\r\nUID:{uid}\r\nFN:{fn}\r\n{extra}END:VCARD\r\n"


# vCard 3.0 as iOS Contacts writes it: groups with Apple's labels, a folded photo, X- properties
IOS_CARD = (
    "BEGIN:VCARD\r\nVERSION:3.0\r\nPRODID:-//Apple Inc.//iPhone OS 26.1//EN\r\nN:Example;Den;;;\r\nFN:Den Example\r\n"
    "ORG:Sports club;\r\nitem1.EMAIL;type=INTERNET;type=pref:den@example.org\r\nitem1.X-ABLabel:_$!<Other>!$_\r\n"
    "TEL;type=CELL;type=VOICE;type=pref:+1 555 0100\r\nitem2.ADR;type=HOME;type=pref:;;1 Main St;Town;;00000;\r\n"
    "item2.X-ABADR:us\r\nPHOTO;ENCODING=b;TYPE=JPEG:/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkS\r\n"
    " Ew8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA\r\n"
    "X-SOCIALPROFILE;type=example:https://example.org/den\r\nUID:ios-6F1E2D\r\nEND:VCARD\r\n"
)

# vCard 4.0 as Thunderbird writes it
TB_CARD = (
    "BEGIN:VCARD\r\nVERSION:4.0\r\nPRODID:-//Thunderbird 140//EN\r\nUID:tb-0d1f-44a2\r\nFN:Ana Example\r\n"
    "N:Example;Ana;;;\r\nEMAIL;PREF=1:ana@example.org\r\nTEL;TYPE=cell;VALUE=TEXT:+1 555 0101\r\n"
    "NOTE:Book club\\, Tuesdays\r\nX-MOZILLA-HTML:FALSE\r\nEND:VCARD\r\n"
)


def _setup(client, admin, role="share_user"):
    _switch(client, admin)
    person, h = _person(client, role)
    return person, h, _auth(client, person, h)


# --- the clients --------------------------------------------------------------------------------


def test_ios_contacts_finds_both_books_and_its_cards_come_back_unchanged(client, auth_headers):
    sam, _h, auth = _setup(client, auth_headers)
    phone = _phone()
    r = phone.request("PROPFIND", "/.well-known/carddav", headers={**auth, "Depth": "0"}, follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/dav/"
    tree = _tree(
        _dav(
            phone,
            "PROPFIND",
            "/dav/",
            auth,
            '<A:propfind xmlns:A="DAV:"><A:prop><A:current-user-principal/><A:principal-URL/><A:resourcetype/>'
            "</A:prop></A:propfind>",
        )
    )
    principal = _prop(tree, "/dav/", "d:current-user-principal").find("d:href", NS).text
    tree = _tree(
        _dav(
            phone,
            "PROPFIND",
            principal,
            auth,
            '<A:propfind xmlns:A="DAV:"><A:prop><B:addressbook-home-set xmlns:B="urn:ietf:params:xml:ns:carddav"/>'
            '<B:directory-gateway xmlns:B="urn:ietf:params:xml:ns:carddav"/><A:displayname/>'
            '<C:email-address-set xmlns:C="http://calendarserver.org/ns/"/><A:principal-collection-set/>'
            "<A:principal-URL/><A:resource-id/><A:supported-report-set/></A:prop></A:propfind>",
        )
    )
    home = _prop(tree, principal, "card:addressbook-home-set").find("d:href", NS).text
    assert home == f"/dav/addressbooks/{sam['id']}/"
    assert _prop(tree, principal, "d:displayname").text
    tree = _tree(
        _dav(
            phone,
            "PROPFIND",
            home,
            auth,
            '<A:propfind xmlns:A="DAV:"><A:prop><A:add-member/><C:bulk-requests xmlns:C="http://me.com/_namespace/"/>'
            '<A:current-user-privilege-set/><A:displayname/><B:max-image-size xmlns:B="urn:ietf:params:xml:ns:carddav"/>'
            '<B:max-resource-size xmlns:B="urn:ietf:params:xml:ns:carddav"/><C:me-card xmlns:C="http://calendarserver.org/ns/"/>'
            "<A:owner/><A:quota-available-bytes/><A:resourcetype/><A:supported-report-set/><A:sync-token/>"
            "</A:prop></A:propfind>",
            depth="1",
        )
    )
    mine, house = f"{home}contacts/", f"{home}household/"
    assert _hrefs(tree) == [home, mine, house]
    assert [_prop(tree, h, "d:displayname").text for h in (mine, house)] == ["My contacts", "Household"]
    assert _prop(tree, mine, "d:resourcetype").find("card:addressbook", NS) is not None
    assert _prop(tree, house, "d:current-user-privilege-set").find("d:privilege/d:write", NS) is not None
    # a new contact: If-None-Match: * and the exact text kept
    r = _put(phone, f"{mine}6F1E2D.vcf", auth, IOS_CARD, ctype="text/vcard", **{"If-None-Match": "*"})
    assert r.status_code == 201 and r.headers["etag"].startswith('"')
    tag = r.headers["etag"]
    sync = (
        '<A:sync-collection xmlns:A="DAV:"><A:sync-token/><A:sync-level>1</A:sync-level>'
        "<A:prop><A:getetag/></A:prop></A:sync-collection>"
    )
    tree = _tree(_dav(phone, "REPORT", mine, auth, sync))
    assert _hrefs(tree) == [f"{mine}6F1E2D.vcf"] and _prop(tree, f"{mine}6F1E2D.vcf", "d:getetag").text == tag
    token = tree.find("d:sync-token", NS).text
    multiget = (
        '<B:addressbook-multiget xmlns:A="DAV:" xmlns:B="urn:ietf:params:xml:ns:carddav"><A:prop><A:getetag/>'
        f"<B:address-data/></A:prop><A:href>{mine}6F1E2D.vcf</A:href><A:href>{mine}gone.vcf</A:href>"
        "</B:addressbook-multiget>"
    )
    tree = _tree(_dav(phone, "REPORT", mine, auth, multiget, depth="1"))
    assert _prop(tree, f"{mine}6F1E2D.vcf", "card:address-data").text == IOS_CARD  # line ends kept too
    assert "404" in _status(tree, f"{mine}gone.vcf")
    r = phone.get(f"{mine}6F1E2D.vcf", headers=auth)
    assert r.status_code == 200 and r.content == IOS_CARD.encode() and r.headers["etag"] == tag
    assert r.headers["content-type"].startswith("text/vcard")
    assert phone.get(f"{mine}6F1E2D.vcf", headers={**auth, "If-None-Match": tag}).status_code == 304
    head = phone.head(f"{mine}6F1E2D.vcf", headers=auth)
    assert head.status_code == 200 and head.headers["content-length"] == str(len(IOS_CARD.encode()))
    # nothing changed: the same token, an empty answer
    again = sync.replace("<A:sync-token/>", f"<A:sync-token>{token}</A:sync-token>")
    tree = _tree(_dav(phone, "REPORT", mine, auth, again))
    assert _hrefs(tree) == [] and tree.find("d:sync-token", NS).text == token


def test_davx5_makes_changes_and_deletes_and_syncs_only_what_changed(client, auth_headers):
    sam, _h, auth = _setup(client, auth_headers)
    phone = _phone()
    principal = f"/dav/principals/{sam['id']}/"
    tree = _tree(
        _dav(
            phone,
            "PROPFIND",
            principal,
            auth,
            '<propfind xmlns="DAV:" xmlns:CARD="urn:ietf:params:xml:ns:carddav"><prop><CARD:addressbook-home-set/>'
            "<group-membership/></prop></propfind>",
        )
    )
    home = _prop(tree, principal, "card:addressbook-home-set").find("d:href", NS).text
    tree = _tree(
        _dav(
            phone,
            "PROPFIND",
            home,
            auth,
            '<propfind xmlns="DAV:" xmlns:CARD="urn:ietf:params:xml:ns:carddav"><prop><resourcetype/><displayname/>'
            "<owner/><current-user-privilege-set/><CARD:addressbook-description/><CARD:supported-address-data/>"
            "</prop></propfind>",
            depth="1",
        )
    )
    house = f"{home}household/"
    versions = [e.get("version") for e in _prop(tree, house, "card:supported-address-data")]
    assert versions == ["3.0", "4.0"]
    tree = _tree(
        _dav(
            phone,
            "PROPFIND",
            house,
            auth,
            '<propfind xmlns="DAV:" xmlns:CARD="urn:ietf:params:xml:ns:carddav" xmlns:CS="http://calendarserver.org/ns/">'
            "<prop><CARD:supported-address-data/><supported-report-set/><CS:getctag/><sync-token/></prop></propfind>",
        )
    )
    reports = [r.tag for r in _prop(tree, house, "d:supported-report-set").iter() if "}" in r.tag]
    assert "{urn:ietf:params:xml:ns:carddav}addressbook-multiget" in reports
    assert "{DAV:}sync-collection" in reports
    first = _tree(
        _dav(
            phone,
            "REPORT",
            house,
            auth,
            '<sync-collection xmlns="DAV:"><sync-token/><sync-level>1</sync-level><prop><getetag/></prop></sync-collection>',
        )
    )
    token = first.find("d:sync-token", NS).text
    a = _card("davx-a", "Alex Example", "4.0", "PRODID:+//IDN bitfire.at//DAVx5/4.5 ez-vcard/0.12\r\n")
    b = _card("davx-b", "Jo Example", "4.0")
    assert _put(phone, f"{house}davx-a.vcf", auth, a, **{"If-None-Match": "*"}).status_code == 201
    made = _put(phone, f"{house}davx-b.vcf", auth, b, **{"If-None-Match": "*"})
    # a second If-None-Match: * on the same name is refused, and a stale If-Match too
    assert _put(phone, f"{house}davx-b.vcf", auth, b, **{"If-None-Match": "*"}).status_code == 412
    assert _put(phone, f"{house}davx-b.vcf", auth, b, **{"If-Match": '"stale"'}).status_code == 412
    assert _put(phone, f"{house}davx-c.vcf", auth, b, **{"If-Match": made.headers["etag"]}).status_code == 412
    changed = _put(
        phone, f"{house}davx-b.vcf", auth, b.replace("Jo Example", "Jo Sample"), **{"If-Match": made.headers["etag"]}
    )
    assert changed.status_code == 204 and changed.headers["etag"] != made.headers["etag"]
    tree = _tree(
        _dav(
            phone,
            "REPORT",
            house,
            auth,
            f'<sync-collection xmlns="DAV:"><sync-token>{token}</sync-token><sync-level>1</sync-level>'
            "<prop><getetag/></prop></sync-collection>",
        )
    )
    assert _hrefs(tree) == [f"{house}davx-a.vcf", f"{house}davx-b.vcf"]
    token = tree.find("d:sync-token", NS).text
    # a delete with the ETag the phone read; then the sync names it gone
    assert phone.delete(f"{house}davx-a.vcf", headers={**auth, "If-Match": '"stale"'}).status_code == 412
    etag_a = phone.get(f"{house}davx-a.vcf", headers=auth).headers["etag"]
    assert phone.delete(f"{house}davx-a.vcf", headers={**auth, "If-Match": etag_a}).status_code == 204
    assert phone.delete(f"{house}davx-a.vcf", headers=auth).status_code == 404
    tree = _tree(
        _dav(
            phone,
            "REPORT",
            house,
            auth,
            f'<sync-collection xmlns="DAV:"><sync-token>{token}</sync-token><sync-level>1</sync-level>'
            "<prop><getetag/></prop></sync-collection>",
        )
    )
    assert _hrefs(tree) == [f"{house}davx-a.vcf"] and "404" in _status(tree, f"{house}davx-a.vcf")
    # a token not of this file: the phone reads the whole book again
    bad = '<sync-collection xmlns="DAV:"><sync-token>https://example.org/1</sync-token><prop><getetag/></prop></sync-collection>'
    r = _dav(phone, "REPORT", house, auth, bad)
    assert r.status_code == 403 and b"valid-sync-token" in r.content


def test_thunderbird_finds_the_books_through_well_known_and_its_4_0_card_round_trips(client, auth_headers):
    sam, _h, auth = _setup(client, auth_headers)
    phone = _phone()
    r = _dav(
        phone,
        "PROPFIND",
        "/.well-known/carddav",
        auth,
        '<propfind xmlns="DAV:"><prop><resourcetype/><displayname/><current-user-principal/>'
        "<current-user-privilege-set/></prop></propfind>",
    )
    # it follows the redirect and asks /dav/ the same
    assert [h.status_code for h in r.history] == [301]
    assert (
        _prop(_tree(r), "/dav/", "d:current-user-principal").find("d:href", NS).text == f"/dav/principals/{sam['id']}/"
    )
    home = f"/dav/addressbooks/{sam['id']}/"
    body = (
        '<propfind xmlns="DAV:" xmlns:cs="http://calendarserver.org/ns/" xmlns:card="urn:ietf:params:xml:ns:carddav">'
        "<prop><resourcetype/><displayname/><current-user-privilege-set/><cs:getctag/><sync-token/></prop></propfind>"
    )
    tree = _tree(_dav(phone, "PROPFIND", home, auth, body, depth="1"))
    mine = f"{home}contacts/"
    ctag = _prop(tree, mine, "cs:getctag").text
    r = _put(phone, f"{mine}tb-0d1f-44a2.vcf", auth, TB_CARD)
    assert r.status_code == 201
    tree = _tree(_dav(phone, "PROPFIND", home, auth, body, depth="1"))
    assert _prop(tree, mine, "cs:getctag").text != ctag
    assert phone.get(f"{mine}tb-0d1f-44a2.vcf", headers=auth).text == TB_CARD
    # Depth 1 on the book lists the card with its ETag (no text unless asked)
    tree = _tree(
        _dav(phone, "PROPFIND", mine, auth, '<propfind xmlns="DAV:"><prop><getetag/></prop></propfind>', depth="1")
    )
    assert _hrefs(tree) == [mine, f"{mine}tb-0d1f-44a2.vcf"]
    tree = _tree(
        _dav(phone, "PROPFIND", f"{mine}tb-0d1f-44a2.vcf", auth, "<propfind xmlns='DAV:'><allprop/></propfind>")
    )
    assert _prop(tree, f"{mine}tb-0d1f-44a2.vcf", "d:getetag").text == r.headers["etag"]
    assert _prop(tree, f"{mine}tb-0d1f-44a2.vcf", "card:address-data") is None  # allprop leaves the text out
    # a GET of a book, a PROPPATCH or a MKCOL is not offered
    assert phone.get(mine, headers=auth).status_code == 405
    assert _dav(phone, "PROPPATCH", mine, auth, "<x/>").status_code == 403
    assert _dav(phone, "MKCOL", f"{home}new/", auth).status_code == 403
    assert _put(phone, mine, auth, TB_CARD).status_code == 405


# --- who sees what ------------------------------------------------------------------------------


def test_a_kid_looks_at_household_changes_their_own_and_nobody_reads_anothers_book(client, auth_headers):
    sam, _h, sam_auth = _setup(client, auth_headers)
    kid, kid_h = _person(client, "kid")
    kid_auth = _auth(client, kid, kid_h)
    admin, admin_h = _person(client, "superadmin")
    admin_auth = _auth(client, admin, admin_h)
    alex, alex_h = _person(client)
    alex_auth = _auth(client, alex, alex_h)
    phone = _phone()
    sams, kids = f"/dav/addressbooks/{sam['id']}/", f"/dav/addressbooks/{kid['id']}/"
    assert _put(phone, f"{sams}contacts/a.vcf", sam_auth, _card("a", "Private")).status_code == 201
    assert _put(phone, f"{sams}household/h.vcf", sam_auth, _card("h", "Plumber")).status_code == 201
    # the kid reads Household and may not change it; their own book is theirs
    assert phone.get(f"{kids}household/h.vcf", headers=kid_auth).status_code == 200
    r = _put(phone, f"{kids}household/k.vcf", kid_auth, _card("k", "Friend"))
    assert r.status_code == 403 and b"need-privileges" in r.content
    assert phone.delete(f"{kids}household/h.vcf", headers=kid_auth).status_code == 403
    assert _put(phone, f"{kids}contacts/k.vcf", kid_auth, _card("k", "Friend")).status_code == 201
    tree = _tree(
        _dav(
            phone,
            "PROPFIND",
            kids,
            kid_auth,
            "<propfind xmlns='DAV:'><prop><current-user-privilege-set/></prop></propfind>",
            depth="1",
        )
    )
    assert _prop(tree, f"{kids}household/", "d:current-user-privilege-set").find("d:privilege/d:write", NS) is None
    assert _prop(tree, f"{kids}contacts/", "d:current-user-privilege-set").find("d:privilege/d:write", NS) is not None
    # another person's book: 404 for the kid, the administrator and another adult, by any path
    for auth, me in ((kid_auth, kid), (admin_auth, admin), (alex_auth, alex)):
        assert phone.get(f"{sams}contacts/a.vcf", headers=auth).status_code == 404
        assert _dav(phone, "PROPFIND", f"{sams}contacts/", auth, "", depth="1").status_code == 404
        tree = _tree(
            _dav(
                phone,
                "REPORT",
                f"/dav/addressbooks/{me['id']}/contacts/",
                auth,
                "<card:addressbook-multiget xmlns:d='DAV:' xmlns:card='urn:ietf:params:xml:ns:carddav'><d:prop>"
                f"<card:address-data/></d:prop><d:href>{sams}contacts/a.vcf</d:href></card:addressbook-multiget>",
            )
        )
        assert "404" in _status(tree, f"{sams}contacts/a.vcf")
    # Household is shared both ways: Alex changes what Sam added, Sam's phone reads it
    alexs = f"/dav/addressbooks/{alex['id']}/household/"
    tag = phone.get(f"{alexs}h.vcf", headers=alex_auth).headers["etag"]
    assert _put(phone, f"{alexs}h.vcf", alex_auth, _card("h", "Plumber Den"), **{"If-Match": tag}).status_code == 204
    assert "Plumber Den" in phone.get(f"{sams}household/h.vcf", headers=sam_auth).text


def test_guests_and_switch_off_and_outside_get_nothing(client, auth_headers, monkeypatch):
    from backend.users_db import update_user_profile

    sam, _h, auth = _setup(client, auth_headers)
    phone = _phone()
    mine = f"/dav/addressbooks/{sam['id']}/contacts/"
    assert _put(phone, f"{mine}a.vcf", auth, _card("a", "Den")).status_code == 201
    assert _dav(_phone("198.51.100.7"), "PROPFIND", mine, auth).status_code == 403
    assert _dav(_phone(scheme="http"), "PROPFIND", mine, auth).status_code == 403
    assert _phone("198.51.100.7").get("/.well-known/carddav", follow_redirects=False).status_code == 403
    guest, guest_h = _person(client)
    guest_auth = _auth(client, guest, guest_h)
    update_user_profile(guest["id"], role_id="guest")
    assert _dav(phone, "PROPFIND", f"/dav/addressbooks/{guest['id']}/", guest_auth).status_code == 401
    # off: every address answers 404, and the contacts stay
    _switch(client, auth_headers, contacts=False)
    assert _dav(phone, "PROPFIND", mine, auth).status_code == 404
    assert phone.get("/.well-known/carddav", follow_redirects=False).status_code == 404
    assert phone.options("/dav/").status_code == 404
    _switch(client, auth_headers)
    assert phone.get(f"{mine}a.vcf", headers=auth).status_code == 200


def test_contacts_alone_leave_the_calendars_shut_and_both_name_both(client, auth_headers):
    sam, sam_h, auth = _setup(client, auth_headers)
    phone = _phone()
    r = phone.options("/dav/")
    assert "addressbook" in r.headers["dav"] and "calendar-access" not in r.headers["dav"]
    principal = f"/dav/principals/{sam['id']}/"
    body = (
        "<d:propfind xmlns:d='DAV:' xmlns:c='urn:ietf:params:xml:ns:caldav' xmlns:card='urn:ietf:params:xml:ns:carddav'>"
        "<d:prop><c:calendar-home-set/><card:addressbook-home-set/></d:prop></d:propfind>"
    )
    tree = _tree(_dav(phone, "PROPFIND", principal, auth, body))
    assert _prop(tree, principal, "card:addressbook-home-set") is not None
    assert _prop(tree, principal, "{urn:ietf:params:xml:ns:caldav}calendar-home-set") is None
    assert _dav(phone, "PROPFIND", f"/dav/calendars/{sam['id']}/", auth, depth="1").status_code == 404
    assert phone.get("/.well-known/caldav", follow_redirects=False).status_code == 404
    # the phone password was made while only contacts sync; the set-up file has the contacts alone
    import plistlib

    data = plistlib.loads(phone.get("/api/calendar/phones/profile", headers=sam_h).content)
    assert [p["PayloadType"] for p in data["PayloadContent"]] == ["com.apple.carddav.account"]
    assert (
        data["PayloadContent"][0]["CardDAVPrincipalURL"] == "/dav/" and data["PayloadDisplayName"] == "Kiboto contacts"
    )
    assert client.get("/api/calendar/phones", headers=sam_h).json()["contacts"] is True
    _switch(client, auth_headers, calendars=True)
    assert "calendar-access" in phone.options("/dav/").headers["dav"]
    tree = _tree(_dav(phone, "PROPFIND", principal, auth, body))
    assert _prop(tree, principal, "{urn:ietf:params:xml:ns:caldav}calendar-home-set") is not None
    data = plistlib.loads(phone.get("/api/calendar/phones/profile", headers=sam_h).content)
    kinds = [p["PayloadType"] for p in data["PayloadContent"]]
    assert kinds == ["com.apple.caldav.account", "com.apple.carddav.account"]
    assert data["PayloadDisplayName"] == "Kiboto calendars and contacts"
    # calendars alone: no addressbook-home-set, /dav/addressbooks/ answers 404
    _switch(client, auth_headers, contacts=False)
    tree = _tree(_dav(phone, "PROPFIND", principal, auth, body))
    assert _prop(tree, principal, "card:addressbook-home-set") is None
    assert _dav(phone, "PROPFIND", f"/dav/addressbooks/{sam['id']}/", auth).status_code == 404
    # only an administrator turns contacts on
    assert client.patch("/api/calendar/phones/contacts", json={"on": True}, headers=sam_h).status_code == 403


# --- what a contact may be ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        _card("x", "No version").replace("VERSION:3.0\r\n", ""),
        _card("x", "Old", version="2.1"),
        "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:No UID\r\nEND:VCARD\r\n",
        _card("x", "One") + _card("y", "Two"),
        _card("x", "Nested", extra="BEGIN:VCARD\r\nEND:VCARD\r\n"),
        _card("x", "Open").replace("END:VCARD\r\n", ""),
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n",
        _card("x", "Bad line", extra="this is not a property\r\n"),
        _card("x", "Bad name", extra="TEL_HOME:1\r\n"),
        _card("x", "Bad quote", extra='TEL;TYPE="cell:1\r\n'),
        _card("x", "Control", extra="NOTE:a\x00b\r\n"),
        b"BEGIN:VCARD\r\nVERSION:3.0\r\nUID:x\r\nFN:L\r\nNOTE:caf\xe9\r\nEND:VCARD\r\n",
        "",
    ],
)
def test_malformed_vcards_are_refused(client, auth_headers, body):
    sam, _h, auth = _setup(client, auth_headers)
    r = _put(_phone(), f"/dav/addressbooks/{sam['id']}/contacts/x.vcf", auth, body)
    assert r.status_code == 403 and b"valid-address-data" in r.content


def test_wrong_types_photos_uids_and_the_caps(client, auth_headers, monkeypatch):
    sam, _h, auth = _setup(client, auth_headers)
    phone = _phone()
    mine = f"/dav/addressbooks/{sam['id']}/contacts/"
    r = _put(phone, f"{mine}a.vcf", auth, _card("a", "Den"), ctype="text/calendar")
    assert r.status_code == 415 and b"supported-address-data" in r.content
    big = _card("p", "Photo", extra="PHOTO;ENCODING=b;TYPE=JPEG:" + "A" * (512 * 1024 + 1) + "\r\n")
    r = _put(phone, f"{mine}p.vcf", auth, big)
    assert r.status_code == 403 and b"max-resource-size" in r.content and b"512 KB" in r.content
    r = _put(phone, f"{mine}huge.vcf", auth, "X" * (1024 * 1024 + 1))
    assert r.status_code == 413
    assert _put(phone, f"{mine}a.vcf", auth, _card("a", "Den")).status_code == 201
    r = _put(phone, f"{mine}b.vcf", auth, _card("a", "Den again"))
    assert r.status_code == 403 and b"no-uid-conflict" in r.content
    assert _put(phone, f"{mine}bad%2Fname", auth, _card("z", "Z")).status_code == 404
    # at most MAX_CARDS each, counted in both books; deleting is never refused
    monkeypatch.setattr(ct, "MAX_CARDS", 2)
    assert _put(phone, f"/dav/addressbooks/{sam['id']}/household/b.vcf", auth, _card("b", "Jo")).status_code == 201
    r = _put(phone, f"{mine}c.vcf", auth, _card("c", "Ana"), **{"Accept-Language": "de"})
    assert r.status_code == 507 and b"quota-not-exceeded" in r.content and b"20.000" in r.content
    assert _put(phone, f"{mine}a.vcf", auth, _card("a", "Den Example")).status_code == 204  # a change still saves
    assert phone.delete(f"{mine}a.vcf", headers=auth).status_code == 204
    assert _put(phone, f"{mine}c.vcf", auth, _card("c", "Ana")).status_code == 201
    # and MAX_BYTES: a change that grows past it is refused, one that shrinks is not
    monkeypatch.setattr(ct, "MAX_BYTES", 400)
    grown = _card("c", "Ana", extra="NOTE:" + "n" * 300 + "\r\n")
    assert _put(phone, f"{mine}c.vcf", auth, grown).status_code == 507
    assert _put(phone, f"{mine}c.vcf", auth, _card("c", "A")).status_code == 204


def test_addressbook_query_filters_and_limits(client, auth_headers):
    sam, _h, auth = _setup(client, auth_headers)
    phone = _phone()
    mine = f"/dav/addressbooks/{sam['id']}/contacts/"
    _put(phone, f"{mine}den.vcf", auth, IOS_CARD)
    _put(phone, f"{mine}ana.vcf", auth, TB_CARD)
    _put(phone, f"{mine}jo.vcf", auth, _card("jo", "Jo Sample", extra="TEL;TYPE=work:+1 555 0102\r\n"))

    def query(filt, limit=""):
        body = (
            "<card:addressbook-query xmlns:d='DAV:' xmlns:card='urn:ietf:params:xml:ns:carddav'>"
            f"<d:prop><d:getetag/></d:prop>{filt}{limit}</card:addressbook-query>"
        )
        r = _dav(phone, "REPORT", mine, auth, body, depth="1")
        return r if r.status_code != 207 else sorted(h.rsplit("/", 1)[1] for h in _hrefs(_tree(r)))

    pf = "<card:prop-filter name='{n}'{t}>{inner}</card:prop-filter>"
    tm = "<card:text-match match-type='{m}'{x}>{v}</card:text-match>"

    def filt(*fs, test=""):
        return f"<card:filter{test}>{''.join(fs)}</card:filter>"

    assert query(filt(pf.format(n="FN", t="", inner=tm.format(m="contains", x="", v="example")))) == [
        "ana.vcf",
        "den.vcf",
    ]
    assert query(filt(pf.format(n="EMAIL", t="", inner=tm.format(m="equals", x="", v="ANA@example.org")))) == [
        "ana.vcf"
    ]
    assert query(filt(pf.format(n="FN", t="", inner=tm.format(m="starts-with", x="", v="jo")))) == ["jo.vcf"]
    assert query(
        filt(pf.format(n="FN", t="", inner=tm.format(m="ends-with", x=" negate-condition='yes'", v="sample")))
    ) == [
        "ana.vcf",
        "den.vcf",
    ]
    assert query(filt(pf.format(n="NOTE", t="", inner="<card:is-not-defined/>"))) == ["den.vcf", "jo.vcf"]
    tel_work = pf.format(
        n="TEL",
        t="",
        inner="<card:param-filter name='TYPE'><card:text-match match-type='equals'>work</card:text-match></card:param-filter>",
    )
    assert query(filt(tel_work)) == ["jo.vcf"]
    cell = "<card:param-filter name='TYPE'><card:text-match>cell</card:text-match></card:param-filter>"
    assert query(filt(pf.format(n="TEL", t="", inner=cell))) == ["ana.vcf", "den.vcf"]
    nope = "<card:param-filter name='X-NOPE'><card:is-not-defined/></card:param-filter>"
    assert query(filt(pf.format(n="TEL", t="", inner=nope))) == ["ana.vcf", "den.vcf", "jo.vcf"]
    both = pf.format(n="FN", t="", inner=tm.format(m="contains", x="", v="example")) + pf.format(
        n="ORG", t="", inner=""
    )
    assert query(filt(both, test=" test='allof'")) == ["den.vcf"]
    assert query(filt(both)) == ["ana.vcf", "den.vcf"]
    two_matches = pf.format(
        n="FN", t=" test='allof'", inner=tm.format(m="contains", x="", v="ana") + tm.format(m="contains", x="", v="den")
    )
    assert query(filt(two_matches)) == []
    assert query("") == ["ana.vcf", "den.vcf", "jo.vcf"]
    r = query("", "<card:limit><card:nresults>1</card:nresults></card:limit>")
    assert len(r) == 2 and r[0] == ""  # one card and the book itself (507: more were found)
    octet = "<card:text-match collation='i;octet'>Den</card:text-match>"
    assert query(filt(pf.format(n="FN", t="", inner=octet))) == ["den.vcf"]
    unknown = "<card:text-match collation='x;unknown'>a</card:text-match>"
    r = query(filt(pf.format(n="FN", t="", inner=unknown)))
    assert r.status_code == 403 and b"supported-collation" in r.content
    r = _dav(phone, "REPORT", mine, auth, "<d:expand-property xmlns:d='DAV:'/>")
    assert r.status_code == 403 and b"supported-report" in r.content
    assert _dav(phone, "REPORT", mine, auth, "").status_code == 400
    assert _dav(phone, "REPORT", mine, auth, "<broken").status_code == 400


# --- sync across time ---------------------------------------------------------------------------


def test_a_restored_file_makes_phones_read_all_again_and_old_tokens_end(client, auth_headers, monkeypatch, tmp_path):
    import shutil

    sam, _h, auth = _setup(client, auth_headers)
    phone = _phone()
    mine = f"/dav/addressbooks/{sam['id']}/contacts/"
    sync = '<sync-collection xmlns="DAV:"><sync-token>{}</sync-token><prop><getetag/></prop></sync-collection>'
    _put(phone, f"{mine}a.vcf", auth, _card("a", "Den"))
    shutil.copy(ct.DB_PATH, tmp_path / "backup.db")  # a backup taken now
    _put(phone, f"{mine}b.vcf", auth, _card("b", "Ana"))
    token = _tree(_dav(phone, "REPORT", mine, auth, sync.format(""))).find("d:sync-token", NS).text
    shutil.copy(tmp_path / "backup.db", ct.DB_PATH)  # put back: behind the phone
    r = _dav(phone, "REPORT", mine, auth, sync.format(token))
    assert r.status_code == 403 and b"valid-sync-token" in r.content
    tree = _tree(_dav(phone, "REPORT", mine, auth, sync.format("")))
    assert _hrefs(tree) == [f"{mine}a.vcf"]
    fresh = tree.find("d:sync-token", NS).text
    assert fresh != token and _hrefs(_tree(_dav(phone, "REPORT", mine, auth, sync.format(fresh)))) == []


def test_the_journal_forgets_old_changes(monkeypatch):
    from backend.services.calendar_store import Who

    monkeypatch.setattr(ct, "SYNC_KEEP", 3)
    sam = Who("u-sam")
    first = ct.sync_token()
    assert ct.listing("p:u-sam") == [] and ct.ctag("p:u-sam") == "new-0"
    for i in range(5):
        ct.put(sam, ct.MINE, f"{i}.vcf", _card(str(i), f"N{i}").encode())
    assert ct.changes("p:u-sam", first) is None  # a token from before the file began
    old = ct.sync_token().rsplit("-", 1)[0] + "-1"
    assert ct.changes("p:u-sam", old) is None  # older than the journal remembers
    recent = ct.sync_token().rsplit("-", 1)[0] + "-3"
    assert ct.changes("p:u-sam", recent) == (["3.vcf", "4.vcf"], [])
    assert ct.changes("p:u-sam", ct.sync_token().rsplit("-", 1)[0] + "-99") is None
    assert ct.changes("p:u-sam", ct.sync_token().rsplit("-", 1)[0] + "-x") is None
    with pytest.raises(ct.Refused) as e:
        ct.put(Who("u-guest", "guest"), ct.MINE, "g.vcf", _card("g", "G").encode())
    assert e.value.status == 404
    with pytest.raises(ct.Refused):
        ct.delete(Who("u-guest", "guest"), ct.MINE, "g.vcf")


def test_deleted_cards_are_kept_30_days_then_gone(monkeypatch):
    import sqlite3

    from backend.services.calendar_store import Who

    sam = Who("u-sam")
    clock = [1_000_000.0]
    monkeypatch.setattr(ct.time, "time", lambda: clock[0])
    monkeypatch.setattr(ct, "MAX_DELETED", 2)
    for i in range(3):
        ct.put(sam, ct.MINE, f"{i}.vcf", _card(str(i), f"N{i}").encode())
        clock[0] += 1
        ct.delete(sam, ct.MINE, f"{i}.vcf")

    def kept():
        with sqlite3.connect(ct.DB_PATH) as conn:
            return [r[0] for r in conn.execute("SELECT name FROM deleted ORDER BY at")]

    assert kept() == ["1.vcf", "2.vcf"]  # at most MAX_DELETED each
    clock[0] += ct.KEEP_DELETED_S + 10
    ct.put(sam, ct.MINE, "x.vcf", _card("x", "X").encode())
    ct.delete(sam, ct.MINE, "x.vcf")
    assert kept() == ["x.vcf"]


# --- a person's data ----------------------------------------------------------------------------


def test_my_data_carries_the_contacts_and_deleting_the_account_erases_their_own(client, auth_headers):
    from backend.services import user_data

    sam, _h, auth = _setup(client, auth_headers)
    phone = _phone()
    _put(phone, f"/dav/addressbooks/{sam['id']}/contacts/a.vcf", auth, _card("a", "Private"))
    _put(phone, f"/dav/addressbooks/{sam['id']}/household/h.vcf", auth, _card("h", "Plumber"))
    out = user_data.export_user(sam)["contacts"]
    assert "FN:Private" in out["my_contacts"][0] and "FN:Plumber" in out["household_made"][0]
    assert user_data.erase_user_data(sam, ("contacts",)) == {"contacts": 1}
    assert ct.listing(f"p:{sam['id']}") == [] and len(ct.listing(ct.HOUSEHOLD)) == 1
    assert ct.forget("") == 0


def test_a_failed_erase_says_so(monkeypatch):
    import sqlite3

    from backend.services import user_data

    def broken(_uid):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(ct, "forget", broken)
    done = user_data.erase_user_data({"id": "u1", "username": "sam"}, ("contacts",))
    assert "error" in done["contacts"]
