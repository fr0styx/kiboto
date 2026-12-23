"""Tests for backend.services.papers_processor, backend.services.papers_store, and backend.api.papers."""

from __future__ import annotations

import datetime as dt
import io
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from fastapi import HTTPException
from PIL import Image
from starlette.requests import Request

from backend import config, helper_access
from backend.api import papers as api
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import papers_processor as proc
from backend.services import papers_store as store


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


def _make_pdf_bytes(num_pages: int = 1) -> bytes:
    doc = pdfium.PdfDocument.new()
    try:
        for _ in range(num_pages):
            doc.new_page(200, 300)
        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()
    finally:
        doc.close()


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=(40, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=(200, 120, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def _make_webp_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=(40, 200, 120)).save(buf, format="WEBP")
    return buf.getvalue()


def _multipart_request(
    filename: str,
    data: bytes,
    *,
    content_type: str = "application/octet-stream",
    scope: str = "personal",
    title: str = "",
) -> Request:
    boundary = "----KibotoPapersTestBoundary7MA4YWxkTrZu0gW"
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="scope"\r\n\r\n{scope}\r\n'.encode(),
        f'--{boundary}\r\nContent-Disposition: form-data; name="title"\r\n\r\n{title}\r\n'.encode(),
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode()
        + data
        + b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ]
    body = b"".join(parts)
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    req_scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/papers/upload",
        "headers": [(b"content-type", f"multipart/form-data; boundary={boundary}".encode("latin-1"))],
    }
    return Request(req_scope, receive)


def _raw_request(data: bytes, content_type: str = "text/plain") -> Request:
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": data, "more_body": False}

    req_scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/papers/upload",
        "headers": [(b"content-type", content_type.encode("latin-1"))],
    }
    return Request(req_scope, receive)


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    pool_root = tmp_path / "pool"
    share_dir = pool_root / "Documents"
    share_dir.mkdir(parents=True)
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "papers.db"))
    monkeypatch.setattr(store, "INBOX_DIR", str(tmp_path / "papers_inbox"))
    monkeypatch.setattr(store, "FILED_FALLBACK_DIR", str(tmp_path / "papers_filed"))
    monkeypatch.setattr(config, "POOL_PATH", str(pool_root))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(pool_root)])
    return tmp_path


def test_helper_access_blocks_papers():
    assert "/api/papers" in helper_access.NEVER


def test_processor_validation_and_heuristics():
    assert proc.validate_upload("bill.txt", b"hello") == (".txt", "text/plain; charset=utf-8")
    assert proc.validate_upload("scan.png", _make_png_bytes()) == (".png", "image/png")
    assert proc.validate_upload("photo.jpg", _make_jpg_bytes()) == (".jpg", "image/jpeg")
    assert proc.validate_upload("pic.webp", _make_webp_bytes()) == (".webp", "image/webp")
    assert proc.validate_upload("doc.pdf", _make_pdf_bytes(1)) == (".pdf", "application/pdf")

    with pytest.raises(ValueError, match="Missing"):
        proc.validate_upload("", b"x")
    with pytest.raises(ValueError, match="empty"):
        proc.validate_upload("a.txt", b"")
    with pytest.raises(ValueError, match="Unsupported"):
        proc.validate_upload("bad.exe", b"MZ")
    with pytest.raises(ValueError, match="valid PDF"):
        proc.validate_upload("fake.pdf", b"not a pdf")
    with pytest.raises(ValueError, match="valid PNG"):
        proc.validate_upload("fake.png", b"not a png")
    with pytest.raises(ValueError, match="valid JPEG"):
        proc.validate_upload("fake.jpg", b"not a jpg")
    with pytest.raises(ValueError, match="valid WebP"):
        proc.validate_upload("fake.webp", b"not a webp")
    with pytest.raises(ValueError, match="binary"):
        proc.validate_upload("bin.txt", b"abc\x00def")
    with pytest.raises(ValueError, match="25 MB"):
        proc.validate_upload("big.txt", b"a" * (proc.MAX_UPLOAD_BYTES + 1))

    sample_text = (
        "Annual Home Insurance Policy\n"
        "From: Harbor Mutual Insurance Co.\n"
        "Issued: 2026-03-14\n"
        "Valid until: 2027-03-14\n"
        "Total Due: $1,245.50\n"
        "Policy number HM-88412 coverage summary and deductible schedule."
    )
    meta = proc.extract_metadata(sample_text, "home_policy.txt", ".txt")
    assert meta["category"] == "Insurance"
    assert meta["sender"] == "Harbor Mutual Insurance Co"
    assert meta["doc_date"] == "2026-03-14"
    assert meta["expiry_date"] == "2027-03-14"
    assert meta["amount"] == 1245.50
    assert meta["currency"] == "USD"
    assert meta["confidence"] >= 0.85
    assert meta["suggested_path"] == "Papers/2026/Insurance/home-policy.txt"
    assert "insurance" in meta["tags"]
    assert "expiring" in meta["tags"]

    eu_text = (
        "Northgrid Electric Utility GmbH\nInvoice date: 15 Jan 2026\nSumme: € 1.234,56\nMonthly electricity kWh bill."
    )
    meta_eu = proc.extract_metadata(eu_text, "strom.txt", ".txt")
    assert meta_eu["category"] == "Utilities"
    assert "Northgrid" in meta_eu["sender"]
    assert meta_eu["doc_date"] == "2026-01-15"
    assert meta_eu["amount"] == 1234.56
    assert meta_eu["currency"] == "EUR"

    us_text = "Clinic Invoice\nDate: March 5, 2026\nPaid EUR 49.99 at downtown medical clinic."
    meta_us = proc.extract_metadata(us_text, "clinic.txt", ".txt")
    assert meta_us["doc_date"] == "2026-03-05"
    assert meta_us["amount"] == 49.99
    assert meta_us["currency"] == "EUR"

    dmy_text = "Receipt 14.02.2026\nSubtotal 02/15/2026"
    meta_dmy = proc.extract_metadata(dmy_text, "2026-02-14_receipt.txt", ".txt")
    assert meta_dmy["doc_date"] == "2026-02-14"

    assert proc.sanitize_segment("../../etc/passwd") == "etcpasswd"
    assert proc.sanitize_segment("...") == "General"
    assert proc.sanitize_filename("../../../weird file?.pdf") == "weird-file.pdf"
    assert proc.parse_page_spec("1-2,4", 5) == [0, 1, 3]
    with pytest.raises(ValueError):
        proc.parse_page_spec("", 3)
    with pytest.raises(ValueError):
        proc.parse_page_spec("1-5", 3)
    with pytest.raises(ValueError):
        proc.parse_page_spec("abc", 3)
    with pytest.raises(ValueError):
        proc.parse_page_spec("1-x", 3)
    with pytest.raises(ValueError):
        proc.parse_page_spec("1", 0)
    with pytest.raises(ValueError):
        proc.parse_page_spec("9", 3)


