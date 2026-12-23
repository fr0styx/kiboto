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
    assert imp == {"imported": 4, "skipped": 0, "errors": 1, "truncated": False, "total_found": 5}

    # Re-importing exact UIDs skips all 4 cleanly
    imp2 = await api.import_contacts_vcf("contacts", api.ImportVcfRequest(vcf=vcf_payload), principal=alice)
    assert imp2 == {"imported": 0, "skipped": 4, "errors": 1, "truncated": False, "total_found": 5}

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


@pytest.mark.asyncio
async def test_photo_upload_keep_remove_and_strict_validation(isolated: Path):
    import base64

    alice = _person("u-alice")
    who = cs.who_of(alice)

    jpeg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    gif_bytes = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
    webp_bytes = b"RIFF\x18\x00\x00\x00WEBPVP8 \x0c\x00\x00\x00"

    jpeg_url = "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes).decode("ascii")
    png_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
    gif_url = "data:image/gif;base64," + base64.b64encode(gif_bytes).decode("ascii")
    webp_url = "data:image/webp;base64," + base64.b64encode(webp_bytes).decode("ascii")

    # Create contact with JPEG photo
    res = await api.create_contact(
        "contacts",
        api.ContactWrite(fn="Photo User", photo_action="set", photo_data_url=jpeg_url),
        principal=alice,
    )
    cname = res["contact"]["name"]
    assert res["contact"]["has_photo"] is True
    assert res["contact"]["photo_data_url"].startswith("data:image/jpeg;base64,")

    # Edit with photo_action="keep" preserves existing photo losslessly
    kept = await api.update_contact(
        "contacts",
        cname,
        api.ContactWrite(fn="Photo User Kept", photo_action="keep", if_match=res["contact"]["etag"]),
        principal=alice,
    )
    assert kept["contact"]["has_photo"] is True
    assert kept["contact"]["photo_data_url"] == res["contact"]["photo_data_url"]

    # Replace with PNG, GIF, WebP
    for url, mime in ((png_url, "image/png"), (gif_url, "image/gif"), (webp_url, "image/webp")):
        upd = await api.update_contact(
            "contacts",
            cname,
            api.ContactWrite(fn="Photo User", photo_action="set", photo_data_url=url),
            principal=alice,
        )
        assert upd["contact"]["has_photo"] is True
        assert upd["contact"]["photo_data_url"].startswith(f"data:{mime};base64,")

    # Remove photo strips PHOTO and grouped *.PHOTO while keeping X-CUSTOM
    v4_card = (
        "BEGIN:VCARD\r\n"
        "VERSION:4.0\r\n"
        "UID:v4-photo-1\r\n"
        "FN:V4 User\r\n"
        f"item1.PHOTO:{png_url}\r\n"
        "X-KEEP-ME:yes\r\n"
        "END:VCARD\r\n"
    )
    ct.put(who, "contacts", "v4-photo-1.vcf", v4_card.encode("utf-8"))
    v4_set = await api.update_contact(
        "contacts",
        "v4-photo-1.vcf",
        api.ContactWrite(fn="V4 User", photo_action="set", photo_data_url=jpeg_url),
        principal=alice,
    )
    stored_v4 = ct.card(f"p:{who.uid}", "v4-photo-1.vcf")
    assert stored_v4 is not None
    assert "PHOTO:data:image/jpeg;base64," in stored_v4["text"]
    assert "item1.PHOTO" not in stored_v4["text"]
    assert "X-KEEP-ME:yes" in stored_v4["text"]
    assert v4_set["contact"]["has_photo"] is True

    v4_rm = await api.update_contact(
        "contacts",
        "v4-photo-1.vcf",
        api.ContactWrite(fn="V4 User", photo_action="remove"),
        principal=alice,
    )
    assert v4_rm["contact"]["has_photo"] is False
    stored_rm = ct.card(f"p:{who.uid}", "v4-photo-1.vcf")
    assert stored_rm is not None and "PHOTO" not in stored_rm["text"] and "X-KEEP-ME:yes" in stored_rm["text"]

    # Security rejections: SVG, HTML disguised as JPEG, bad base64, empty, oversized >512KB
    bad_urls = [
        "data:image/svg+xml;base64," + base64.b64encode(b"<svg onload=alert(1)></svg>").decode("ascii"),
        "data:image/jpeg;base64," + base64.b64encode(b"<html><script>alert(1)</script></html>").decode("ascii"),
        "data:image/png;base64,!!!not-base64!!!",
        "",
        "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes + b"A" * (520 * 1024)).decode("ascii"),
    ]
    for bad in bad_urls:
        with pytest.raises(HTTPException) as exc:
            await api.create_contact(
                "contacts",
                api.ContactWrite(fn="Bad Photo", photo_action="set", photo_data_url=bad),
                principal=alice,
            )
        assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_bulk_actions_rbac_and_export_selected(isolated: Path):
    import base64

    alice = _person("u-alice")
    admin = _person("u-admin", role="admin", scopes=["*"])
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"])
    alice_who = cs.who_of(alice)
    kid_who = cs.who_of(kid)

    jpeg_b64 = base64.b64encode(b"\xff\xd8\xff\xe0\x00\x10JFIF").decode("ascii")
    raw_a = (
        "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:bulk-a\r\nFN:Alpha\r\n"
        f"PHOTO;ENCODING=b;TYPE=JPEG:{jpeg_b64}\r\nX-CUSTOM:keep-me\r\nEND:VCARD\r\n"
    )
    raw_b = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:bulk-b\r\nFN:Beta\r\nCATEGORIES:Old\r\nEND:VCARD\r\n"
    raw_hh = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:bulk-hh\r\nFN:Household Plumber\r\nX-HH-PROP:plumber\r\nEND:VCARD\r\n"
    ct.put(alice_who, "contacts", "bulk-a.vcf", raw_a.encode("utf-8"))
    ct.put(alice_who, "contacts", "bulk-b.vcf", raw_b.encode("utf-8"))
    ct.put(cs.who_of(admin), "household", "bulk-hh.vcf", raw_hh.encode("utf-8"))

    # Bulk add_group & remove_group preserve PHOTO and X-CUSTOM
    added = await api.bulk_contacts_action(
        api.BulkActionRequest(
            action="add_group",
            items=[
                api.BulkContactItem(book="contacts", name="bulk-a.vcf"),
                api.BulkContactItem(book="contacts", name="bulk-b.vcf"),
            ],
            group="VIP",
        ),
        principal=alice,
    )
    assert added["succeeded"] == 2
    a_card = ct.card(f"p:{alice_who.uid}", "bulk-a.vcf")
    assert a_card is not None and "X-CUSTOM:keep-me" in a_card["text"] and "PHOTO" in a_card["text"]

    removed = await api.bulk_contacts_action(
        api.BulkActionRequest(
            action="remove_group",
            items=[api.BulkContactItem(book="contacts", name="bulk-a.vcf")],
            group="VIP",
        ),
        principal=alice,
    )
    assert removed["succeeded"] == 1

    # Kid RBAC: 403 deleting/grouping household OR copying INTO household
    for req in (
        api.BulkActionRequest(action="delete", items=[api.BulkContactItem(book="household", name="bulk-hh.vcf")]),
        api.BulkActionRequest(
            action="add_group",
            items=[api.BulkContactItem(book="household", name="bulk-hh.vcf")],
            group="Kids",
        ),
        api.BulkActionRequest(
            action="move_to_book",
            items=[api.BulkContactItem(book="household", name="bulk-hh.vcf")],
            target_book="contacts",
        ),
    ):
        with pytest.raises(HTTPException) as exc:
            await api.bulk_contacts_action(req, principal=kid)
        assert exc.value.status_code == 403

    # Kid CAN copy FROM read-only household INTO their own contacts!
    kid_copy = await api.bulk_contacts_action(
        api.BulkActionRequest(
            action="copy_to_book",
            items=[api.BulkContactItem(book="household", name="bulk-hh.vcf")],
            target_book="contacts",
        ),
        principal=kid,
    )
    assert kid_copy["succeeded"] == 1
    assert len(kid_copy["created"]) == 1
    copied_name = kid_copy["created"][0]["name"]
    copied_row = ct.card(f"p:{kid_who.uid}", copied_name)
    assert copied_row is not None and "X-HH-PROP:plumber" in copied_row["text"]
    assert "UID:bulk-hh" not in copied_row["text"]  # fresh UID!

    # Kid gets 403 copying INTO household
    with pytest.raises(HTTPException) as exc_kid_hh:
        await api.bulk_contacts_action(
            api.BulkActionRequest(
                action="copy_to_book",
                items=[api.BulkContactItem(book="contacts", name=copied_name)],
                target_book="household",
            ),
            principal=kid,
        )
    assert exc_kid_hh.value.status_code == 403

    # Adult move_to_book: moves Alice's starred contact to household, migrates favorite & soft-deletes source
    await api.set_contact_favorite("contacts", "bulk-a.vcf", api.FavoriteRequest(favorite=True), principal=alice)
    moved = await api.bulk_contacts_action(
        api.BulkActionRequest(
            action="move_to_book",
            items=[api.BulkContactItem(book="contacts", name="bulk-a.vcf")],
            target_book="household",
        ),
        principal=alice,
    )
    assert moved["succeeded"] == 1
    moved_name = moved["created"][0]["name"]
    assert ct.card(f"p:{alice_who.uid}", "bulk-a.vcf") is None
    assert ct.is_favorite(alice_who, "household", moved_name) is True
    assert len((await api.list_deleted_contacts("contacts", principal=alice))["items"]) == 1

    # Export selected: strictly scoped to caller's authorized books (admin cannot read Alice's private bulk-b.vcf)
    admin_exp = await api.export_selected_contacts(
        api.ExportSelectedRequest(items=[api.BulkContactItem(book="contacts", name="bulk-b.vcf")]),
        principal=admin,
    )
    assert admin_exp["count"] == 0 and admin_exp["vcf"] == ""

    alice_exp = await api.export_selected_contacts(
        api.ExportSelectedRequest(
            items=[
                api.BulkContactItem(book="contacts", name="bulk-b.vcf"),
                api.BulkContactItem(book="household", name="bulk-hh.vcf"),
            ]
        ),
        principal=alice,
    )
    assert alice_exp["count"] == 2
    assert "FN:Beta" in alice_exp["vcf"] and "FN:Household Plumber" in alice_exp["vcf"]

    # Bulk delete moves bulk-b.vcf to Recently Deleted
    deleted = await api.bulk_contacts_action(
        api.BulkActionRequest(action="delete", items=[api.BulkContactItem(book="contacts", name="bulk-b.vcf")]),
        principal=alice,
    )
    assert deleted["succeeded"] == 1
    assert ct.card(f"p:{alice_who.uid}", "bulk-b.vcf") is None


