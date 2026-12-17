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
    assert kid_dl.headers["content-security-policy"] == "sandbox"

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

    # Duplicate filename collision gets numbered cleanly
    dup_res = await api.upload_paper(
        request=_multipart_request(
            "receipt_scan.png", _make_png_bytes(), content_type="image/png", title="Second Scan"
        ),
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