@pytest.mark.asyncio
async def test_access_control_isolation_guest_kid_admin(isolated: Path):
    alice = _person("u-alice")
    bob = _person("u-bob")
    admin = _person("u-admin", role="admin", scopes=["*"])
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"])
    guest = _person("u-guest", role="guest", scopes=["shares:read"])

    with pytest.raises(HTTPException) as exc_g:
        await api.list_papers(principal=guest)
    assert exc_g.value.status_code == 403

    for flag in ("is_api_token", "is_stream_ticket", "is_console_ticket", "is_system"):
        non_person = _person("u-alice", **{flag: True})
        with pytest.raises(ApiError) as exc_np:
            await api.list_papers(principal=non_person)
        assert exc_np.value.status_code == 403

    # Alice uploads a personal paper via multipart -> neither Bob nor Admin nor Kid can access it
    up_priv = await api.upload_paper(
        request=_multipart_request(
            "alice_tax.txt",
            b"IRS Tax Return 2026\nFrom: Tax Agency\nTotal: $500.00",
            content_type="text/plain",
            scope="personal",
            title="Alice 2026 Tax",
        ),
        principal=alice,
    )
    priv_id = up_priv["paper"]["id"]
    assert up_priv["auto_filed"] is False

    for other in (bob, admin, kid):
        listed = await api.list_papers(scope="all", principal=other)
        assert all(p["id"] != priv_id for p in listed["items"])
        with pytest.raises(HTTPException) as exc_nf:
            await api.get_paper(priv_id, principal=other)
        assert exc_nf.value.status_code == 404
        with pytest.raises(HTTPException) as exc_dl:
            await api.download_paper(priv_id, principal=other)
        assert exc_dl.value.status_code == 404

    # Alice uploads a household paper -> Kid can read & download, but CANNOT edit, file, rotate, split, or delete
    up_hh = await api.upload_paper(
        request=_multipart_request(
            "water_bill.pdf",
            _make_pdf_bytes(2),
            content_type="application/pdf",
            scope="household",
            title="Household Water Bill",
        ),
        principal=alice,
    )
    hh_id = up_hh["paper"]["id"]

    kid_list = await api.list_papers(scope="household", principal=kid)
    assert any(p["id"] == hh_id and p["can_edit"] is False for p in kid_list["items"])
    kid_got = await api.get_paper(hh_id, principal=kid)
    assert kid_got["paper"]["id"] == hh_id
    kid_dl = await api.download_paper(hh_id, inline=True, principal=kid)
    assert kid_dl.headers["x-content-type-options"] == "nosniff"
    assert "inline" in kid_dl.headers["content-disposition"]
    assert kid_dl.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'self'; object-src 'self'"

    with pytest.raises(HTTPException) as exc_kid_up:
        await api.upload_paper(
            request=_multipart_request("x.txt", b"hello", scope="household"),
            principal=kid,
        )
    assert exc_kid_up.value.status_code == 403

    with pytest.raises(HTTPException) as exc_kid_ed:
        await api.update_paper(hh_id, api.PaperMetadataUpdate(title="Edited"), principal=kid)
    assert exc_kid_ed.value.status_code == 403

    with pytest.raises(HTTPException) as exc_kid_file:
        await api.file_paper(hh_id, None, principal=kid)
    assert exc_kid_file.value.status_code == 403

    with pytest.raises(HTTPException) as exc_kid_rot:
        await api.rotate_paper(hh_id, api.PaperRotateRequest(angle=90), principal=kid)
    assert exc_kid_rot.value.status_code == 403

    with pytest.raises(HTTPException) as exc_kid_spl:
        await api.split_paper(hh_id, api.PaperSplitRequest(pages="1"), principal=kid)
    assert exc_kid_spl.value.status_code == 403

    with pytest.raises(HTTPException) as exc_kid_del:
        await api.delete_paper(hh_id, principal=kid)
    assert exc_kid_del.value.status_code == 403

    with pytest.raises(HTTPException) as exc_kid_set:
        await api.put_papers_settings(api.PaperSettingsUpdate(default_scope="household"), principal=kid)
    assert exc_kid_set.value.status_code == 403


@pytest.mark.asyncio
async def test_upload_file_share_path_traversal_autofile_expiring_fts5(isolated: Path):
    alice = _person("u-alice", role="admin", scopes=["*"])
    pool_root = isolated / "pool"
    share_root = pool_root / "Documents"

    st0 = await api.get_papers_settings(principal=alice)
    assert st0["auto_file_enabled"] is False
    assert st0["pdf_tools_available"] is True

    # Pool root itself is refused by refuse_system_folder; a real share subfolder inside pool is accepted
    with pytest.raises(HTTPException) as exc_pool:
        await api.put_papers_settings(api.PaperSettingsUpdate(share_root=str(pool_root)), principal=alice)
    assert exc_pool.value.status_code == 403
    await api.put_papers_settings(api.PaperSettingsUpdate(share_root=str(share_root)), principal=alice)

    # Upload an image via multipart (low confidence -> stays in inbox)
    img_res = await api.upload_paper(
        request=_multipart_request(
            "receipt_scan.png",
            _make_png_bytes(),
            content_type="image/png",
            scope="personal",
            title="Hardware Receipt Scan",
        ),
        principal=alice,
    )
    img_id = img_res["paper"]["id"]
    assert img_res["paper"]["status"] == "inbox"

    # 1-click Accept & File with attempted path traversal in category -> safely contained inside share_root!
    soon = (dt.date.today() + dt.timedelta(days=20)).isoformat()
    filed_res = await api.file_paper(
        img_id,
        api.PaperMetadataUpdate(
            title="Bosch Drill Warranty",
            sender="Tool Depot",
            doc_date="2026-04-10",
            amount=189.95,
            currency="USD",
            category="../../etc/Warranty",
            expiry_date=soon,
            tags=["warranty", "tools"],
            notes="Keep receipt for 2-year replacement",
        ),
        principal=alice,
    )
    filed = filed_res["paper"]
    assert filed["status"] == "filed"
    assert filed["display_path"].startswith("Papers/2026/etcWarranty/")
    assert (share_root / filed["display_path"]).is_file()
    assert filed["days_until_expiry"] == 20

    # Identical bytes rejected with 409 unless allow_duplicate=True
    with pytest.raises(ApiError) as exc_dup:
        await api.upload_paper(
            request=_multipart_request(
                "receipt_scan.png", _make_png_bytes(), content_type="image/png", title="Second Scan"
            ),
            principal=alice,
        )
    assert exc_dup.value.status_code == 409
    assert exc_dup.value.body_extra and len(exc_dup.value.body_extra["duplicates"]) == 1

    # Duplicate filename collision gets numbered cleanly when explicitly allowed
    dup_res = await api.upload_paper(
        request=_multipart_request(
            "receipt_scan.png", _make_png_bytes(), content_type="image/png", title="Second Scan"
        ),
        allow_duplicate=True,
        principal=alice,
    )
    dup_filed = await api.file_paper(
        dup_res["paper"]["id"],
        api.PaperMetadataUpdate(doc_date="2026-04-10", category="etcWarranty"),
        principal=alice,
    )
    assert dup_filed["paper"]["display_path"].endswith("-1.png")
    assert (share_root / dup_filed["paper"]["display_path"]).is_file()

    # Enable auto-file high-confidence toggle
    st1 = await api.put_papers_settings(
        api.PaperSettingsUpdate(auto_file_enabled=True, auto_file_threshold=0.85, share_root=str(share_root)),
        principal=alice,
    )
    assert st1["auto_file_enabled"] is True

    # Reject share_root outside allowed browse roots
    with pytest.raises(HTTPException) as exc_bad_root:
        await api.put_papers_settings(api.PaperSettingsUpdate(share_root="/etc"), principal=alice)
    assert exc_bad_root.value.status_code == 400

    # Upload rich high-confidence document via raw body -> auto-files immediately!
    rich_txt = (
        b"Annual Electricity Statement\n"
        b"From: Riverbend Electric Utility\n"
        b"Date: 2026-05-01\n"
        b"Total Due: $142.30\n"
        b"Monthly electricity utility kWh consumption summary."
    )
    auto_res = await api.upload_paper(
        request=_raw_request(rich_txt, "text/plain"),
        filename="riverbend_may.txt",
        scope="personal",
        title="",
        principal=alice,
    )
    assert auto_res["auto_filed"] is True
    assert auto_res["paper"]["status"] == "filed"
    assert auto_res["paper"]["category"] == "Utilities"
    assert (share_root / auto_res["paper"]["display_path"]).is_file()

    # Low-confidence upload while auto-file is on stays in inbox
    low_res = await api.upload_paper(
        request=_raw_request(b"short note", "text/plain"),
        filename="note.txt",
        scope="personal",
        title="Quick Note",
        principal=alice,
    )
    assert low_res["auto_filed"] is False
    assert low_res["paper"]["status"] == "inbox"

    # Views: inbox, filed, expiring, FTS5 search
    inbox_view = await api.list_papers(view="inbox", principal=alice)
    assert inbox_view["counts"]["inbox"] == 1
    assert inbox_view["counts"]["filed"] == 3
    assert inbox_view["counts"]["expiring"] == 1
    assert len(inbox_view["items"]) == 1

    exp_view = await api.list_papers(view="expiring", expiring_days=90, principal=alice)
    assert len(exp_view["items"]) == 1
    assert exp_view["items"][0]["id"] == img_id

    fts_hit = await api.list_papers(view="all", q="Riverbend kWh", principal=alice)
    assert len(fts_hit["items"]) == 1
    assert fts_hit["items"][0]["id"] == auto_res["paper"]["id"]

    # Punctuation in FTS5 search must not fail
    fts_punct = await api.list_papers(view="all", q="Bosch-Drill (2-year)!!!", principal=alice)
    assert len(fts_punct["items"]) == 1
    assert fts_punct["items"][0]["id"] == img_id

    cat_view = await api.list_papers(view="filed", category="Utilities", principal=alice)
    assert len(cat_view["items"]) == 1

    with pytest.raises(HTTPException) as exc_dt:
        await api.update_paper(img_id, api.PaperMetadataUpdate(doc_date="not-a-date"), principal=alice)
    assert exc_dt.value.status_code == 400

    with pytest.raises(HTTPException) as exc_bad_cal:
        await api.update_paper(img_id, api.PaperMetadataUpdate(expiry_date="2026-02-30"), principal=alice)
    assert exc_bad_cal.value.status_code == 400

    filed_disk_path = share_root / auto_res["paper"]["display_path"]
    assert filed_disk_path.is_file()
    del_res = await api.delete_paper(auto_res["paper"]["id"], principal=alice)
    assert del_res == {"status": "ok"}
    assert not filed_disk_path.exists()