@pytest.mark.asyncio
async def test_csv_import_google_outlook_generic_and_formula_safe_export(isolated: Path):
    alice = _person("u-alice")
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"])

    # 1. Google Contacts CSV with UTF-8 BOM + ` ::: ` Labels stripping `* myContacts`
    google_csv = (
        "\ufeffName,Given Name,Family Name,Organization Name,Organization Title,"
        "E-mail 1 - Type,E-mail 1 - Value,Phone 1 - Type,Phone 1 - Value,"
        "Address 1 - Type,Address 1 - Street,Address 1 - City,Birthday,Labels,Notes\r\n"
        "Grace Hopper,Grace,Hopper,US Navy,Rear Admiral,"
        "Work,grace@example.org,Mobile,+1 555-0142,"
        "Work,1 Navy Way,Arlington,1906-12-09,* myContacts ::: * starred ::: Pioneers ::: Friends,COBOL\r\n"
    )
    g_res = await api.import_contacts_csv("contacts", api.ImportCsvRequest(csv=google_csv), principal=alice)
    assert g_res == {"imported": 1, "skipped": 0, "errors": 0, "format": "google", "truncated": False, "total_found": 1}

    # Re-importing same CSV deduplicates cleanly
    g_dup = await api.import_contacts_csv("contacts", api.ImportCsvRequest(csv=google_csv), principal=alice)
    assert g_dup == {"imported": 0, "skipped": 1, "errors": 0, "format": "google", "truncated": False, "total_found": 1}

    ov = await api.get_contacts_overview(principal=alice)
    grace = next(c for c in ov["contacts"] if c["fn"] == "Grace Hopper")
    assert grace["groups"] == ["Pioneers", "Friends"]
    assert grace["phones"][0] == {"type": "cell", "value": "+1 555-0142"}
    assert grace["addresses"][0]["city"] == "Arlington"

    # 2. Outlook CSV
    outlook_csv = (
        "First Name,Last Name,Company,Job Title,E-mail Address,Mobile Phone,Home Street,Home City,Categories\r\n"
        "Alan,Turing,Bletchley,Cryptanalyst,alan@example.org,+44 20 7946 0958,10 Park,London,Math;History\r\n"
    )
    o_res = await api.import_contacts_csv("contacts", api.ImportCsvRequest(csv=outlook_csv), principal=alice)
    assert o_res == {
        "imported": 1,
        "skipped": 0,
        "errors": 0,
        "format": "outlook",
        "truncated": False,
        "total_found": 1,
    }

    # 3. Generic CSV with MM/DD/YYYY birthday + formula-injection test contact
    generic_csv = (
        "Name,Email,Phone,Birthday,Notes\r\n"
        "=CMD|' /C calc'!A0,evil@example.org,+1 555-0199,05/12/1990,@SUM(1+1)\r\n"
        "+FormulaName,plus@example.org,+1+1,,\tTabFormula\r\n"
    )
    gen_res = await api.import_contacts_csv("contacts", api.ImportCsvRequest(csv=generic_csv), principal=alice)
    assert gen_res == {
        "imported": 2,
        "skipped": 0,
        "errors": 0,
        "format": "generic",
        "truncated": False,
        "total_found": 2,
    }

    # Export CSV: verify headers, nosniff, formula-injection prefixing, and valid +phone NOT prefixed
    exp = await api.export_contacts_csv("contacts", principal=alice)
    assert exp.media_type == "text/csv; charset=utf-8"
    assert exp.headers.get("x-content-type-options") == "nosniff"
    body = exp.body.decode("utf-8")
    assert "'=CMD|' /C calc'!A0" in body
    assert "'@SUM(1+1)" in body
    assert "'+FormulaName" in body
    assert "'+1+1" in body
    # Direct unit checks for leading control chars & minus formulas that CSV import strips on ingestion
    assert svc._safe_csv_cell("\tTabFormula") == "'\tTabFormula"
    assert svc._safe_csv_cell("\rCRFormula") == "'\rCRFormula"
    assert svc._safe_csv_cell("-2+3") == "'-2+3"
    assert svc._safe_csv_cell("-2+3", is_phone=True) == "'-2+3"
    assert svc._safe_csv_cell("+1 555-0100", is_phone=True) == "+1 555-0100"
    # Valid international phone number stays clean without leading apostrophe
    assert ",+1 555-0142," in body
    assert ",'+1 555-0142," not in body

    # Kid cannot import CSV into read-only household (403)
    with pytest.raises(HTTPException) as exc_k:
        await api.import_contacts_csv("household", api.ImportCsvRequest(csv=generic_csv), principal=kid)
    assert exc_k.value.status_code == 403


