"""Tests for backend.services.contacts_app, contacts_store Recently Deleted/merge, and backend.api.contacts_app."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend import helper_access
from backend.api import contacts_app as api
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import calendar_store as cs
from backend.services import contacts_app as svc
from backend.services import contacts_store as ct


def _person(uid: str, *, role: str = "share_user", scopes: list[str] | None = None, **extra) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {
            "user_id": uid,
            "username": uid,
            "role_id": role,
            "scopes": scopes if scopes is not None else ["shares:read", "shares:user_write"],
            **extra,
        }
    )


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(ct, "DB_PATH", str(tmp_path / "contacts.db"))
    monkeypatch.setattr(cs, "DATA_FILE", str(tmp_path / "calendar.json"))
    return tmp_path


def test_helper_access_blocks_contacts():
    assert "/api/contacts" in helper_access.NEVER


@pytest.mark.asyncio
async def test_privacy_isolation_guests_kids_and_admins(isolated: Path):
    alice = _person("u-alice")
    admin = _person("u-admin", role="admin", scopes=["*"])
    kid = _person("u-kid", role="kid", scopes=["shares:read"])
    guest = _person("u-guest", role="guest", scopes=["shares:read"])

    # Guest & ALL non-person tokens are refused
    with pytest.raises(HTTPException) as exc_g:
        await api.get_contacts_overview(principal=guest)
    assert exc_g.value.status_code == 403

    for flag in ("is_api_token", "is_stream_ticket", "is_console_ticket", "is_system"):
        non_person = _person("u-alice", **{flag: True})
        with pytest.raises(ApiError) as exc_tok:
            await api.get_contacts_overview(principal=non_person)
        assert exc_tok.value.status_code == 403

    # Unknown book query param rejected with 400
    with pytest.raises(HTTPException) as exc_b:
        await api.get_contacts_overview(book="bogus", principal=alice)
    assert exc_b.value.status_code == 400

    # Alice creates a private contact -> Admin MUST NOT see Alice's private contact
    created = await api.create_contact(
        "contacts",
        api.ContactWrite(
            first_name="Ada",
            last_name="Lovelace",
            nickname="Ada",
            org="Analytical",
            title="Mathematician",
            emails=[api.TypedValue(value="ada@example.com", type="work")],
            phones=[api.TypedValue(value="+1 555-0100", type="cell")],
            urls=[api.TypedValue(value="https://example.org/ada,1;2", type="work")],
            groups=["Friends", "Work"],
            birthday="1990-05-12",
            notes="First programmer",
        ),
        principal=alice,
    )
    assert created["contact"]["fn"] == "Ada Lovelace"
    assert created["contact"]["urls"][0]["value"] == "https://example.org/ada,1;2"

    # Admin sees empty contacts
    admin_ov = await api.get_contacts_overview(principal=admin)
    assert admin_ov["contacts"] == []

    # Group & search filtering work cleanly
    alice_grp = await api.get_contacts_overview(group="Work", q="Ada", principal=alice)
    assert len(alice_grp["contacts"]) == 1
    assert (await api.get_contacts_overview(group="Missing", principal=alice))["contacts"] == []

    # Admin creates a Household contact -> Alice AND Kid can view it
    hh = await api.create_contact(
        "household",
        api.ContactWrite(fn="Family Pediatrician", phones=[api.TypedValue(value="555-0199", type="work")]),
        principal=admin,
    )
    hh_name = hh["contact"]["name"]

    kid_ov = await api.get_contacts_overview(principal=kid)
    assert [c["fn"] for c in kid_ov["contacts"]] == ["Family Pediatrician"]
    hh_book = next(b for b in kid_ov["books"] if b["id"] == "household")
    assert hh_book["can_edit"] is False

    # Kid can edit their OWN contacts, but CANNOT mutate/import/merge/read-deleted in Household
    kid_own = await api.create_contact("contacts", api.ContactWrite(fn="Best Friend"), principal=kid)
    assert kid_own["contact"]["fn"] == "Best Friend"

    for coro in (
        api.create_contact("household", api.ContactWrite(fn="Unauthorized"), principal=kid),
        api.update_contact("household", hh_name, api.ContactWrite(fn="Hacked"), principal=kid),
        api.delete_contact("household", hh_name, principal=kid),
        api.list_deleted_contacts("household", principal=kid),
        api.restore_deleted_contact("household", 1, principal=kid),
        api.purge_one_deleted_contact("household", 1, principal=kid),
        api.empty_deleted_contacts("household", principal=kid),
        api.merge_duplicate_contacts(
            "household", api.MergeRequest(primary_name=hh_name, secondary_name="x.vcf"), principal=kid
        ),
        api.import_contacts_vcf(
            "household",
            api.ImportVcfRequest(vcf="BEGIN:VCARD\r\nVERSION:3.0\r\nUID:k1\r\nFN:X\r\nEND:VCARD"),
            principal=kid,
        ),
    ):
        with pytest.raises(HTTPException) as exc_kid:
            await coro
        assert exc_kid.value.status_code == 403


@pytest.mark.asyncio
async def test_lossless_vcard_update_carddav_filenames_and_recently_deleted(isolated: Path):
    alice = _person("u-alice")
    who = cs.who_of(alice)
    # Seed a CardDAV contact using @ and : in filename (Thunderbird/DAVx5 style) + Apple custom props + PNG photo
    card_name = "urn:uuid:grace@example.org.vcf"
    raw_vcf = (
        "BEGIN:VCARD\r\n"
        "VERSION:3.0\r\n"
        "UID:apple-card-1\r\n"
        "FN:Grace Hopper\r\n"
        "N:Hopper;Grace;;;\r\n"
        "BDAY:--12-09\r\n"
        "item1.URL:https://example.org/grace\r\n"
        "item1.X-ABLabel:_$!<HomePage>!$_\r\n"
        "X-CUSTOM-TAG:keep-me\r\n"
        "PHOTO;ENCODING=b;TYPE=PNG:iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=\r\n"
        "END:VCARD\r\n"
    )
    saved = ct.put(who, "contacts", card_name, raw_vcf.encode("utf-8"))

    # Stale ETag update raises 409 contact_conflict
    with pytest.raises(ApiError) as exc_c:
        await api.update_contact(
            "contacts",
            card_name,
            api.ContactWrite(fn="Grace Murray Hopper", if_match='"stale-etag"'),
            principal=alice,
        )
    assert exc_c.value.status_code == 409
    assert exc_c.value.error == "contact_conflict"

    # Matching ETag update preserves X-CUSTOM-TAG, item1.X-ABLabel, PHOTO, and yearless BDAY losslessly
    updated = await api.update_contact(
        "contacts",
        card_name,
        api.ContactWrite(
            fn="Grace Murray Hopper",
            first_name="Grace",
            last_name="Hopper",
            org="US Navy",
            title="Rear Admiral",
            birthday="--12-09",
            addresses=[
                api.AddressItem(street="1 Main St", city="Arlington", region="VA", postal="22201", country="USA")
            ],
            urls=[api.TypedValue(value="https://example.org", type="work")],
            if_match=saved.etag,
        ),
        principal=alice,
    )
    assert updated["contact"]["fn"] == "Grace Murray Hopper"
    assert updated["contact"]["birthday"] == "--12-09"
    assert updated["contact"]["has_photo"] is True
    assert updated["contact"]["photo_data_url"].startswith("data:image/png;base64,")
    stored = ct.card(f"p:{who.uid}", card_name)
    assert stored is not None
    assert "X-CUSTOM-TAG:keep-me" in stored["text"]
    assert "item1.X-ABLabel" in stored["text"]

    # Missing card returns 404
    with pytest.raises(HTTPException) as exc_404:
        await api.update_contact("contacts", "missing.vcf", api.ContactWrite(fn="X"), principal=alice)
    assert exc_404.value.status_code == 404

    # Delete -> Recently Deleted -> restore -> conflict if recreated -> purge
    await api.delete_contact("contacts", card_name, principal=alice)
    deleted = await api.list_deleted_contacts("contacts", principal=alice)
    assert len(deleted["items"]) == 1
    del_id = deleted["items"][0]["id"]

    await api.restore_deleted_contact("contacts", del_id, principal=alice)
    ov = await api.get_contacts_overview(book="contacts", q="Hopper", principal=alice)
    assert len(ov["contacts"]) == 1

    # Restoring missing deleted id -> 404
    with pytest.raises(HTTPException) as exc_r404:
        await api.restore_deleted_contact("contacts", 999999, principal=alice)
    assert exc_r404.value.status_code == 404

    # Delete, recreate same card, then attempt restore -> 409 contact_exists
    await api.delete_contact("contacts", card_name, principal=alice)
    del_id2 = (await api.list_deleted_contacts("contacts", principal=alice))["items"][0]["id"]
    ct.put(who, "contacts", card_name, raw_vcf.encode("utf-8"))
    with pytest.raises(ApiError) as exc_r409:
        await api.restore_deleted_contact("contacts", del_id2, principal=alice)
    assert exc_r409.value.status_code == 409

    await api.purge_one_deleted_contact("contacts", del_id2, principal=alice)
    assert (await api.list_deleted_contacts("contacts", principal=alice))["items"] == []
    assert (await api.empty_deleted_contacts("contacts", principal=alice))["removed"] == 0


@pytest.mark.asyncio
async def test_atomic_merge_with_secondary_photo_vcf4_import_export_and_birthdays(isolated: Path):
    alice = _person("u-alice")
    who = cs.who_of(alice)

    # Multi-vCard import covering:
    # 1) Legacy vCard 2.1 without UID
    # 2) vCard 4.0 with parameterized UID;VALUE=URI:... and PNG photo
    # 3) Distinct non-ASCII UIDs (must not collide on filename!)
    # 4) Malformed card (counted as error, does not abort import)
    png_b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    vcf_payload = (
        "BEGIN:VCARD\r\n"
        "VERSION:2.1\r\n"
        "UID:linus-orig-1\r\n"
        "FN:Linus Torvalds\r\n"
        "EMAIL;TYPE=WORK:linus@example.org\r\n"
        "TEL;TYPE=CELL:+1 503-555-0101\r\n"
        "BDAY:1969-12-28\r\n"
        "CATEGORIES:Linux,Kernel\r\n"
        "END:VCARD\r\n"
        "BEGIN:VCARD\r\n"
        "VERSION:4.0\r\n"
        "UID;VALUE=URI:urn:uuid:linus-dup-2\r\n"
        "FN:Linus T.\r\n"
        "EMAIL;TYPE=HOME:linus@example.org\r\n"
        "EMAIL;TYPE=WORK:torvalds@example.net\r\n"
        f"PHOTO:data:image/png;base64,{png_b64}\r\n"
        "X-SEC-PROP:survived-merge\r\n"
        "NOTE:Creator of Git\r\n"
        "END:VCARD\r\n"
        "BEGIN:VCARD\r\n"
        "VERSION:3.0\r\n"
        "UID:联系人-一\r\n"
        "FN:Leap Year Person\r\n"
        "BDAY:2000-02-29\r\n"
        "TEL;TYPE=MOBILE:+1 (503) 503-555-0202\r\n"
        "END:VCARD\r\n"
        "BEGIN:VCARD\r\n"
        "VERSION:3.0\r\n"
        "UID:联系人-二\r\n"
        "FN:Year Wrap Person\r\n"
        "BDAY:--01-05\r\n"
        "TEL;TYPE=HOME:503-555-0202\r\n"
        "END:VCARD\r\n"
        "BEGIN:VCARD\r\n"
        "VERSION:9.9\r\n"
        "FN:Bad Version\r\n"
        "END:VCARD\r\n"
    )
    imp = await api.import_contacts_vcf("contacts", api.ImportVcfRequest(vcf=vcf_payload), principal=alice)
    assert imp == {"imported": 4, "skipped": 0, "errors": 1}

    # Re-importing exact UIDs skips all 4 cleanly
    imp2 = await api.import_contacts_vcf("contacts", api.ImportVcfRequest(vcf=vcf_payload), principal=alice)
    assert imp2 == {"imported": 0, "skipped": 4, "errors": 1}

    # Duplicate finder detects BOTH same_email (Linus) and same_phone (503-555-0202) clusters
    dups = await api.get_duplicate_contacts("contacts", principal=alice)
    reasons = {cl["reason"] for cl in dups["clusters"]}
    assert {"same_email", "same_phone"} <= reasons

    linus_cluster = next(cl for cl in dups["clusters"] if cl["reason"] == "same_email")
    # Put primary = Linus Torvalds (no photo), secondary = Linus T. (has photo + X-SEC-PROP)
    prim = next(c for c in linus_cluster["contacts"] if c["fn"] == "Linus Torvalds")
    sec = next(c for c in linus_cluster["contacts"] if c["fn"] == "Linus T.")

    # Same-contact merge rejected with 400
    with pytest.raises(HTTPException) as exc_same:
        await api.merge_duplicate_contacts(
            "contacts",
            api.MergeRequest(primary_name=prim["name"], secondary_name=prim["name"]),
            principal=alice,
        )
    assert exc_same.value.status_code == 400

    # Atomic merge carries over secondary's PHOTO + X-SEC-PROP + emails + notes
    merged = await api.merge_duplicate_contacts(
        "contacts",
        api.MergeRequest(primary_name=prim["name"], secondary_name=sec["name"]),
        principal=alice,
    )
    assert merged["contact"]["has_photo"] is True
    assert {e["value"] for e in merged["contact"]["emails"]} == {"linus@example.org", "torvalds@example.net"}
    assert "Creator of Git" in merged["contact"]["notes"]
    stored_merged = ct.card(f"p:{who.uid}", prim["name"])
    assert stored_merged is not None and "X-SEC-PROP:survived-merge" in stored_merged["text"]
    assert len((await api.list_deleted_contacts("contacts", principal=alice))["items"]) == 1

    # Export .vcf returns text/vcard with Content-Disposition attachment & nosniff
    exp = await api.export_contacts_vcf("contacts", principal=alice)
    assert "BEGIN:VCARD" in exp.body.decode("utf-8")
    assert "linus@example.org" in exp.body.decode("utf-8")
    assert exp.headers.get("x-content-type-options") == "nosniff"

    # Upcoming birthdays: Dec 16 -> Dec 28 (12d, turning 57) AND Jan 5 next year (20d, yearless -> None)
    bdays_dec = svc.upcoming_birthdays(who, days=30, today=dt.date(2026, 12, 16))
    assert [b["fn"] for b in bdays_dec] == ["Linus Torvalds", "Year Wrap Person"]
    assert bdays_dec[0]["days_until"] == 12 and bdays_dec[0]["turning_age"] == 57
    assert bdays_dec[1]["days_until"] == 20 and bdays_dec[1]["turning_age"] is None

    # Leap-year birthday Feb 29 falls cleanly on Feb 28 in non-leap year 2026
    bdays_feb = svc.upcoming_birthdays(who, days=10, today=dt.date(2026, 2, 20))
    assert [b["fn"] for b in bdays_feb] == ["Leap Year Person"]
    assert bdays_feb[0]["next_date"] == "2026-02-28"

    # Invalid card name traversal rejected
    with pytest.raises(HTTPException) as exc_bad:
        await api.delete_contact("contacts", "../evil.vcf", principal=alice)
    assert exc_bad.value.status_code == 400


def test_bday_validation_and_photo_sniffing_and_svg_block():
    assert svc._normalize_bday("9999-99-99") == ""
    assert svc._normalize_bday("20000229") == "2000-02-29"
    assert svc._normalize_bday("--0512") == "--05-12"
    assert svc._normalize_bday("--9999") == ""

    svg_vcf = (
        "BEGIN:VCARD\r\n"
        "VERSION:4.0\r\n"
        "UID:svg-1\r\n"
        "FN:XSS Test\r\n"
        "PHOTO:data:image/svg+xml;base64,PHN2ZyBvbmxvYWQ9YWxlcnQoMSk+PC9zdmc+\r\n"
        "END:VCARD\r\n"
    )
    parsed = svc.parse_contact_card({"name": "svg-1.vcf", "etag": '"x"', "text": svg_vcf}, "contacts")
    assert parsed["has_photo"] is False
    assert parsed["photo_data_url"] == ""

    # URI photo skipped, raw JPEG magic bytes detected cleanly
    jpeg_b64 = "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAA=="
    jpg_vcf = (
        "BEGIN:VCARD\r\n"
        "VERSION:3.0\r\n"
        "UID:jpg-1\r\n"
        "FN:Photo Test\r\n"
        "PHOTO;VALUE=URI:https://example.com/p.jpg\r\n"
        f"PHOTO;ENCODING=B:{jpeg_b64}\r\n"
        "END:VCARD\r\n"
    )
    p_jpg = svc.parse_contact_card({"name": "jpg-1.vcf", "etag": '"y"', "text": jpg_vcf}, "contacts")
    assert p_jpg["has_photo"] is True
    assert p_jpg["photo_data_url"].startswith("data:image/jpeg;base64,")