@pytest.mark.asyncio
async def test_pdf_rotate_merge_split_and_fallback(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice")

    up1 = await api.upload_paper(
        request=_multipart_request("doc_a.pdf", _make_pdf_bytes(2), content_type="application/pdf", title="Part A"),
        principal=alice,
    )
    up2 = await api.upload_paper(
        request=_multipart_request("doc_b.pdf", _make_pdf_bytes(3), content_type="application/pdf", title="Part B"),
        principal=alice,
    )
    id1, id2 = up1["paper"]["id"], up2["paper"]["id"]
    assert up1["paper"]["page_count"] == 2
    assert up2["paper"]["page_count"] == 3

    # Rotate 90 degrees clockwise and verify actual PDF page rotation
    rot = await api.rotate_paper(id1, api.PaperRotateRequest(angle=90), principal=alice)
    assert rot["paper"]["page_count"] == 2
    dl1 = await api.download_paper(id1, principal=alice)
    pdf_after = pdfium.PdfDocument(dl1.path)
    try:
        assert pdf_after[0].get_rotation() == 90
        assert pdf_after[1].get_rotation() == 90
    finally:
        pdf_after.close()

    # Merge two PDFs -> 5-page PDF in inbox
    merged = await api.merge_papers(
        api.PaperMergeRequest(paper_ids=[id1, id2], title="Combined Packet", scope="personal"),
        principal=alice,
    )
    merged_id = merged["paper"]["id"]
    assert merged["paper"]["page_count"] == 5
    assert merged["paper"]["title"] == "Combined Packet"

    # Split pages "2-4" -> 3-page PDF in inbox
    split_res = await api.split_paper(
        merged_id,
        api.PaperSplitRequest(pages="2-4", title="Extracted Pages"),
        principal=alice,
    )
    assert split_res["paper"]["page_count"] == 3
    assert split_res["paper"]["title"] == "Extracted Pages"

    with pytest.raises(HTTPException) as exc_bad_rng:
        await api.split_paper(merged_id, api.PaperSplitRequest(pages="1-99"), principal=alice)
    assert exc_bad_rng.value.status_code == 400

    # Non-PDF cannot be rotated, split, or merged
    txt_up = await api.upload_paper(
        request=_raw_request(b"just text", "text/plain"),
        filename="plain.txt",
        title="Plain",
        principal=alice,
    )
    txt_id = txt_up["paper"]["id"]
    with pytest.raises(HTTPException) as exc_rot_txt:
        await api.rotate_paper(txt_id, api.PaperRotateRequest(angle=90), principal=alice)
    assert exc_rot_txt.value.status_code == 400
    with pytest.raises(HTTPException) as exc_spl_txt:
        await api.split_paper(txt_id, api.PaperSplitRequest(pages="1"), principal=alice)
    assert exc_spl_txt.value.status_code == 400
    with pytest.raises(HTTPException) as exc_mrg_txt:
        await api.merge_papers(api.PaperMergeRequest(paper_ids=[id1, txt_id], title="Bad"), principal=alice)
    assert exc_mrg_txt.value.status_code == 400

    # Graceful 501 when PDF tools are unavailable
    def _unavail(*_a, **_kw):
        raise proc.PdfToolsUnavailable("PDF tools unavailable")

    monkeypatch.setattr(proc, "rotate_pdf", _unavail)
    with pytest.raises(HTTPException) as exc_501:
        await api.rotate_paper(id1, api.PaperRotateRequest(angle=180), principal=alice)
    assert exc_501.value.status_code == 501


@pytest.mark.asyncio
async def test_fallback_when_no_share_root_mounted_and_oversized_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "papers.db"))
    monkeypatch.setattr(store, "INBOX_DIR", str(tmp_path / "papers_inbox"))
    monkeypatch.setattr(store, "FILED_FALLBACK_DIR", str(tmp_path / "papers_filed"))
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "nonexistent_pool"))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(tmp_path / "nonexistent_pool")])

    alice = _person("u-alice")
    up = await api.upload_paper(
        request=_raw_request(b"IRS 1040 Tax Return\n2026-04-15", "text/plain"),
        filename="tax_form.txt",
        scope="personal",
        title="Tax 2026",
        principal=alice,
    )
    filed = await api.file_paper(up["paper"]["id"], None, principal=alice)
    assert filed["paper"]["status"] == "filed"
    assert (tmp_path / "papers_filed" / filed["paper"]["display_path"]).is_file()

    # Oversized upload returns 413
    monkeypatch.setattr(proc, "MAX_UPLOAD_BYTES", 16)
    with pytest.raises(HTTPException) as exc_413:
        await api.upload_paper(
            request=_raw_request(b"01234567890123456789", "text/plain"),
            filename="big.txt",
            principal=alice,
        )
    assert exc_413.value.status_code == 413