@pytest.mark.asyncio
async def test_favorites_lifecycle_group_management_and_overview_params(isolated: Path):
    alice = _person("u-alice")
    bob = _person("u-bob")
    kid = _person("u-kid", role="kid", scopes=["shares:read"])
    alice_who = cs.who_of(alice)
    kid_who = cs.who_of(kid)

    hh = await api.create_contact(
        "household",
        api.ContactWrite(fn="Pediatrician", groups=["Doctors"], birthday="1980-08-15"),
        principal=alice,
    )
    hh_name = hh["contact"]["name"]

    # Kid (with read-only scope!) CAN privately favorite a Household contact
    fav_kid = await api.set_contact_favorite("household", hh_name, api.FavoriteRequest(favorite=True), principal=kid)
    assert fav_kid["favorite"] is True

    # Kid sees favorite=True; Bob sees favorite=False (strict per-user isolation!)
    kid_ov = await api.get_contacts_overview(bday_days=366, principal=kid)
    assert kid_ov["carddav_user"] == "u-kid"
    assert kid_ov["contacts"][0]["favorite"] is True
    assert kid_ov["groups"] == [{"name": "Doctors", "count": 1, "editable_count": 0}]
    assert len(kid_ov["upcoming_birthdays"]) == 1

    bob_ov = await api.get_contacts_overview(principal=bob)
    assert bob_ov["contacts"][0]["favorite"] is False

    # Merge migrates star from secondary to primary for ALL users who starred secondary
    sec = await api.create_contact("household", api.ContactWrite(fn="Pediatrician 2"), principal=alice)
    sec_name = sec["contact"]["name"]
    await api.set_contact_favorite("household", sec_name, api.FavoriteRequest(favorite=True), principal=bob)
    await api.merge_duplicate_contacts(
        "household",
        api.MergeRequest(primary_name=hh_name, secondary_name=sec_name),
        principal=alice,
    )
    assert ct.is_favorite(cs.who_of(bob), "household", hh_name) is True
    assert ct.is_favorite(cs.who_of(bob), "household", sec_name) is False

    # forget(uid) wipes user's favorites on both personal and household
    ct.forget(kid_who.uid)
    assert ct.is_favorite(kid_who, "household", hh_name) is False

    # Group rename & delete losslessly update CATEGORIES and bump CardDAV journal
    raw_c = (
        "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:grp-1\r\nFN:Alice Friend\r\n"
        "CATEGORIES:Friends,Club\r\nX-KEEP:1\r\nEND:VCARD\r\n"
    )
    ct.put(alice_who, "contacts", "grp-1.vcf", raw_c.encode("utf-8"))
    tok_before = ct.sync_token()

    ren = await api.rename_contact_group(
        api.GroupRenameRequest(old_name="Friends", new_name="Close Friends"),
        principal=alice,
    )
    assert ren["updated"] == 1
    row_after = ct.card(f"p:{alice_who.uid}", "grp-1.vcf")
    assert row_after is not None and "X-KEEP:1" in row_after["text"] and "Close Friends" in row_after["text"]
    changed, _gone = ct.changes(f"p:{alice_who.uid}", tok_before) or ([], [])
    assert "grp-1.vcf" in changed

    del_g = await api.delete_contact_group(
        api.GroupDeleteRequest(name="Close Friends"),
        principal=alice,
    )
    assert del_g["updated"] == 1
    row_del = ct.card(f"p:{alice_who.uid}", "grp-1.vcf")
    assert row_del is not None and "Close Friends" not in row_del["text"] and "Club" in row_del["text"]

    # Kid gets 403 renaming group on explicit household book
    kid_w = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"])
    with pytest.raises(HTTPException) as exc_g:
        await api.rename_contact_group(
            api.GroupRenameRequest(old_name="Doctors", new_name="MDs", book="household"),
            principal=kid_w,
        )
    assert exc_g.value.status_code == 403