@pytest.mark.asyncio
async def test_edge_cases_and_error_branches(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    import sys

    from backend.services.calendar_store import Who

    alice = _person("u-alice")
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"])
    guest_who = Who("u-guest", "guest", False)

    # Direct store permission & helper edge cases
    assert store.can_read_paper(guest_who, "u-alice", "personal") is False
    assert store.can_write_scope(guest_who, "personal") is False
    assert store.can_write_paper(guest_who, "u-alice", "personal") is False
    assert store._parse_tags("tax, invoice, tax") == ["tax", "invoice"]
    assert store._parse_tags(12345) == []
    assert len(store._parse_tags([f"t{i}" for i in range(25)])) == 20
    assert store._days_until("not-a-date") is None

    for fn in (
        lambda: store.get_settings(guest_who),
        lambda: store.update_settings(guest_who, auto_file_enabled=True),
        lambda: store.list_papers(guest_who),
        lambda: store.get_paper(guest_who, "missing"),
        lambda: store.get_download_info(guest_who, "missing"),
        lambda: store.update_paper(guest_who, "missing", {"title": "x"}),
        lambda: store.file_paper(guest_who, "missing"),
        lambda: store.delete_paper(guest_who, "missing"),
        lambda: store.rotate_paper(guest_who, "missing", 90),
        lambda: store.split_paper(guest_who, "missing", "1"),
    ):
        with pytest.raises(store.PapersError) as exc:
            fn()
        assert exc.value.status == 403

    alice_who = Who("u-alice", "adult", False)
    with pytest.raises(store.PapersError) as exc_th:
        store.update_settings(alice_who, auto_file_threshold=0.1)
    assert exc_th.value.status == 400
    with pytest.raises(store.PapersError) as exc_sc:
        store.update_settings(alice_who, default_scope="bogus")
    assert exc_sc.value.status == 400
    with pytest.raises(store.PapersError) as exc_vw:
        store.list_papers(alice_who, view="bogus")
    assert exc_vw.value.status == 400
    with pytest.raises(store.PapersError) as exc_sf:
        store.list_papers(alice_who, scope="bogus")
    assert exc_sf.value.status == 400

    # Processor helper edge cases
    assert proc.sanitize_filename("...", ".exe") == "document.pdf"
    assert proc._normalize_date(1800, 1, 1) is None
    assert proc._parse_money_str("") is None
    assert proc._parse_money_str("abc") is None
    assert proc._parse_money_str("999999999.99") is None
    assert proc._parse_money_str("12,50") == 12.50
    many_tags_meta = proc.extract_metadata(
        "invoice receipt statement policy warranty contract lease passport tax medical utility insurance",
        "2026-07-04_bundle.txt",
        ".txt",
    )
    assert many_tags_meta["doc_date"] == "2026-07-04"
    assert len(many_tags_meta["tags"]) == 6
    assert proc.parse_page_spec("1,,2", 3) == [0, 1]
    with pytest.raises(ValueError):
        proc.parse_page_spec(",,,", 3)
    with pytest.raises(ValueError):
        proc.rotate_pdf("dummy.pdf", 45)
    with pytest.raises(ValueError):
        proc.merge_pdfs(["one.pdf"], "out.pdf")

    # Corrupt/missing file extraction graceful fallbacks
    missing_txt = str(isolated / "does_not_exist.txt")
    assert proc.extract_text_and_pages(missing_txt, ".txt") == ("", 1)
    bad_img = isolated / "bad.png"
    bad_img.write_bytes(b"not an image")
    assert proc.extract_text_and_pages(str(bad_img), ".png") == ("", 1)
    bad_pdf = isolated / "bad.pdf"
    bad_pdf.write_bytes(b"%PDF-1.4\ncorrupt")
    assert proc.pdf_page_count(str(bad_pdf)) == 0
    assert proc.extract_text_and_pages(str(bad_pdf), ".pdf") == ("", 0)

    # Upload + update validation branches + personal scope listing + punctuation-only search
    up = await api.upload_paper(
        request=_multipart_request("doc1.pdf", _make_pdf_bytes(2), content_type="application/pdf", title="My Doc"),
        principal=alice,
    )
    pid = up["paper"]["id"]

    pers_list = await api.list_papers(scope="personal", q="!!!", principal=alice)
    assert len(pers_list["items"]) == 1

    # Valid update: clear amount, switch to household, set tags/notes
    upd = await api.update_paper(
        pid,
        api.PaperMetadataUpdate(amount=None, scope="household", tags=["family"], notes="Shared doc"),
        principal=alice,
    )
    assert upd["paper"]["scope"] == "household"
    assert upd["paper"]["amount"] is None

    # Kid cannot move their own personal paper into household
    kid_up = await api.upload_paper(
        request=_raw_request(b"kid homework", "text/plain"),
        filename="hw.txt",
        scope="personal",
        principal=kid,
    )
    with pytest.raises(HTTPException) as exc_mv:
        await api.update_paper(kid_up["paper"]["id"], api.PaperMetadataUpdate(scope="household"), principal=kid)
    assert exc_mv.value.status_code == 403

    # Empty title & negative/bad amount rejected
    with pytest.raises(store.PapersError) as exc_et:
        store.update_paper(alice_who, pid, {"title": "   "})
    assert exc_et.value.status == 400
    with pytest.raises(store.PapersError) as exc_na:
        store.update_paper(alice_who, pid, {"amount": -5})
    assert exc_na.value.status == 400
    with pytest.raises(store.PapersError) as exc_ba:
        store.update_paper(alice_who, pid, {"amount": "abc"})
    assert exc_ba.value.status == 400
    with pytest.raises(store.PapersError) as exc_bs:
        store.update_paper(alice_who, pid, {"scope": "bogus"})
    assert exc_bs.value.status == 400

    # Merge errors: <2 IDs, missing ID, kid in household
    with pytest.raises(store.PapersError) as exc_m1:
        store.merge_papers(alice_who, [pid], "One")
    assert exc_m1.value.status == 400
    with pytest.raises(store.PapersError) as exc_m2:
        store.merge_papers(alice_who, [pid, "nonexistent"], "Missing")
    assert exc_m2.value.status == 404
    with pytest.raises(HTTPException) as exc_mk:
        await api.merge_papers(
            api.PaperMergeRequest(paper_ids=[pid, pid], title="Kid", scope="household"), principal=kid
        )
    assert exc_mk.value.status_code == 403

    # Missing file on disk -> 404 on download/file/rotate
    dl = await api.download_paper(pid, principal=alice)
    Path(dl.path).unlink()
    with pytest.raises(HTTPException) as exc_miss:
        await api.download_paper(pid, principal=alice)
    assert exc_miss.value.status_code == 404

    # Simulate pypdfium2 absent -> pdf_tools_available False, 501 on rotate/merge/split
    up_ok = await api.upload_paper(
        request=_multipart_request("ok.pdf", _make_pdf_bytes(2), content_type="application/pdf"),
        principal=alice,
    )
    ok_id = up_ok["paper"]["id"]
    monkeypatch.setitem(sys.modules, "pypdfium2", None)
    assert proc.pdf_tools_available() is False
    assert proc.pdf_page_count(str(bad_pdf)) == 0
    with pytest.raises(HTTPException) as exc_m501:
        await api.merge_papers(api.PaperMergeRequest(paper_ids=[ok_id, ok_id], title="M"), principal=alice)
    assert exc_m501.value.status_code == 501
    with pytest.raises(HTTPException) as exc_s501:
        await api.split_paper(ok_id, api.PaperSplitRequest(pages="1"), principal=alice)
    assert exc_s501.value.status_code == 501

    # Invalid multipart body & invalid scope query
    bad_req = _raw_request(b"not multipart", "multipart/form-data; boundary=none")
    with pytest.raises(HTTPException) as exc_mp:
        await api.upload_paper(request=bad_req, principal=alice)
    assert exc_mp.value.status_code in (400, 422)


@pytest.mark.asyncio
async def test_security_acls_symlinks_corrupt_pdf_and_household_ownership(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
):
    from fastapi import HTTPException as FastHTTPException

    from backend.services import path_access

    alice = _person("u-alice")
    bob = _person("u-bob")
    admin = _person("u-admin", role="admin", scopes=["*"])
    share_root = isolated / "pool" / "Documents"

    # 1. Non-admin without share ACL cannot set share_root (403) and falls back cleanly to DATA_DIR/papers_filed
    with pytest.raises(HTTPException) as exc_acl:
        await api.put_papers_settings(api.PaperSettingsUpdate(share_root=str(share_root)), principal=alice)
    assert exc_acl.value.status_code == 403

    up_fb = await api.upload_paper(
        request=_raw_request(b"Receipt fallback test", "text/plain"),
        filename="fb.txt",
        scope="personal",
        principal=alice,
    )
    filed_fb = await api.file_paper(up_fb["paper"]["id"], None, principal=alice)
    assert (isolated / "papers_filed" / filed_fb["paper"]["display_path"]).is_file()
    assert not (share_root / filed_fb["paper"]["display_path"]).exists()

    # 2. System folder & encrypted mount refused on share_root
    def _refuse_sys(pth: str) -> None:
        if "appdata" in pth:
            raise FastHTTPException(status_code=403, detail="System folder refused")

    def _refuse_enc(pth: str) -> None:
        if "encrypted" in pth:
            raise FastHTTPException(status_code=400, detail="Encrypted mount refused")

    sys_dir = share_root / "appdata"
    enc_dir = share_root / "encrypted"
    sys_dir.mkdir()
    enc_dir.mkdir()
    monkeypatch.setattr(path_access, "refuse_system_folder", _refuse_sys)
    monkeypatch.setattr(path_access, "refuse_encrypted_mount", _refuse_enc)

    with pytest.raises(HTTPException) as exc_sys:
        await api.put_papers_settings(api.PaperSettingsUpdate(share_root=str(sys_dir)), principal=admin)
    assert exc_sys.value.status_code == 403

    with pytest.raises(HTTPException) as exc_enc:
        await api.put_papers_settings(api.PaperSettingsUpdate(share_root=str(enc_dir)), principal=admin)
    assert exc_enc.value.status_code == 400

    # 3. Symlinked stored_path rejected in download, rotate, split, merge, and delete (never unlinked!)
    pdf_a = await api.upload_paper(
        request=_multipart_request("a.pdf", _make_pdf_bytes(2), content_type="application/pdf"),
        principal=admin,
    )
    pdf_b = await api.upload_paper(
        request=_multipart_request("b.pdf", _make_pdf_bytes(1), content_type="application/pdf"),
        principal=admin,
    )
    a_id, b_id = pdf_a["paper"]["id"], pdf_b["paper"]["id"]
    dl_a = await api.download_paper(a_id, principal=admin)
    assert "content-security-policy" not in dl_a.headers
    real_a = Path(dl_a.path)
    secret_target = isolated / "secret_outside.txt"
    secret_target.write_text("do not touch")
    real_a.unlink()
    real_a.symlink_to(secret_target)

    for call in (
        api.download_paper(a_id, principal=admin),
        api.rotate_paper(a_id, api.PaperRotateRequest(angle=90), principal=admin),
        api.split_paper(a_id, api.PaperSplitRequest(pages="1"), principal=admin),
        api.merge_papers(api.PaperMergeRequest(paper_ids=[a_id, b_id], title="Bad"), principal=admin),
        api.file_paper(a_id, None, principal=admin),
        api.delete_paper(a_id, principal=admin),
    ):
        with pytest.raises(HTTPException) as exc_sym:
            await call
        assert exc_sym.value.status_code == 400
    assert secret_target.is_file()
    assert real_a.is_symlink()

    # 4. Corrupt PDF returns clean HTTP 400 (not 500) on rotate, split, and merge
    corrupt_up = await api.upload_paper(
        request=_multipart_request("broken.pdf", b"%PDF-1.4\ncorrupt-payload", content_type="application/pdf"),
        principal=admin,
    )
    corrupt_id = corrupt_up["paper"]["id"]
    with pytest.raises(HTTPException) as exc_c_rot:
        await api.rotate_paper(corrupt_id, api.PaperRotateRequest(angle=90), principal=admin)
    assert exc_c_rot.value.status_code == 400
    with pytest.raises(HTTPException) as exc_c_spl:
        await api.split_paper(corrupt_id, api.PaperSplitRequest(pages="1"), principal=admin)
    assert exc_c_spl.value.status_code == 400
    with pytest.raises(HTTPException) as exc_c_mrg:
        await api.merge_papers(api.PaperMergeRequest(paper_ids=[corrupt_id, b_id], title="Corrupt"), principal=admin)
    assert exc_c_mrg.value.status_code == 400

    # 5. Another adult cannot privatize someone else's Household paper (403); owner can
    hh_up = await api.upload_paper(
        request=_raw_request(b"Shared electricity bill", "text/plain"),
        filename="shared.txt",
        scope="household",
        principal=alice,
    )
    hh_id = hh_up["paper"]["id"]
    with pytest.raises(HTTPException) as exc_steal:
        await api.update_paper(hh_id, api.PaperMetadataUpdate(scope="personal"), principal=bob)
    assert exc_steal.value.status_code == 403
    moved = await api.update_paper(hh_id, api.PaperMetadataUpdate(scope="personal"), principal=alice)
    assert moved["paper"]["scope"] == "personal"

    # 6. Derived PDF quota failure cleans up file on disk
    monkeypatch.setattr(store, "MAX_PAPERS_PER_USER", 1)
    before_files = set(Path(store.INBOX_DIR).iterdir())
    with pytest.raises(HTTPException) as exc_q:
        await api.split_paper(b_id, api.PaperSplitRequest(pages="1"), principal=admin)
    assert exc_q.value.status_code == 507
    assert set(Path(store.INBOX_DIR).iterdir()) == before_files


async def test_schema_migration_and_file_permissions(isolated: Path):
    import os
    import sqlite3
    import stat

    conn = sqlite3.connect(store.DB_PATH)
    conn.executescript(
        """
        CREATE TABLE papers (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, scope TEXT NOT NULL, status TEXT NOT NULL,
            title TEXT NOT NULL, original_filename TEXT NOT NULL, stored_path TEXT NOT NULL,
            display_path TEXT NOT NULL, mime_type TEXT NOT NULL, size_bytes INTEGER NOT NULL,
            page_count INTEGER NOT NULL DEFAULT 0, sender TEXT NOT NULL DEFAULT '',
            doc_date TEXT NOT NULL DEFAULT '', amount REAL, currency TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT 'General', expiry_date TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '[]', ocr_text TEXT NOT NULL DEFAULT '',
            confidence REAL NOT NULL DEFAULT 0.0, suggested_path TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL, filed_at REAL
        );
        CREATE VIRTUAL TABLE papers_fts USING fts5(paper_id UNINDEXED, title, sender, category, tags, notes, ocr_text);
        CREATE TABLE papers_settings (
            user_id TEXT PRIMARY KEY, auto_file_enabled INTEGER NOT NULL DEFAULT 0,
            auto_file_threshold REAL NOT NULL DEFAULT 0.85, default_scope TEXT NOT NULL DEFAULT 'personal',
            share_root TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL
        );
        INSERT INTO papers (
            id, owner_id, scope, status, title, original_filename, stored_path, display_path,
            mime_type, size_bytes, created_at, updated_at
        ) VALUES (
            'legacy-1', 'u-alice', 'personal', 'inbox', 'Legacy Doc', 'legacy.txt', '/tmp/legacy.txt',
            'Inbox/legacy.txt', 'text/plain', 10, 1.0, 1.0
        );
        """
    )
    conn.commit()
    conn.close()

    alice = _person("u-alice")
    listed = await api.list_papers(principal=alice)
    assert len(listed["items"]) == 1
    assert listed["items"][0]["sha256"] == ""
    assert listed["items"][0]["asn"] is None
    assert listed["items"][0]["custom_fields"] == {}

    up = await api.upload_paper(
        request=_raw_request(b"Secret tax doc", "text/plain"),
        filename="tax.txt",
        principal=alice,
    )
    pid = up["paper"]["id"]
    with store._db(write=False) as c:
        stored_path = str(c.execute("SELECT stored_path FROM papers WHERE id = ?", (pid,)).fetchone()[0])
    mode = stat.S_IMODE(os.stat(stored_path).st_mode)
    assert mode == 0o600


async def test_duplicate_detection_conflict_and_rotate_hash(isolated: Path):
    alice = _person("u-alice")
    bob = _person("u-bob")
    pdf_bytes = _make_pdf_bytes(2)

    r1 = await api.upload_paper(
        request=_raw_request(pdf_bytes, "application/pdf"),
        filename="invoice.pdf",
        scope="personal",
        principal=alice,
    )
    p1 = r1["paper"]
    assert len(p1["sha256"]) == 64

    inbox_before = set(Path(store.INBOX_DIR).iterdir())
    with pytest.raises(ApiError) as exc_dup:
        await api.upload_paper(
            request=_raw_request(pdf_bytes, "application/pdf"),
            filename="invoice_copy.pdf",
            scope="personal",
            principal=alice,
        )
    assert exc_dup.value.status_code == 409
    assert exc_dup.value.body_extra is not None
    assert exc_dup.value.body_extra["duplicates"][0]["id"] == p1["id"]
    assert set(Path(store.INBOX_DIR).iterdir()) == inbox_before

    bob_up = await api.upload_paper(
        request=_raw_request(pdf_bytes, "application/pdf"),
        filename="bob_invoice.pdf",
        scope="personal",
        principal=bob,
    )
    assert bob_up["paper"]["sha256"] == p1["sha256"]

    boundary = "----KibotoDupBoundary"
    mp_body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="allow_duplicate"\r\n\r\n1\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="scope"\r\n\r\npersonal\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="invoice_dup.pdf"\r\n'
            f"Content-Type: application/pdf\r\n\r\n"
        ).encode()
        + pdf_bytes
        + f"\r\n--{boundary}--\r\n".encode()
    )
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": mp_body, "more_body": False}

    req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/papers/upload",
            "headers": [(b"content-type", f"multipart/form-data; boundary={boundary}".encode("latin-1"))],
        },
        receive,
    )
    r2 = await api.upload_paper(request=req, principal=alice)
    p2 = r2["paper"]
    assert p2["id"] != p1["id"]
    assert any(d["id"] == p1["id"] for d in p2["duplicates"])

    listed = await api.list_papers(duplicates_only=True, principal=alice)
    assert listed["counts"]["duplicates"] == 2
    assert len(listed["items"]) == 2

    rot = await api.rotate_paper(p2["id"], api.PaperRotateRequest(angle=90), principal=alice)
    assert rot["paper"]["sha256"] != p1["sha256"]
    assert rot["paper"]["duplicates"] == []
    listed_after = await api.list_papers(duplicates_only=True, principal=alice)
    assert listed_after["counts"]["duplicates"] == 0
    assert listed_after["items"] == []


async def test_auto_matching_rules_crud_upload_and_apply(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice")
    bob = _person("u-bob")
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"], is_kid=True)

    with pytest.raises(HTTPException) as exc_kid_rule:
        await api.create_paper_rule(
            api.PaperRuleCreate(
                name="Kid household rule",
                match_field="any",
                match_mode="contains",
                match_text="electric",
                set_scope="household",
            ),
            principal=kid,
        )
    assert exc_kid_rule.value.status_code == 403

    r_meta = await api.create_paper_rule(
        api.PaperRuleCreate(
            name="Utility bill tagger",
            priority=10,
            match_field="any",
            match_mode="all_words",
            match_text="riverbend electric",
            set_sender="Riverbend Power",
            set_category="Utilities",
            add_tags=["autopay", "monthly"],
            set_scope="household",
            auto_file=False,
        ),
        principal=alice,
    )
    rule_id = r_meta["rule"]["id"]
    assert r_meta["rule"]["add_tags"] == ["autopay", "monthly"]

    rules_list = await api.list_paper_rules(principal=alice)
    assert len(rules_list["rules"]) == 1
    upd = await api.update_paper_rule(
        rule_id,
        api.PaperRuleUpdate(priority=5, match_mode="any_word", match_text="riverbend hydro"),
        principal=alice,
    )
    assert upd["rule"]["priority"] == 5

    with pytest.raises(HTTPException) as exc_other:
        await api.delete_paper_rule(rule_id, principal=bob)
    assert exc_other.value.status_code == 404

    up1 = await api.upload_paper(
        request=_raw_request(b"Monthly statement from Riverbend Co\nTotal: $80.00", "text/plain"),
        filename="bill_mar.txt",
        scope="personal",
        principal=alice,
    )
    assert up1["auto_filed"] is False
    assert up1["paper"]["sender"] == "Riverbend Power"
    assert up1["paper"]["category"] == "Utilities"
    assert up1["paper"]["scope"] == "household"
    assert "autopay" in up1["paper"]["tags"]

    up2 = await api.upload_paper(
        request=_raw_request(b"Dental checkup summary\nClinic: Bright Smile", "text/plain"),
        filename="dental_2026.txt",
        scope="personal",
        principal=alice,
    )
    p2_id = up2["paper"]["id"]

    r_exact = await api.create_paper_rule(
        api.PaperRuleCreate(
            name="Dental exact filename",
            priority=20,
            match_field="filename",
            match_mode="exact",
            match_text="dental-2026.txt",
            set_category="Medical",
            add_tags=["dental"],
            auto_file=False,
        ),
        principal=alice,
    )

    def _boom(*args, **kwargs):
        raise AssertionError("Should not touch storage roots on metadata-only rule apply")

    with monkeypatch.context() as m:
        m.setattr(store, "_resolve_filing_root", _boom)
        applied = await api.apply_paper_rules(principal=alice)
    assert applied["matched"] >= 1
    assert applied["updated"] >= 1
    assert applied["filed"] == 0
    got_p2 = (await api.get_paper(p2_id, principal=alice))["paper"]
    assert got_p2["category"] == "Medical"
    assert "dental" in got_p2["tags"]
    assert got_p2["status"] == "inbox"
    await api.update_paper_rule(r_exact["rule"]["id"], api.PaperRuleUpdate(auto_file=True), principal=alice)
    applied2 = await api.apply_paper_rules(principal=alice)
    assert applied2["filed"] == 1
    got_p2_filed = (await api.get_paper(p2_id, principal=alice))["paper"]
    assert got_p2_filed["status"] == "filed"

    monkeypatch.setattr(store, "MAX_RULES_PER_USER", 2)
    with pytest.raises(HTTPException) as exc_cap:
        await api.create_paper_rule(
            api.PaperRuleCreate(name="Over cap", match_text="abc"),
            principal=alice,
        )
    assert exc_cap.value.status_code == 400

    await api.delete_paper_rule(rule_id, principal=alice)
    assert len((await api.list_paper_rules(principal=alice))["rules"]) == 1


async def test_facets_sorting_saved_views_and_summary(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice")
    bob = _person("u-bob")

    docs = [
        ("ins_2026.txt", "Home Policy", "Harbor Mutual", "Insurance", "2026-03-14", 1200.0, "USD", ["home", "annual"]),
        ("util_2026.txt", "Water Bill", "City Water", "Utilities", "2026-04-05", 75.5, "USD", ["monthly", "home"]),
        ("travel_2025.txt", "Berlin Hotel", "Grand Hotel", "Travel", "2025-11-12", 420.0, "EUR", ["trip"]),
        ("note_2026.txt", "Warranty Card", "Tool Depot", "Warranty", "2026-01-10", None, "", ["tools"]),
    ]
    for i, (fn, title, sender, cat, ddate, amt, cur, tags) in enumerate(docs, start=1):
        up = await api.upload_paper(
            request=_raw_request(f"{title} body {i}".encode(), "text/plain"),
            filename=fn,
            scope="personal",
            title=title,
            principal=alice,
        )
        await api.update_paper(
            up["paper"]["id"],
            api.PaperMetadataUpdate(
                sender=sender, category=cat, doc_date=ddate, amount=amt, currency=cur, tags=tags, asn=i * 10
            ),
            principal=alice,
        )

    bob_up = await api.upload_paper(
        request=_raw_request(b"Bob secret doc", "text/plain"),
        filename="bob.txt",
        scope="personal",
        principal=bob,
    )
    await api.update_paper(
        bob_up["paper"]["id"],
        api.PaperMetadataUpdate(
            sender="Secret Bank", doc_date="2024-02-02", amount=9999.0, currency="GBP", tags=["secret"]
        ),
        principal=bob,
    )

    res_all = await api.list_papers(principal=alice)
    assert "2026" in res_all["facets"]["years"] and "2025" in res_all["facets"]["years"]
    assert "2024" not in res_all["facets"]["years"]
    assert "Secret Bank" not in res_all["facets"]["senders"]
    assert "secret" not in res_all["facets"]["tags"]

    res_tag = await api.list_papers(tag="home", year="2026", sort="amount", order="asc", principal=alice)
    assert [p["title"] for p in res_tag["items"]] == ["Water Bill", "Home Policy"]

    res_sender = await api.list_papers(sender="Grand Hotel", principal=alice)
    assert len(res_sender["items"]) == 1 and res_sender["items"][0]["currency"] == "EUR"

    res_unpriced = await api.list_papers(has_amount=False, principal=alice)
    assert len(res_unpriced["items"]) == 1 and res_unpriced["items"][0]["title"] == "Warranty Card"

    res_asn = await api.list_papers(sort="asn", order="desc", principal=alice)
    assert [p["asn"] for p in res_asn["items"]] == [40, 30, 20, 10]

    res_title = await api.list_papers(sort="title", order="asc", principal=alice)
    assert res_title["items"][0]["title"] == "Berlin Hotel"

    v1 = await api.create_paper_view(
        api.PaperViewCreate(
            name="2026 Home", filters={"year": "2026", "tag": "home", "sort": "amount", "order": "desc"}
        ),
        principal=alice,
    )
    vid = v1["view"]["id"]
    assert len((await api.list_paper_views(principal=alice))["views"]) == 1
    assert (await api.list_papers(principal=alice))["saved_views"][0]["id"] == vid

    with pytest.raises(HTTPException) as exc_vdel:
        await api.delete_paper_view(vid, principal=bob)
    assert exc_vdel.value.status_code == 404

    monkeypatch.setattr(store, "MAX_VIEWS_PER_USER", 1)
    with pytest.raises(HTTPException) as exc_vcap:
        await api.create_paper_view(api.PaperViewCreate(name="Extra", filters={}), principal=alice)
    assert exc_vcap.value.status_code == 400
    await api.delete_paper_view(vid, principal=alice)

    summary = await api.get_papers_summary(principal=alice)
    assert summary["total_docs"] == 4
    assert summary["priced_docs"] == 3
    assert summary["unpriced_docs"] == 1
    assert summary["years"] == ["2026", "2025"]
    by_cur = {c["currency"]: c for c in summary["by_currency"]}
    assert set(by_cur.keys()) == {"USD", "EUR"}
    assert by_cur["USD"]["total"] == 1275.5
    assert by_cur["EUR"]["total"] == 420.0
    assert len(summary["by_category"]) == 3
    assert len(summary["by_month"]) == 3
    assert summary["top_senders"][0]["sender"] == "Harbor Mutual"

    summary_2026 = await api.get_papers_summary(year="2026", principal=alice)
    assert summary_2026["total_docs"] == 3
    assert [c["currency"] for c in summary_2026["by_currency"]] == ["USD"]


async def test_bulk_actions_csv_injection_and_zip_export(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    import csv
    import os
    import stat
    import zipfile

    alice = _person("u-alice")
    bob = _person("u-bob")
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"], is_kid=True)

    k1 = (
        await api.upload_paper(
            request=_raw_request(b"Kid paper 1", "text/plain"),
            filename="report.txt",
            scope="personal",
            title="=CMD|'/C calc'!A0",
            principal=kid,
        )
    )["paper"]["id"]
    await api.update_paper(
        k1,
        api.PaperMetadataUpdate(sender="+EvilCorp", notes="@formula", doc_date="2026-02-01", category="Tax"),
        principal=kid,
    )
    k2 = (
        await api.upload_paper(
            request=_raw_request(b"Kid paper 2", "text/plain"),
            filename="report.txt",
            scope="personal",
            title="-MinusTitle",
            principal=kid,
        )
    )["paper"]["id"]
    await api.update_paper(
        k2,
        api.PaperMetadataUpdate(sender="\tTabSender", doc_date="2026-02-02", category="Tax"),
        principal=kid,
    )
    hh = (
        await api.upload_paper(
            request=_raw_request(b"Household lease", "text/plain"),
            filename="lease.txt",
            scope="household",
            principal=alice,
        )
    )["paper"]["id"]

    res_tag = await api.bulk_papers(
        api.PaperBulkRequest(paper_ids=[k1, k2, hh, "nonexistent"], action="tag_add", tags=["tax2026", "reviewed"]),
        principal=kid,
    )
    assert res_tag["processed"] == 2
    assert res_tag["skipped"] == 2
    assert "tax2026" in (await api.get_paper(k1, principal=kid))["paper"]["tags"]

    res_rm = await api.bulk_papers(
        api.PaperBulkRequest(paper_ids=[k1], action="tag_remove", tags=["reviewed"]),
        principal=kid,
    )
    assert res_rm["processed"] == 1
    assert (await api.get_paper(k1, principal=kid))["paper"]["tags"] == ["tax2026"]

    res_upd = await api.bulk_papers(
        api.PaperBulkRequest(paper_ids=[k1, hh], action="update", category="Education"),
        principal=kid,
    )
    assert res_upd["processed"] == 1 and res_upd["skipped"] == 1

    csv_resp = await api.export_papers_csv(principal=kid)
    assert csv_resp.headers["x-content-type-options"] == "nosniff"
    assert csv_resp.headers["cache-control"] == "private, no-store"
    rows = list(csv.DictReader(io.StringIO(csv_resp.body.decode("utf-8"))))
    by_id = {r["id"]: r for r in rows}
    assert by_id[k1]["title"].startswith("'=")
    assert by_id[k1]["sender"].startswith("'+")
    assert by_id[k1]["notes"].startswith("'@")
    assert by_id[k2]["title"].startswith("'-")

    zip_resp = await api.export_papers_zip(api.PaperExportZipRequest(paper_ids=[k1, k2, hh]), principal=kid)
    zip_path = Path(str(zip_resp.path))
    assert stat.S_IMODE(os.stat(zip_path).st_mode) == 0o600
    assert zip_resp.headers["x-content-type-options"] == "nosniff"
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
        assert "index.csv" in names
        assert "2026/Education/report.txt" in names
        assert "2026/Tax/report.txt" in names

    async def _send_noop(_msg):
        return None

    async def _recv_noop():
        import asyncio

        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    await zip_resp(
        {"type": "http", "method": "POST", "path": "/api/papers/export.zip", "headers": []}, _recv_noop, _send_noop
    )
    assert not zip_path.exists()

    with pytest.raises(HTTPException) as exc_bob_zip:
        await api.export_papers_zip(api.PaperExportZipRequest(paper_ids=[k1]), principal=bob)
    assert exc_bob_zip.value.status_code == 404

    with monkeypatch.context() as m:
        m.setattr(store, "MAX_EXPORT_ZIP_BYTES", 5)
        with pytest.raises(HTTPException) as exc_413:
            await api.export_papers_zip(api.PaperExportZipRequest(paper_ids=[k1]), principal=kid)
        assert exc_413.value.status_code == 413

    res_file = await api.bulk_papers(api.PaperBulkRequest(paper_ids=[k1, hh], action="file"), principal=kid)
    assert res_file["processed"] == 1 and res_file["skipped"] == 1
    assert (await api.get_paper(k1, principal=kid))["paper"]["status"] == "filed"

    res_del = await api.bulk_papers(api.PaperBulkRequest(paper_ids=[k1, k2, hh], action="delete"), principal=kid)
    assert res_del["processed"] == 2 and res_del["skipped"] == 1


async def test_asn_custom_fields_editable_ocr_and_reprocess(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice")
    bob = _person("u-bob")

    p1 = (
        await api.upload_paper(
            request=_raw_request(b"Initial sparse scan", "text/plain"),
            filename="scan1.txt",
            scope="personal",
            principal=alice,
        )
    )["paper"]["id"]
    p2 = (
        await api.upload_paper(
            request=_raw_request(b"Second sparse scan", "text/plain"),
            filename="scan2.txt",
            scope="personal",
            principal=alice,
        )
    )["paper"]["id"]
    p_bob = (
        await api.upload_paper(
            request=_raw_request(b"Bob scan", "text/plain"),
            filename="bob_scan.txt",
            scope="personal",
            principal=bob,
        )
    )["paper"]["id"]

    a1 = (await api.assign_paper_asn(p1, principal=alice))["paper"]
    assert a1["asn"] == 1
    assert (await api.assign_paper_asn(p1, principal=alice))["paper"]["asn"] == 1
    a2 = (await api.assign_paper_asn(p2, principal=alice))["paper"]
    assert a2["asn"] == 2
    abob = (await api.assign_paper_asn(p_bob, principal=bob))["paper"]
    assert abob["asn"] == 1

    with pytest.raises(HTTPException) as exc_asn_dup:
        await api.update_paper(p2, api.PaperMetadataUpdate(asn=1), principal=alice)
    assert exc_asn_dup.value.status_code == 409

    upd = (
        await api.update_paper(
            p1,
            api.PaperMetadataUpdate(
                custom_fields={"Policy #": "HM-88412", "Broker": "Northstar"},
                ocr_text="From: Harbor Mutual\nInvoice Total: $350.00\nDate: 2026-07-15\nInsurance policy renewal.",
            ),
            principal=alice,
        )
    )["paper"]
    assert upd["custom_fields"] == {"Policy #": "HM-88412", "Broker": "Northstar"}
    assert "Harbor Mutual" in upd["ocr_text"]

    assert len((await api.list_papers(q="HM-88412", principal=alice))["items"]) == 1
    assert len((await api.list_papers(q="ASN-1", principal=alice))["items"]) == 1
    assert len((await api.list_papers(q="Harbor", principal=alice))["items"]) == 1

    too_many = {f"Field {i}": f"Val {i}" for i in range(13)}
    with pytest.raises(HTTPException) as exc_cf:
        await api.update_paper(p1, api.PaperMetadataUpdate(custom_fields=too_many), principal=alice)
    assert exc_cf.value.status_code == 400

    await api.create_paper_rule(
        api.PaperRuleCreate(
            name="Harbor rule",
            match_field="ocr_text",
            match_mode="contains",
            match_text="Harbor Mutual",
            add_tags=["harbor-auto"],
        ),
        principal=alice,
    )

    def _no_disk(*args, **kwargs):
        raise AssertionError("reread_file=False must not read file from disk")

    with monkeypatch.context() as m:
        m.setattr(store, "_verified_stored_path", _no_disk)
        reproc = (await api.reprocess_paper(p1, api.PaperReprocessRequest(reread_file=False), principal=alice))["paper"]
    assert reproc["category"] == "Insurance"
    assert reproc["amount"] == 350.0
    assert reproc["currency"] == "USD"
    assert reproc["doc_date"] == "2026-07-15"
    assert "harbor-auto" in reproc["tags"]
    reproc2 = (await api.reprocess_paper(p1, api.PaperReprocessRequest(reread_file=True), principal=alice))["paper"]
    assert "Initial sparse scan" in reproc2["ocr_text"]


def test_csv_safe_leading_whitespace_variants():
    for raw in (" =1+1", " \t=1+1", " \r=1+1", "\n=1+1", "\tfoo", "\u00a0=1+1", "=SUM(A1)", "+cmd", "-1", "@at"):
        out = store._csv_safe(raw)
        assert out == f"'{raw}", f"failed to neutralize {raw!r}: got {out!r}"
    assert store._csv_safe("Harbor Mutual") == "Harbor Mutual"
    assert store._csv_safe("") == ""


async def test_r2_security_acl_temp_zip_and_edge_regressions(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    import zipfile

    alice = _person("u-alice")
    bob = _person("u-bob")
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"], is_kid=True)

    # 1. Household ASN assignment + collision (409) + kid 403 on assign-asn & reprocess
    hh1 = (
        await api.upload_paper(
            request=_raw_request(b"Household doc one", "text/plain"),
            filename="same.txt",
            scope="household",
            principal=alice,
        )
    )["paper"]["id"]
    hh2 = (
        await api.upload_paper(
            request=_raw_request(b"Household doc two", "text/plain"),
            filename="same.txt",
            scope="household",
            principal=bob,
        )
    )["paper"]["id"]
    await api.update_paper(hh1, api.PaperMetadataUpdate(doc_date="2026-03-01", category="Tax"), principal=alice)
    await api.update_paper(hh2, api.PaperMetadataUpdate(doc_date="2026-03-02", category="Tax"), principal=bob)

    a_hh1 = (await api.assign_paper_asn(hh1, principal=alice))["paper"]
    assert a_hh1["asn"] == 1
    a_hh2 = (await api.assign_paper_asn(hh2, principal=bob))["paper"]
    assert a_hh2["asn"] == 2
    with pytest.raises(HTTPException) as exc_hh_dup:
        await api.update_paper(hh2, api.PaperMetadataUpdate(asn=1), principal=bob)
    assert exc_hh_dup.value.status_code == 409

    with pytest.raises(HTTPException) as exc_kid_asn:
        await api.assign_paper_asn(hh1, principal=kid)
    assert exc_kid_asn.value.status_code == 403

    with pytest.raises(HTTPException) as exc_kid_reproc:
        await api.reprocess_paper(hh1, api.PaperReprocessRequest(reread_file=False), principal=kid)
    assert exc_kid_reproc.value.status_code == 403

    # 2. Kid rules/apply skips household docs and bulk_papers skips scope='household'
    kid_p = (
        await api.upload_paper(
            request=_raw_request(b"Kid homework alpha beta", "text/plain"),
            filename="hw.txt",
            scope="personal",
            principal=kid,
        )
    )["paper"]["id"]
    await api.create_paper_rule(
        api.PaperRuleCreate(
            name="Kid all_words",
            match_field="any",
            match_mode="all_words",
            match_text="alpha beta",
            add_tags=["matched-all"],
        ),
        principal=kid,
    )
    kid_applied = await api.apply_paper_rules(principal=kid)
    assert kid_applied["matched"] == 1
    assert kid_applied["updated"] == 1
    assert "matched-all" in (await api.get_paper(kid_p, principal=kid))["paper"]["tags"]

    bulk_kid_hh = await api.bulk_papers(
        api.PaperBulkRequest(paper_ids=[kid_p], action="update", scope="household"),
        principal=kid,
    )
    assert bulk_kid_hh["processed"] == 0 and bulk_kid_hh["skipped"] == 1

    # 3. apply_rules_to_inbox with ASN collision reverting sole scope change must NOT count as updated
    p_asn1 = (
        await api.upload_paper(
            request=_raw_request(b"Personal scope clash", "text/plain"),
            filename="clash.txt",
            scope="personal",
            principal=alice,
        )
    )["paper"]["id"]
    await api.update_paper(p_asn1, api.PaperMetadataUpdate(asn=1), principal=alice)
    await api.create_paper_rule(
        api.PaperRuleCreate(
            name="Promote clash to household",
            match_field="filename",
            match_mode="exact",
            match_text="clash.txt",
            set_scope="household",
        ),
        principal=alice,
    )
    clash_res = await api.apply_paper_rules(principal=alice)
    assert clash_res["matched"] == 1
    assert clash_res["updated"] == 0
    assert (await api.get_paper(p_asn1, principal=alice))["paper"]["scope"] == "personal"

    # 4. ZIP duplicate-arcname numbering + _TempFileResponse cleanup even when send() raises
    zip_resp = await api.export_papers_zip(api.PaperExportZipRequest(paper_ids=[hh1, hh2]), principal=alice)
    zip_path = Path(str(zip_resp.path))
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
        assert "2026/Tax/same.txt" in names
        assert "2026/Tax/same-1.txt" in names

    async def _send_boom(_msg):
        raise RuntimeError("client disconnected")

    async def _recv_noop():
        import asyncio

        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    with pytest.raises(RuntimeError, match="client disconnected"):
        await zip_resp(
            {"type": "http", "method": "POST", "path": "/api/papers/export.zip", "headers": []}, _recv_noop, _send_boom
        )
    assert not zip_path.exists()

    # 5. Custom field key/value length & empty-key validation
    with pytest.raises(HTTPException) as exc_cf_empty:
        await api.update_paper(hh1, api.PaperMetadataUpdate(custom_fields={"   ": "v"}), principal=alice)
    assert exc_cf_empty.value.status_code == 400
    with pytest.raises(HTTPException) as exc_cf_klen:
        await api.update_paper(hh1, api.PaperMetadataUpdate(custom_fields={"k" * 41: "v"}), principal=alice)
    assert exc_cf_klen.value.status_code == 400
    with pytest.raises(HTTPException) as exc_cf_vlen:
        await api.update_paper(hh1, api.PaperMetadataUpdate(custom_fields={"Policy": "v" * 201}), principal=alice)
    assert exc_cf_vlen.value.status_code == 400

    # 6. reprocess_paper TOCTOU: if paper deleted mid-reprocess, returns 404 and leaves zero orphan FTS5 row
    orig_extract = proc.extract_text_and_pages

    def _extract_and_delete(path, ext):
        res = orig_extract(path, ext)
        with store._WRITE_LOCK, store._db(write=True) as c:
            c.execute("DELETE FROM papers WHERE id = ?", (hh2,))
            c.execute("DELETE FROM papers_fts WHERE paper_id = ?", (hh2,))
        return res

    with monkeypatch.context() as m:
        m.setattr(proc, "extract_text_and_pages", _extract_and_delete)
        with pytest.raises(HTTPException) as exc_gone:
            await api.reprocess_paper(hh2, api.PaperReprocessRequest(reread_file=True), principal=bob)
        assert exc_gone.value.status_code == 404
    with store._db(write=False) as c:
        orphan = c.execute("SELECT COUNT(*) FROM papers_fts WHERE paper_id = ?", (hh2,)).fetchone()[0]
    assert int(orphan) == 0

    # 7. Concurrent duplicate upload locked re-check cleans up staged file
    dup_bytes = b"Concurrent duplicate body"
    first_up = await api.upload_paper(
        request=_raw_request(dup_bytes, "text/plain"),
        filename="race1.txt",
        scope="personal",
        principal=alice,
    )
    assert first_up["paper"]["id"]
    orig_find = store._find_duplicates
    calls = {"n": 0}

    def _race_find(conn, who, sha, *, exclude_id=""):
        calls["n"] += 1
        if calls["n"] == 1:
            return []  # Simulate pre-lock check racing before first commit
        return orig_find(conn, who, sha, exclude_id=exclude_id)

    inbox_before = set(Path(store.INBOX_DIR).iterdir())
    with monkeypatch.context() as m:
        m.setattr(store, "_find_duplicates", _race_find)
        with pytest.raises(ApiError) as exc_race:
            await api.upload_paper(
                request=_raw_request(dup_bytes, "text/plain"),
                filename="race2.txt",
                scope="personal",
                principal=alice,
            )
        assert exc_race.value.status_code == 409
    assert set(Path(store.INBOX_DIR).iterdir()) == inbox_before


@pytest.mark.asyncio
async def test_batch_b_relocate_csp_hints_pagination_and_import_file(isolated: Path, monkeypatch):
    share_root = isolated
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(share_root)])
    alice = _person("u-alice", role="share_user", scopes=["shares:read", "shares:user_write"])
    bob = _person("u-bob", role="share_user", scopes=["shares:read", "shares:user_write"])
    alice_who = store.Who(alice.user_id, "adult", False)

    # 1. Personal -> Household move on a filed paper relocates the file on disk & updates paths
    up = await api.upload_paper(
        request=_multipart_request(
            "electric.pdf", _make_pdf_bytes(1), content_type="application/pdf", scope="personal"
        ),
        principal=alice,
    )
    pid = up["paper"]["id"]
    filed = await api.file_paper(
        pid, api.PaperMetadataUpdate(category="Utilities", doc_date="2026-03-10"), principal=alice
    )
    old_stored = store.get_download_info(alice_who, pid, principal=alice)[0]
    assert Path(old_stored).is_file()

    # Change category + scope -> household -> file moves on disk and Bob can download it
    moved = await api.update_paper(
        pid,
        api.PaperMetadataUpdate(scope="household", category="Taxes", doc_date="2025-11-01"),
        principal=alice,
    )
    new_stored = store.get_download_info(alice_who, pid, principal=alice)[0]
    assert new_stored != old_stored
    assert Path(new_stored).is_file()
    assert not Path(old_stored).exists()
    assert "Papers/2025/Taxes/" in moved["paper"]["display_path"]
    bob_dl = await api.download_paper(pid, inline=True, principal=bob)
    assert bob_dl.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'self'; object-src 'self'"

    # 2. Inline non-PDF/non-image (e.g. .txt) still gets strict sandbox CSP
    up_txt = await api.upload_paper(
        request=_multipart_request("note.txt", b"plain text note", content_type="text/plain", scope="personal"),
        principal=alice,
    )
    txt_dl = await api.download_paper(up_txt["paper"]["id"], inline=True, principal=alice)
    assert txt_dl.headers["content-security-policy"] == "sandbox"

    # 3. Email hints recompute suggested_path using hinted doc_date
    hinted, _ = store.upload_paper(
        alice_who,
        filename="scan.pdf",
        content=_make_pdf_bytes(1),
        content_type="application/pdf",
        scope="personal",
        allow_duplicate=True,
        hints={"sender": "City Water", "doc_date": "2024-07-15"},
        auto_file=False,
    )
    assert hinted["doc_date"] == "2024-07-15"
    assert hinted["suggested_path"].startswith("Papers/2024/")

    # 4. Pagination returns total, limit, offset, has_more
    page1 = await api.list_papers(view="all", scope="all", limit=2, offset=0, principal=alice)
    assert page1["total"] >= 3
    assert len(page1["items"]) == 2
    assert page1["has_more"] is True
    page2 = await api.list_papers(view="all", scope="all", limit=2, offset=2, principal=alice)
    assert len(page2["items"]) >= 1
    assert {p["id"] for p in page1["items"]}.isdisjoint({p["id"] for p in page2["items"]})

    # 5. import-file imports a readable file on disk into Papers
    import backend.services.path_access as pa

    monkeypatch.setattr(pa, "check_user_path_access", lambda path, principal, write=False: None)
    src_file = share_root / "incoming_bill.pdf"
    src_file.write_bytes(_make_pdf_bytes(2))
    imp = await api.import_paper_from_file(
        api.PaperImportFileRequest(path=str(src_file), scope="personal", allow_duplicate=True),
        principal=alice,
    )
    assert imp["paper"]["original_filename"] == "incoming-bill.pdf"
    assert imp["paper"]["page_count"] == 2