@pytest.mark.asyncio
async def test_edge_cases_csv_errors_caps_favorites_bulk_and_v4_photo(isolated: Path):
    import base64

    alice = _person("u-alice")
    who = cs.who_of(alice)

    # Leading-whitespace formula injection & newline-in-phone formula defense
    assert svc._safe_csv_cell(" =CMD|calc") == "' =CMD|calc"
    assert svc._safe_csv_cell("  @SUM(1,2)") == "'  @SUM(1,2)"
    assert svc._safe_csv_cell("  +1+1") == "'  +1+1"
    assert svc._safe_csv_cell("  -2+3") == "'  -2+3"
    assert svc._safe_csv_cell("+1\n=CMD|calc", is_phone=True) == "'+1\n=CMD|calc"
    assert svc._safe_csv_cell(" +1 555-0100", is_phone=True) == "' +1 555-0100"

    # CSV error (>128 KB cell triggers csv.Error -> clean 400, not 500)
    huge_cell_csv = "Name,Notes\r\nAlice," + ("A" * 140_000) + "\r\n"
    with pytest.raises(HTTPException) as exc_csv:
        await api.import_contacts_csv("contacts", api.ImportCsvRequest(csv=huge_cell_csv), principal=alice)
    assert exc_csv.value.status_code == 400

    # Empty CSV (whitespace only) & blank rows with trailing commas ignored cleanly
    empty_res = await api.import_contacts_csv("contacts", api.ImportCsvRequest(csv="   \r\n"), principal=alice)
    assert empty_res == {
        "imported": 0,
        "skipped": 0,
        "errors": 0,
        "format": "generic",
        "truncated": False,
        "total_found": 0,
    }

    trailing_csv = "Name,Email\r\n,,,\r\nAda,ada@example.org\r\n"
    tr_res = await api.import_contacts_csv("contacts", api.ImportCsvRequest(csv=trailing_csv), principal=alice)
    assert tr_res == {
        "imported": 1,
        "skipped": 0,
        "errors": 0,
        "format": "generic",
        "truncated": False,
        "total_found": 1,
    }

    # CSV >10 MB cap rejected with 413
    with pytest.raises(ct.Refused) as exc_big:
        svc.import_csv(who, "contacts", "Name\n" + ("x" * (svc.MAX_IMPORT_BYTES + 10)))
    assert exc_big.value.status == 413

    # CSV 500-card cap enforced cleanly
    lines_505 = ["Name,Email"] + [f"User {i},u{i}@example.org" for i in range(505)]
    cap_res = svc.import_csv(who, "contacts", "\r\n".join(lines_505))
    assert cap_res["imported"] == svc.MAX_IMPORT_CARDS
    assert cap_res["truncated"] is True
    assert cap_res["total_found"] == 505

    # Favorite toggle False + 404 on nonexistent card + 400 on traversal name
    created = await api.create_contact("contacts", api.ContactWrite(fn="Fav Target"), principal=alice)
    cname = created["contact"]["name"]
    await api.set_contact_favorite("contacts", cname, api.FavoriteRequest(favorite=True), principal=alice)
    assert ct.is_favorite(who, "contacts", cname) is True
    unfav = await api.set_contact_favorite("contacts", cname, api.FavoriteRequest(favorite=False), principal=alice)
    assert unfav["favorite"] is False
    assert ct.is_favorite(who, "contacts", cname) is False

    with pytest.raises(HTTPException) as exc_nf:
        await api.set_contact_favorite("contacts", "missing.vcf", api.FavoriteRequest(favorite=True), principal=alice)
    assert exc_nf.value.status_code == 404

    with pytest.raises(HTTPException) as exc_bad_nm:
        await api.set_contact_favorite("contacts", "../bad.vcf", api.FavoriteRequest(favorite=True), principal=alice)
    assert exc_bad_nm.value.status_code == 400

    # Bulk move_to_book same-book is a no-op skip; nonexistent cards skip cleanly; validation errors return 400
    same_mv = await api.bulk_contacts_action(
        api.BulkActionRequest(
            action="move_to_book",
            items=[api.BulkContactItem(book="contacts", name=cname)],
            target_book="contacts",
        ),
        principal=alice,
    )
    assert same_mv["skipped"] == 1 and same_mv["succeeded"] == 0

    miss_del = await api.bulk_contacts_action(
        api.BulkActionRequest(action="delete", items=[api.BulkContactItem(book="contacts", name="missing.vcf")]),
        principal=alice,
    )
    assert miss_del["skipped"] == 1 and miss_del["succeeded"] == 0

    for bad_bulk in (
        lambda: svc.bulk_action(who, "add_group", [{"book": "contacts", "name": cname}], group="   "),
        lambda: svc.bulk_action(who, "copy_to_book", [{"book": "contacts", "name": cname}], target_book=None),
        lambda: svc.bulk_action(who, "move_to_book", [{"book": "contacts", "name": cname}], target_book=None),
        lambda: svc.bulk_action(who, "unknown", [{"book": "contacts", "name": cname}]),
        lambda: svc.bulk_action(who, "delete", []),
        lambda: svc.export_selected_vcf(who, []),
    ):
        with pytest.raises(ct.Refused) as exc_b:
            bad_bulk()
        assert exc_b.value.status == 400

    # export_selected_vcf deduplicates repeated items
    exp_dup = await api.export_selected_contacts(
        api.ExportSelectedRequest(
            items=[
                api.BulkContactItem(book="contacts", name=cname),
                api.BulkContactItem(book="contacts", name=cname),
            ]
        ),
        principal=alice,
    )
    assert exp_dup["count"] == 1

    # vCard 4.0 PHOTO data URI boundary (b64 fits MAX_PHOTO alone, but data:image/jpeg;base64, prefix pushes over)
    from backend.services import vcard as vc

    v4_card = "BEGIN:VCARD\r\nVERSION:4.0\r\nUID:v4-bound\r\nFN:V4 Bound\r\nEND:VCARD\r\n"
    raw_near_cap = b"\xff\xd8\xff\xe0" + b"\x00" * ((vc.MAX_PHOTO * 3 // 4) - 8)
    b64_near_cap = base64.b64encode(raw_near_cap).decode("ascii")
    assert len(b64_near_cap) <= vc.MAX_PHOTO
    assert len(f"data:image/jpeg;base64,{b64_near_cap}") > vc.MAX_PHOTO
    with pytest.raises(vc.VCardError):
        svc.build_vcard_text(
            {"fn": "V4 Bound", "photo_action": "set", "photo_data_url": f"data:image/jpeg;base64,{b64_near_cap}"},
            existing_text=v4_card,
        )


@pytest.mark.asyncio
async def test_batch_b_contacts_phone_dedup_search_bday_raw_export(isolated: Path):
    alice = _person("u-alice")
    who = api._who_or_403(alice)

    # 1. DD/MM/YYYY unambiguous when A > 12, and day_first hint when ambiguous
    assert svc._normalize_bday("25/12/1990") == "1990-12-25"
    assert svc._normalize_bday("05/06/1990", day_first=True) == "1990-06-05"
    assert svc._normalize_bday("05/06/1990", day_first=False) == "1990-05-06"

    # 2. Phone merge deduplicates formatted vs unformatted numbers by last 10 digits
    c1 = await api.create_contact(
        "contacts",
        api.ContactWrite(fn="Sam Phone", phones=[api.TypedValue(type="cell", value="+1 (555) 123-4567")]),
        principal=alice,
    )
    c2 = await api.create_contact(
        "contacts",
        api.ContactWrite(fn="Sam Phone", phones=[api.TypedValue(type="home", value="5551234567")]),
        principal=alice,
    )
    merged = svc.merge_contacts(who, "contacts", c1["contact"]["name"], c2["contact"]["name"])
    assert len(merged["phones"]) == 1

    # 3. Unformatted digit query matches formatted phone number in filter_contacts
    hits = svc.list_contacts(who, book="contacts", query="5551234567")
    assert any(h["name"] == c1["contact"]["name"] for h in hits)

    # 4. Raw lossless single-contact export via /export-selected?raw=1 preserves UID
    raw_resp = await api.export_selected_contacts(
        api.ExportSelectedRequest(items=[api.BulkContactItem(book="contacts", name=c1["contact"]["name"])]),
        raw=True,
        principal=alice,
    )
    assert raw_resp.media_type == "text/vcard; charset=utf-8"
    assert "UID:" in raw_resp.body.decode("utf-8")
