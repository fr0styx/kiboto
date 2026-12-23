"""Tests for backend.services.docs_suite and backend.api.docs_app (Wave 3: Docs office suite)."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend import helper_access
from backend.api import docs_app as api
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import docs_suite as svc

_ORIG_OBSERVE_RENAME = svc._observe_rename


def _person(
    uid: str = "u-alice",
    *,
    role: str = "share_user",
    scopes: list[str] | None = None,
    **extra,
) -> AuthenticatedPrincipal:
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
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "share"
    root.mkdir()
    recent_file = tmp_path / "data" / "docs_recent.json"
    monkeypatch.setattr(svc, "RECENT_FILE", str(recent_file))
    monkeypatch.setattr(svc, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(svc, "check_user_path_access", lambda path, p, write=False: True)
    monkeypatch.setattr(svc, "refuse_private_inside", lambda path, p: None)
    monkeypatch.setattr(svc, "refuse_encrypted_mount", lambda path: None)
    monkeypatch.setattr(svc, "refuse_system_folder", lambda path: None)
    monkeypatch.setattr(svc.remote_guard, "require_reachable", lambda path: None)
    monkeypatch.setattr(svc, "_observe_write", lambda *a, **kw: None)
    monkeypatch.setattr(svc, "_observe_rename", lambda *a, **kw: None)
    monkeypatch.setattr(svc.owned, "like_folder", lambda target: True)
    monkeypatch.setattr(svc.owned, "like_before", lambda target, before: None)
    monkeypatch.setattr(svc.file_versions, "list_versions", lambda target: [])
    monkeypatch.setattr(api, "record_activity", lambda *a, **kw: None)
    monkeypatch.setattr(api, "changed", lambda dirs, p: list(dirs))
    return root


def test_helper_access_blocks_docs():
    assert "/api/docs" in helper_access.NEVER


def test_detect_kind_and_extension_helpers():
    assert svc.detect_kind("notes.kdoc.md") == "doc"
    assert svc.detect_kind("readme.md") == "doc"
    assert svc.detect_kind("budget.ksheet.json") == "sheet"
    assert svc.detect_kind("items.csv") == "sheet"
    assert svc.detect_kind("items.tsv") == "sheet"
    assert svc.detect_kind("pitch.kdeck.md") == "deck"
    assert svc.is_supported_name("pitch.kdeck.md") is True
    assert svc.is_supported_name("photo.png") is False

    assert svc.ensure_extension("Notes", "doc") == "Notes.kdoc.md"
    assert svc.ensure_extension("Notes", "doc", format_hint="md") == "Notes.md"
    assert svc.ensure_extension("Notes", "doc", format_hint="txt") == "Notes.txt"
    assert svc.ensure_extension("Notes.md", "doc") == "Notes.md"
    assert svc.ensure_extension("Budget", "sheet") == "Budget.ksheet.json"
    assert svc.ensure_extension("Budget", "sheet", format_hint="csv") == "Budget.csv"
    assert svc.ensure_extension("Budget", "sheet", format_hint="tsv") == "Budget.tsv"
    assert svc.ensure_extension("Budget.csv", "sheet") == "Budget.csv"
    assert svc.ensure_extension("Slides", "deck") == "Slides.kdeck.md"
    assert svc.ensure_extension("Slides.kdeck.md", "deck") == "Slides.kdeck.md"

    for bad in ("", "../evil", "a/b", "a\\b", ".hidden", "..", "."):
        with pytest.raises(HTTPException) as exc:
            svc.ensure_extension(bad, "doc")
        assert exc.value.status_code == 400


def test_split_slides_respects_fenced_code_blocks():
    md = "# Slide 1\n\n```yaml\n---\nkey: val\n---\n```\n\n---\n\n# Slide 2\n\n~~~\n---\n~~~\n\n---\n\n# Slide 3"
    slides = svc.split_slides(md)
    assert len(slides) == 3
    assert "key: val" in slides[0]
    assert "# Slide 2" in slides[1]
    assert "# Slide 3" in slides[2]


@pytest.mark.asyncio
async def test_guest_and_non_person_tokens_rejected(sandbox: Path):
    guest = _person("u-guest", role="guest", scopes=["shares:read"])
    with pytest.raises(HTTPException) as exc_g:
        await api.get_docs_status(principal=guest)
    assert exc_g.value.status_code == 403

    with pytest.raises(HTTPException) as exc_r:
        await api.get_docs_recent(principal=guest)
    assert exc_r.value.status_code == 403

    with pytest.raises(HTTPException) as exc_e:
        await api.get_docs_engine(principal=guest)
    assert exc_e.value.status_code == 403

    for flag in ("is_api_token", "is_stream_ticket", "is_console_ticket", "is_system"):
        tok = _person("u-alice", **{flag: True})
        with pytest.raises(ApiError) as exc_tok:
            await api.get_docs_status(principal=tok)
        assert exc_tok.value.status_code == 403


@pytest.mark.asyncio
async def test_create_open_save_all_three_formats_and_etag_conflict(sandbox: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice")

    # 1. Document (.kdoc.md)
    created_doc = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Project Plan", kind="doc"),
        principal=alice,
    )
    assert created_doc.kind == "doc"
    assert created_doc.name == "Project Plan.kdoc.md"
    assert "# Project Plan" in created_doc.content
    assert ":" in created_doc.etag

    # Duplicate create returns 409
    with pytest.raises(ApiError) as exc_dup:
        await api.post_docs_create(
            api.DocCreateRequest(folder=str(sandbox), name="Project Plan", kind="doc"),
            principal=alice,
        )
    assert exc_dup.value.status_code == 409

    # Save with matching ETag succeeds
    saved_doc = await api.put_docs_save(
        api.DocSaveRequest(
            path=created_doc.path,
            content="# Project Plan\n\nUpdated body.",
            expected_etag=created_doc.etag,
        ),
        principal=alice,
    )
    assert saved_doc.content == "# Project Plan\n\nUpdated body."
    assert saved_doc.etag != created_doc.etag

    # Stale ETag returns 409 conflict
    with pytest.raises(ApiError) as exc_conflict:
        await api.put_docs_save(
            api.DocSaveRequest(
                path=created_doc.path,
                content="# Stale write",
                expected_etag=created_doc.etag,
            ),
            principal=alice,
        )
    assert exc_conflict.value.status_code == 409
    assert exc_conflict.value.error == "docs_conflict"
    assert exc_conflict.value.body_extra["current_etag"] == saved_doc.etag

    # Force save bypasses ETag mismatch
    forced = await api.put_docs_save(
        api.DocSaveRequest(
            path=created_doc.path,
            content="# Forced write",
            expected_etag=created_doc.etag,
            force=True,
        ),
        principal=alice,
    )
    assert forced.content == "# Forced write"

    # 2. Spreadsheet (.ksheet.json + .csv + .tsv)
    created_sheet = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Budget", kind="sheet"),
        principal=alice,
    )
    assert created_sheet.kind == "sheet"
    assert created_sheet.name == "Budget.ksheet.json"
    assert created_sheet.sheet is not None
    assert created_sheet.sheet.format == "ksheet"
    assert created_sheet.sheet.rows[0][0] == "Item"

    # Save structured rows
    saved_sheet = await api.put_docs_save(
        api.DocSaveRequest(
            path=created_sheet.path,
            rows=[["Item", "Price"], ["Desk", "120"], ["Total", "=SUM(B2:B2)"]],
            expected_etag=created_sheet.etag,
        ),
        principal=alice,
    )
    assert saved_sheet.sheet is not None
    assert saved_sheet.sheet.rows[2][1] == "=SUM(B2:B2)"

    # Create & open CSV sheet
    created_csv = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Expenses", kind="sheet", format_hint="csv", blank=True),
        principal=alice,
    )
    assert created_csv.name == "Expenses.csv"
    assert created_csv.sheet is not None
    assert created_csv.sheet.format == "csv"

    # 3. Presentation (.kdeck.md)
    monkeypatch.setattr(svc.file_versions, "list_versions", lambda target: [{"id": "zfs:s1"}])
    created_deck = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Quarterly Review", kind="deck"),
        principal=alice,
    )
    assert created_deck.kind == "deck"
    assert created_deck.slides is not None
    assert len(created_deck.slides) == 3

    opened_deck = await api.get_docs_open(path=created_deck.path, principal=alice)
    assert opened_deck.versions_count == 1
    assert opened_deck.slides is not None
    assert "# Quarterly Review" in opened_deck.slides[0]


@pytest.mark.asyncio
async def test_per_user_recent_isolation_and_status(sandbox: Path):
    alice = _person("u-alice")
    bob = _person("u-bob")
    admin = _person("u-admin", role="admin", scopes=["*"])

    await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Alice Private", kind="doc", blank=True),
        principal=alice,
    )
    await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Bob Notes", kind="doc", format_hint="txt", blank=True),
        principal=bob,
    )

    alice_recent = await api.get_docs_recent(principal=alice)
    bob_recent = await api.get_docs_recent(principal=bob)
    admin_recent = await api.get_docs_recent(principal=admin)

    assert [i.name for i in alice_recent.items] == ["Alice Private.kdoc.md"]
    assert [i.name for i in bob_recent.items] == ["Bob Notes.txt"]
    assert admin_recent.items == []

    status = await api.get_docs_status(principal=alice)
    assert status.recent_count == 1
    assert status.formats == ["doc", "sheet", "deck"]
    assert status.engine.installed is False


@pytest.mark.asyncio
async def test_export_csv_and_tsv(sandbox: Path):
    alice = _person("u-alice")
    res_csv = await api.post_docs_export_csv(
        api.ExportCsvRequest(
            name="Q1 Budget.ksheet.json",
            rows=[["Name", "Note", "Total"], ["Chair", "Wood, oak", "150"]],
            delimiter=",",
        ),
        principal=alice,
    )
    assert res_csv.filename == "Q1 Budget.csv"
    assert res_csv.row_count == 2
    assert res_csv.col_count == 3
    assert '"Wood, oak"' in res_csv.csv

    res_tsv = await api.post_docs_export_csv(
        api.ExportCsvRequest(name="data.csv", rows=[["A", "B"], ["1", "2"]], delimiter="\t"),
        principal=alice,
    )
    assert res_tsv.filename == "data.tsv"
    assert res_tsv.csv == "A\tB\n1\t2\n"


@pytest.mark.asyncio
async def test_security_path_traversal_symlink_binary_and_limits(sandbox: Path, tmp_path: Path):
    alice = _person("u-alice")

    # Path traversal rejected
    for bad_path in (
        f"{sandbox}/../outside.md",
        str(tmp_path / "outside.md"),
        f"{sandbox}/bad\x00.md",
        "",
    ):
        with pytest.raises(HTTPException) as exc:
            await api.get_docs_open(path=bad_path, principal=alice)
        assert exc.value.status_code in (400, 403)

    # Symlink rejected
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    link = sandbox / "link.md"
    link.symlink_to(outside)
    with pytest.raises(HTTPException) as exc_sym:
        await api.get_docs_open(path=str(link), principal=alice)
    assert exc_sym.value.status_code == 403

    # Binary file rejected
    bin_file = sandbox / "bad.md"
    bin_file.write_bytes(b"\x00\x01\x02binary")
    with pytest.raises(ApiError) as exc_bin:
        await api.get_docs_open(path=str(bin_file), principal=alice)
    assert exc_bin.value.status_code == 415

    # Invalid UTF-8 rejected
    bad_utf = sandbox / "latin.md"
    bad_utf.write_bytes(b"\xff\xfe\xfd")
    with pytest.raises(ApiError) as exc_utf:
        await api.get_docs_open(path=str(bad_utf), principal=alice)
    assert exc_utf.value.status_code == 415

    # Oversized file rejected
    big_file = sandbox / "big.md"
    big_file.write_bytes(b"a" * (svc.MAX_DOC_BYTES + 10))
    with pytest.raises(ApiError) as exc_big:
        await api.get_docs_open(path=str(big_file), principal=alice)
    assert exc_big.value.status_code == 413

    # Invalid .ksheet.json rejected
    bad_sheet = sandbox / "broken.ksheet.json"
    bad_sheet.write_text("{not json", encoding="utf-8")
    with pytest.raises(ApiError) as exc_js:
        await api.get_docs_open(path=str(bad_sheet), principal=alice)
    assert exc_js.value.status_code == 400

    # Save without content or rows rejected
    doc_file = sandbox / "empty.md"
    doc_file.write_text("hi", encoding="utf-8")
    with pytest.raises(HTTPException) as exc_empty:
        await api.put_docs_save(api.DocSaveRequest(path=str(doc_file)), principal=alice)
    assert exc_empty.value.status_code == 400


@pytest.mark.asyncio
async def test_readonly_user_and_disk_error_mapping(sandbox: Path, monkeypatch: pytest.MonkeyPatch):
    target = sandbox / "notes.md"
    target.write_text("hello", encoding="utf-8")

    viewer = _person("u-viewer", scopes=["shares:read"])
    opened = await api.get_docs_open(path=str(target), principal=viewer)
    assert opened.writable is False

    alice = _person("u-alice")
    # ENOSPC -> 507
    monkeypatch.setattr(svc, "_atomic_write", lambda *a, **kw: (_ for _ in ()).throw(OSError(errno.ENOSPC, "full")))
    with pytest.raises(HTTPException) as exc_full:
        await api.put_docs_save(api.DocSaveRequest(path=str(target), content="new"), principal=alice)
    assert exc_full.value.status_code == 507

    # EACCES -> 403
    monkeypatch.setattr(svc, "_atomic_write", lambda *a, **kw: (_ for _ in ()).throw(OSError(errno.EACCES, "denied")))
    with pytest.raises(HTTPException) as exc_perm:
        await api.post_docs_create(api.DocCreateRequest(folder=str(sandbox), name="deny", kind="doc"), principal=alice)
    assert exc_perm.value.status_code == 403


@pytest.mark.asyncio
async def test_engine_detection_collabora_onlyoffice_and_fallback(sandbox: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice")

    # Default test mode: zero docker calls, installed=False
    eng_none = await api.get_docs_engine(principal=alice)
    assert eng_none.installed is False
    assert eng_none.app_center_id == "office-suite"
    assert ".docx" in eng_none.supported_heavy_formats

    # Collabora running
    monkeypatch.setattr(
        svc,
        "_list_docker_containers",
        lambda: [{"Image": "collabora/code:latest", "Names": ["/collabora"], "State": "running", "Labels": {}}],
    )
    eng_col = await api.get_docs_engine(principal=alice)
    assert eng_col.installed is True
    assert eng_col.running is True
    assert eng_col.engine == "collabora"
    assert eng_col.container_name == "collabora"

    # OnlyOffice stopped
    monkeypatch.setattr(
        svc,
        "_list_docker_containers",
        lambda: [{"Image": "onlyoffice/documentserver:8.1", "Names": ["/onlyoffice"], "State": "exited", "Labels": {}}],
    )
    eng_oo = await api.get_docs_engine(principal=alice)
    assert eng_oo.installed is True
    assert eng_oo.running is False
    assert eng_oo.engine == "onlyoffice"

    # Office suite compose project
    monkeypatch.setattr(
        svc,
        "_list_docker_containers",
        lambda: [
            {
                "Image": "nextcloud:apache",
                "Names": ["/office-suite-app"],
                "State": "running",
                "Labels": {"com.docker.compose.project": "office-suite"},
            }
        ],
    )
    eng_suite = await api.get_docs_engine(principal=alice)
    assert eng_suite.installed is True
    assert eng_suite.running is True
    assert eng_suite.engine == "office-suite"

    # Versions exception fallback does not crash open
    monkeypatch.setattr(svc.file_versions, "list_versions", lambda target: (_ for _ in ()).throw(RuntimeError("boom")))
    f = sandbox / "v.md"
    f.write_text("hi", encoding="utf-8")
    opened = await api.get_docs_open(path=str(f), principal=alice)
    assert opened.versions_count == 0


@pytest.mark.asyncio
async def test_additional_service_edge_cases_for_high_coverage(
    sandbox: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    alice = _person("u-alice")

    # Username fallback when user_id empty
    uname_only = AuthenticatedPrincipal(
        {"user_id": "", "username": "bob_name", "role_id": "share_user", "scopes": ["shares:read", "shares:user_write"]}
    )
    assert svc.user_key(uname_only) == "bob_name"

    # Blank deck, blank doc, tsv sheet starter + normalize edge cases
    blank_deck = svc.starter_content("deck", "Empty.kdeck.md", blank=True)
    assert blank_deck.startswith("# Empty")
    assert svc.starter_content("doc", "notes.txt", blank=True) == "notes\n"
    assert svc.starter_content("doc", "notes.kdoc.md", blank=True).startswith("# notes")

    # Parse empty CSV & TSV + invalid JSON structure
    empty_csv = svc.parse_sheet("", "empty.csv")
    assert empty_csv["format"] == "csv"
    assert len(empty_csv["rows"]) == svc.DEFAULT_SHEET_ROWS
    tsv_parsed = svc.parse_sheet("a\tb\n1\t2\n", "items.tsv")
    assert tsv_parsed["format"] == "tsv"
    assert tsv_parsed["rows"][1] == ["1", "2"]

    with pytest.raises(ApiError) as exc_bad_struct:
        svc.parse_sheet('{"version": 1}', "bad.ksheet.json")
    assert exc_bad_struct.value.status_code == 400

    # normalize_sheet_rows limits & empty/ragged rows
    norm_ragged = svc.normalize_sheet_rows([["a"], ["b", None, 3], "skip_non_list"])  # type: ignore[list-item]
    assert norm_ragged == [["a", "", ""], ["b", "", "3"]]
    assert len(svc.normalize_sheet_rows([])) == svc.DEFAULT_SHEET_ROWS
    with pytest.raises(ApiError) as exc_many_rows:
        svc.normalize_sheet_rows([["x"]] * (svc.MAX_SHEET_ROWS + 1))
    assert exc_many_rows.value.status_code == 413
    with pytest.raises(ApiError) as exc_many_cols:
        svc.normalize_sheet_rows([["x"] * (svc.MAX_SHEET_COLS + 1)])
    assert exc_many_cols.value.status_code == 413

    # Missing file 404, directory 400, missing folder 404
    with pytest.raises(HTTPException) as exc_missing:
        await api.get_docs_open(path=str(sandbox / "does-not-exist.md"), principal=alice)
    assert exc_missing.value.status_code == 404

    sub = sandbox / "subdir"
    sub.mkdir()
    with pytest.raises(ApiError) as exc_dir:
        await api.get_docs_open(path=str(sub), principal=alice)
    assert exc_dir.value.status_code == 400

    with pytest.raises(HTTPException) as exc_nofolder:
        await api.post_docs_create(
            api.DocCreateRequest(folder=str(sandbox / "nope"), name="a", kind="doc"),
            principal=alice,
        )
    assert exc_nofolder.value.status_code == 404

    # Save raw CSV content directly + oversized write rejected
    csv_file = sandbox / "raw.csv"
    csv_file.write_text("a,b\n1,2\n", encoding="utf-8")
    saved_csv = await api.put_docs_save(
        api.DocSaveRequest(path=str(csv_file), content="a,b\n3,4\n"),
        principal=alice,
    )
    assert saved_csv.sheet is not None
    assert saved_csv.sheet.rows[1] == ["3", "4"]

    with pytest.raises(ApiError) as exc_big_write:
        await api.put_docs_save(
            api.DocSaveRequest(path=str(csv_file), content="x" * (svc.MAX_DOC_BYTES + 5)),
            principal=alice,
        )
    assert exc_big_write.value.status_code == 413

    # Corrupt recent JSON recovers cleanly
    rpath = Path(svc.recent_file_path())
    rpath.parent.mkdir(parents=True, exist_ok=True)
    rpath.write_text("{corrupt", encoding="utf-8")
    assert svc.list_recent(alice) == []

    # _can_write exception path & read-only parent path
    monkeypatch.setattr(
        svc,
        "refuse_encrypted_mount",
        lambda target: (_ for _ in ()).throw(HTTPException(status_code=403, detail="enc")),
    )
    assert svc._can_write(str(csv_file), str(sandbox), str(csv_file), alice) is False
    monkeypatch.setattr(svc, "refuse_encrypted_mount", lambda target: None)
    monkeypatch.setattr(svc.os, "access", lambda p, mode: False)
    assert svc._can_write(str(csv_file), str(sandbox), str(csv_file), alice) is False
    monkeypatch.setattr(svc.os, "access", os.access)

    # _list_docker_containers non-test path (success + error fallback)
    monkeypatch.delenv("TESTING", raising=False)
    monkeypatch.delenv("KIBOTO_TEST_MODE", raising=False)
    monkeypatch.setattr(
        svc.docker_client,
        "request",
        lambda method, path, timeout=3.0: (200, [{"Image": "collabora/code", "Names": ["/col"], "State": "running"}]),
    )
    assert len(svc._list_docker_containers()) == 1
    monkeypatch.setattr(
        svc.docker_client,
        "request",
        lambda method, path, timeout=3.0: (_ for _ in ()).throw(RuntimeError("no sock")),
    )
    assert svc._list_docker_containers() == []

    # Generic 500 error mapping on save & create
    monkeypatch.setattr(svc, "_atomic_write", lambda *a, **kw: (_ for _ in ()).throw(OSError(errno.EIO, "io")))
    with pytest.raises(HTTPException) as exc_s500:
        await api.put_docs_save(api.DocSaveRequest(path=str(csv_file), content="a,b\n"), principal=alice)
    assert exc_s500.value.status_code == 500
    with pytest.raises(HTTPException) as exc_c500:
        await api.post_docs_create(
            api.DocCreateRequest(folder=str(sandbox), name="err500", kind="doc"), principal=alice
        )
    assert exc_c500.value.status_code == 500


@pytest.mark.asyncio
async def test_csv_export_formula_neutralization_size_cap_and_readonly_user(sandbox: Path):
    viewer = _person("u-viewer", scopes=["shares:read"])

    # Formula/DDE payloads neutralized while pure finite signed numbers stay intact
    res = await api.post_docs_export_csv(
        api.ExportCsvRequest(
            name="Report.ksheet.json",
            rows=[
                ["Formula", "Signed", "Float", "PlusNum", "Expr", "At", "Tab"],
                ["=CMD|' /C calc'!A0", "-42", "-3.14", "+10", "-1+1", "@SUM(1,2)", "\tevil"],
            ],
        ),
        principal=viewer,
    )
    assert "'=CMD" in res.csv
    assert ",-42,-3.14,+10,'-1+1," in res.csv
    assert "'@SUM(1,2)" in res.csv
    assert "'\tevil" in res.csv

    # Oversized CSV export rejected with 413
    huge_cell = "x" * (svc.MAX_DOC_BYTES // 2 + 100)
    with pytest.raises(ApiError) as exc_big:
        await api.post_docs_export_csv(
            api.ExportCsvRequest(name="huge.csv", rows=[[huge_cell, huge_cell]]),
            principal=viewer,
        )
    assert exc_big.value.status_code == 413


@pytest.mark.asyncio
async def test_templates_registry_and_template_creation(sandbox: Path):
    alice = _person("u-alice")
    guest = _person("u-guest", role="guest", scopes=["shares:read"])

    with pytest.raises(HTTPException) as exc_guest:
        await api.get_docs_templates(principal=guest)
    assert exc_guest.value.status_code == 403

    all_tpls = await api.get_docs_templates(principal=alice)
    assert len(all_tpls.items) == 10
    doc_tpls = await api.get_docs_templates(kind="doc", principal=alice)
    assert [t.id for t in doc_tpls.items] == ["blank", "meeting_notes", "project_brief", "memo"]
    sheet_tpls = await api.get_docs_templates(kind="sheet", principal=alice)
    assert [t.id for t in sheet_tpls.items] == ["blank", "household_budget", "expense_invoice"]
    deck_tpls = await api.get_docs_templates(kind="deck", principal=alice)
    assert [t.id for t in deck_tpls.items] == ["blank", "project_update", "pitch_deck"]

    # Create with each rich template kind
    meeting = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Standup", kind="doc", template_id="meeting_notes"),
        principal=alice,
    )
    assert "- [ ]" in meeting.content
    assert "## Action Items" in meeting.content

    brief = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Roadmap", kind="doc", template_id="project_brief"),
        principal=alice,
    )
    assert "> [!IMPORTANT]" in brief.content

    memo = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Update", kind="doc", template_id="memo"),
        principal=alice,
    )
    assert "## Executive Summary" in memo.content

    budget = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Budget", kind="sheet", template_id="household_budget"),
        principal=alice,
    )
    assert budget.sheet is not None
    assert len(budget.sheet.sheets) == 2
    assert budget.sheet.sheets[0].name == "Monthly"
    assert budget.sheet.sheets[0].freeze_header is True
    assert budget.sheet.sheets[1].name == "Summary"
    assert budget.sheet.sheets[1].rows[1][1] == "=Monthly!B7"

    # CSV template falls back cleanly to flat 2D grid
    budget_csv = await api.post_docs_create(
        api.DocCreateRequest(
            folder=str(sandbox),
            name="BudgetFlat",
            kind="sheet",
            format_hint="csv",
            template_id="household_budget",
        ),
        principal=alice,
    )
    assert budget_csv.name == "BudgetFlat.csv"
    assert budget_csv.sheet is not None
    assert budget_csv.sheet.format == "csv"

    invoice = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Inv1", kind="sheet", template_id="expense_invoice"),
        principal=alice,
    )
    assert invoice.sheet is not None
    assert invoice.sheet.sheets[0].name == "Invoice"

    invoice_csv = await api.post_docs_create(
        api.DocCreateRequest(
            folder=str(sandbox),
            name="InvFlat",
            kind="sheet",
            format_hint="csv",
            template_id="expense_invoice",
        ),
        principal=alice,
    )
    assert invoice_csv.sheet is not None
    assert invoice_csv.sheet.format == "csv"

    update_deck = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Q2", kind="deck", template_id="project_update"),
        principal=alice,
    )
    assert update_deck.deck_theme == "default"
    assert update_deck.slides is not None
    assert any(":::col" in s for s in update_deck.slides)

    pitch = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Pitch", kind="deck", template_id="pitch_deck"),
        principal=alice,
    )
    assert pitch.deck_theme == "lagoon"
    assert pitch.slides is not None
    assert "kdeck:theme" not in pitch.slides[0]

    # Unknown or mismatched template_id rejected with 400
    with pytest.raises(HTTPException) as exc_mismatch:
        await api.post_docs_create(
            api.DocCreateRequest(folder=str(sandbox), name="Bad", kind="doc", template_id="household_budget"),
            principal=alice,
        )
    assert exc_mismatch.value.status_code == 400

    with pytest.raises(HTTPException) as exc_unknown:
        await api.post_docs_create(
            api.DocCreateRequest(folder=str(sandbox), name="Bad2", kind="deck", template_id="nonexistent"),
            principal=alice,
        )
    assert exc_unknown.value.status_code == 400


@pytest.mark.asyncio
async def test_multisheet_v2_formats_limits_and_csv_sheet_name(sandbox: Path):
    alice = _person("u-alice")

    # v1 file loads cleanly as single "Sheet 1"
    v1_file = sandbox / "legacy.ksheet.json"
    v1_file.write_text('{"version": 1, "rows": [["A", "B"], ["1", "2"]]}\n', encoding="utf-8")
    opened_v1 = await api.get_docs_open(path=str(v1_file), principal=alice)
    assert opened_v1.sheet is not None
    assert len(opened_v1.sheet.sheets) == 1
    assert opened_v1.sheet.sheets[0].name == "Sheet 1"
    assert opened_v1.sheet.rows == [["A", "B"], ["1", "2"]]

    # Save v2 multi-sheet workbook with formats, freeze_header, and duplicate sheet names deduplicated
    saved_v2 = await api.put_docs_save(
        api.DocSaveRequest(
            path=str(v1_file),
            active_sheet=1,
            sheets=[
                api.SheetTabPayload(
                    name="Sales",
                    rows=[["Item", "Total"], ["Desk", "250"]],
                    freeze_header=True,
                    formats={
                        "0:0": api.CellFormat(bold=True, align="left"),
                        "1:1": api.CellFormat(num="currency", align="right"),
                        "99:99": api.CellFormat(bold=True),  # out of bounds stripped
                        "bad": api.CellFormat(bold=True),  # invalid key stripped
                    },
                ),
                api.SheetTabPayload(
                    name="Sales",  # duplicate name deduplicated to "Sales (2)"
                    rows=[["Ref", "=Sales!B2"]],
                    freeze_header=False,
                    formats={"0:1": api.CellFormat(num="fixed2")},
                ),
            ],
            expected_etag=opened_v1.etag,
        ),
        principal=alice,
    )
    assert saved_v2.sheet is not None
    assert saved_v2.sheet.active_sheet == 1
    assert [s.name for s in saved_v2.sheet.sheets] == ["Sales", "Sales (2)"]
    assert saved_v2.sheet.sheets[0].freeze_header is True
    assert "0:0" in saved_v2.sheet.sheets[0].formats
    assert "99:99" not in saved_v2.sheet.sheets[0].formats
    assert saved_v2.sheet.rows == [["Ref", "=Sales!B2"]]

    # Saving CSV with sheets writes flat 2D CSV
    flat_csv = sandbox / "flat.csv"
    flat_csv.write_text("X,Y\n1,2\n", encoding="utf-8")
    saved_flat = await api.put_docs_save(
        api.DocSaveRequest(
            path=str(flat_csv),
            active_sheet=0,
            sheets=[api.SheetTabPayload(name="Tab", rows=[["K", "V"], ["a", "10"]])],
        ),
        principal=alice,
    )
    assert saved_flat.content == "K,V\na,10\n"

    # Bounds enforcement: >20 sheets and >100,000 total cells rejected with 413
    with pytest.raises(ApiError) as exc_tabs:
        svc.normalize_sheets_book([{"name": f"S{i}", "rows": [["1"]]} for i in range(svc.MAX_SHEETS_PER_BOOK + 1)])
    assert exc_tabs.value.status_code == 413

    with pytest.raises(ApiError) as exc_cells:
        big_tab = {"name": "Huge", "rows": [["x"] * 50 for _ in range(2500)]}
        svc.normalize_sheets_book([big_tab])
    assert exc_cells.value.status_code == 413

    with pytest.raises(ApiError) as exc_empty:
        svc.normalize_sheets_book([])
    assert exc_empty.value.status_code == 400

    # Export CSV with sheet_name
    exp = await api.post_docs_export_csv(
        api.ExportCsvRequest(name="Workbook.ksheet.json", sheet_name="Q2 Summary!", rows=[["A"], ["1"]]),
        principal=alice,
    )
    assert exp.filename == "Workbook-Q2 Summary.csv"


def test_deck_theme_extraction_and_allowlist():
    assert svc.extract_deck_theme("<!-- kdeck:theme=midnight -->\n\n# Hi") == "midnight"
    assert svc.extract_deck_theme("<!-- kdeck:theme=PAPER -->\n# Hi") == "paper"
    assert svc.extract_deck_theme("<!-- kdeck:theme=slate -->\n# Hi") == "slate"
    assert svc.extract_deck_theme("<!-- kdeck:theme=evil_theme -->\n# Hi") == "default"
    assert svc.extract_deck_theme("# Plain deck") == "default"
    assert svc.split_slides("<!-- kdeck:theme=lagoon -->\n\n# One\n\n---\n\n# Two") == ["# One", "# Two"]


@pytest.mark.asyncio
async def test_file_lifecycle_save_as_rename_and_delete_recent(sandbox: Path, tmp_path: Path):
    alice = _person("u-alice")
    bob = _person("u-bob")

    created = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Notes", kind="doc", content="# Original\n"),
        principal=alice,
    )

    # Save As to new file
    copy_doc = await api.post_docs_save_as(
        api.DocSaveAsRequest(
            folder=str(sandbox),
            name="Notes Copy",
            kind="doc",
            content="# Copy\n",
        ),
        principal=alice,
    )
    assert copy_doc.name == "Notes Copy.kdoc.md"
    assert copy_doc.content == "# Copy\n"

    # Save As collision returns 409 unless overwrite=True
    with pytest.raises(ApiError) as exc_col:
        await api.post_docs_save_as(
            api.DocSaveAsRequest(folder=str(sandbox), name="Notes Copy", kind="doc", content="# Updated\n"),
            principal=alice,
        )
    assert exc_col.value.status_code == 409

    overwritten = await api.post_docs_save_as(
        api.DocSaveAsRequest(
            folder=str(sandbox),
            name="Notes Copy",
            kind="doc",
            content="# Overwritten\n",
            overwrite=True,
        ),
        principal=alice,
    )
    assert overwritten.content == "# Overwritten\n"

    # Rename in place updates recent list and preserves content
    renamed = await api.post_docs_rename(
        api.DocRenameRequest(path=created.path, new_name="Renamed Notes"),
        principal=alice,
    )
    assert renamed.name == "Renamed Notes.kdoc.md"
    assert not os.path.exists(created.path)
    assert os.path.exists(renamed.path)
    recent_after_rename = await api.get_docs_recent(principal=alice)
    paths_after = [r.path for r in recent_after_rename.items]
    assert renamed.path in paths_after
    assert created.path not in paths_after

    # Same-name rename is a clean no-op
    noop = await api.post_docs_rename(
        api.DocRenameRequest(path=renamed.path, new_name="Renamed Notes.kdoc.md"),
        principal=alice,
    )
    assert noop.path == renamed.path

    # Rename refuses collision, dotfile, traversal, and symlink
    with pytest.raises(ApiError) as exc_rcol:
        await api.post_docs_rename(
            api.DocRenameRequest(path=renamed.path, new_name="Notes Copy"),
            principal=alice,
        )
    assert exc_rcol.value.status_code == 409

    for bad_name in (".hidden", "../escape", "sub/dir", ""):
        with pytest.raises(HTTPException) as exc_bad:
            await api.post_docs_rename(
                api.DocRenameRequest(path=renamed.path, new_name=bad_name or " "),
                principal=alice,
            )
        assert exc_bad.value.status_code == 400

    outside = tmp_path / "ext.md"
    outside.write_text("ext", encoding="utf-8")
    sym = sandbox / "sym.kdoc.md"
    sym.symlink_to(outside)
    with pytest.raises(HTTPException) as exc_sym:
        await api.post_docs_rename(api.DocRenameRequest(path=str(sym), new_name="Safe"), principal=alice)
    assert exc_sym.value.status_code == 403

    # DELETE /api/docs/recent is per-user isolated and never touches storage drives
    await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="Bob File", kind="doc", blank=True),
        principal=bob,
    )
    bob_before = await api.get_docs_recent(principal=bob)
    assert len(bob_before.items) == 1

    # Alice removing Bob's path does not affect Bob
    del_other = await api.delete_docs_recent(path=bob_before.items[0].path, principal=alice)
    assert del_other.removed is False
    assert len((await api.get_docs_recent(principal=bob)).items) == 1

    # Alice removing her own entry succeeds and second call returns removed=False
    del_own = await api.delete_docs_recent(path=renamed.path, principal=alice)
    assert del_own.removed is True
    del_again = await api.delete_docs_recent(path=renamed.path, principal=alice)
    assert del_again.removed is False


@pytest.mark.asyncio
async def test_review_regressions_security_csv_limits_and_rename_guard(sandbox: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice")
    guest = _person("u-guest", role="guest", scopes=["shares:read"])

    # 1. Guest rejected (403) on save-as, rename, and DELETE /recent
    with pytest.raises(HTTPException) as exc_g1:
        await api.post_docs_save_as(
            api.DocSaveAsRequest(folder=str(sandbox), name="g", kind="doc", content="x"),
            principal=guest,
        )
    assert exc_g1.value.status_code == 403

    with pytest.raises(HTTPException) as exc_g2:
        await api.post_docs_rename(
            api.DocRenameRequest(path=str(sandbox / "a.md"), new_name="b.md"),
            principal=guest,
        )
    assert exc_g2.value.status_code == 403

    with pytest.raises(HTTPException) as exc_g3:
        await api.delete_docs_recent(path=str(sandbox / "a.md"), principal=guest)
    assert exc_g3.value.status_code == 403

    # 2. Leading-whitespace & newline CSV neutralization
    assert svc.safe_csv_cell("  =CMD()") == "'  =CMD()"
    assert svc.safe_csv_cell("\n=1+1") == "'\n=1+1"
    assert svc.safe_csv_cell(" +10") == "' +10"
    assert svc.safe_csv_cell("  @SUM(1,2)") == "'  @SUM(1,2)"
    assert svc.safe_csv_cell("-42") == "-42"
    assert svc.safe_csv_cell("+3.5") == "+3.5"

    # 3. CRLF / backslash / traversal ExportCsvRequest.name and sheet_name sanitization
    exp = await api.post_docs_export_csv(
        api.ExportCsvRequest(
            name=r"..\..\evil\bad\r\n..name.ksheet.json",
            sheet_name=r"..\Tab..\r\nName..",
            rows=[["A"], ["1"]],
        ),
        principal=alice,
    )
    assert "/" not in exp.filename
    assert "\\" not in exp.filename
    assert "\r" not in exp.filename
    assert "\n" not in exp.filename
    assert ".." not in exp.filename
    assert exp.filename.endswith(".csv")

    # 4. Cross-kind extension bypass & cross-format sheet rename rejected (400)
    for bad_name, kind in (
        ("slides.kdeck.md", "doc"),
        ("book.ksheet.json", "doc"),
        ("data.csv", "doc"),
        ("note.kdoc.md", "sheet"),
        ("slides.kdeck.md", "sheet"),
        ("note.md", "deck"),
        ("book.csv", "deck"),
    ):
        with pytest.raises(HTTPException) as exc_ck:
            svc.ensure_extension(bad_name, kind)  # type: ignore[arg-type]
        assert exc_ck.value.status_code == 400

    csv_doc = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="SheetA", kind="sheet", format_hint="csv"),
        principal=alice,
    )
    with pytest.raises(HTTPException) as exc_cf:
        await api.post_docs_rename(
            api.DocRenameRequest(path=csv_doc.path, new_name="SheetA.ksheet.json"),
            principal=alice,
        )
    assert exc_cf.value.status_code == 400
    assert os.path.exists(csv_doc.path)

    with pytest.raises(HTTPException) as exc_ck_ren:
        await api.post_docs_rename(
            api.DocRenameRequest(path=csv_doc.path, new_name="SheetA.kdeck.md"),
            principal=alice,
        )
    assert exc_ck_ren.value.status_code == 400

    # 5. MAX_TOTAL_SHEET_CELLS enforced on ragged rows before padding allocation
    ragged = [["x"] * 60] + [["1"] for _ in range(1999)]  # 2000 * 60 = 120,000 > 100,000
    with pytest.raises(ApiError) as exc_rag:
        svc.normalize_sheet_rows(ragged)
    assert exc_rag.value.status_code == 413

    # 6. rename_document observes ransomware_guard with kind="rename" and new_path
    observed: list[tuple[str, str, str]] = []

    class _FakeGuard:
        def observe(self, kind: str, path: str, user: str = "", ip: str = "", new_path: str = "") -> bool:
            observed.append((kind, path, new_path))
            return False

    from backend.services import ransomware_guard as rg

    monkeypatch.setattr(rg, "get_guard", lambda: _FakeGuard())
    monkeypatch.setattr(svc, "_observe_rename", _ORIG_OBSERVE_RENAME)
    doc_for_guard = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="GuardDoc", kind="doc", blank=True),
        principal=alice,
    )
    renamed_guard = await api.post_docs_rename(
        api.DocRenameRequest(path=doc_for_guard.path, new_name="GuardDocRenamed"),
        principal=alice,
    )
    assert observed == [("rename", doc_for_guard.path, renamed_guard.path)]

    # 7. Non-clobbering os.link race maps FileExistsError -> 409 and falls back on EOPNOTSUPP
    race_doc = await api.post_docs_create(
        api.DocCreateRequest(folder=str(sandbox), name="RaceDoc", kind="doc", blank=True),
        principal=alice,
    )
    monkeypatch.setattr(svc.os, "link", lambda s, d: (_ for _ in ()).throw(FileExistsError("exists")))
    with pytest.raises(ApiError) as exc_race:
        await api.post_docs_rename(
            api.DocRenameRequest(path=race_doc.path, new_name="RaceTarget"),
            principal=alice,
        )
    assert exc_race.value.status_code == 409

    monkeypatch.setattr(
        svc.os,
        "link",
        lambda s, d: (_ for _ in ()).throw(OSError(errno.EOPNOTSUPP, "no hardlinks")),
    )
    fallback_renamed = await api.post_docs_rename(
        api.DocRenameRequest(path=race_doc.path, new_name="RaceFallback"),
        principal=alice,
    )
    assert fallback_renamed.name == "RaceFallback.kdoc.md"


@pytest.mark.asyncio
async def test_docs_reaudit_csv_excel_compat_unsupported_ext_and_default_folder(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
):
    alice = _person("u-alice", username="alice")

    # 1. Unsupported extensions rejected with 415 on open_document
    py_file = sandbox / "script.py"
    py_file.write_text("print('hi')\n", encoding="utf-8")
    with pytest.raises(ApiError) as exc_unsup:
        await api.get_docs_open(path=str(py_file), principal=alice)
    assert exc_unsup.value.status_code == 415
    assert exc_unsup.value.error == "unsupported_doc_type"

    # 2. Excel CSV with UTF-8 BOM + semicolon delimiter auto-detected
    semi_csv = sandbox / "budget_eu.csv"
    semi_csv.write_bytes("\ufeffArtikel;Betrag\r\nMiete;1200\r\nStrom;85\r\n".encode("utf-8"))
    opened_semi = await api.get_docs_open(path=str(semi_csv), principal=alice)
    assert opened_semi.sheet is not None
    assert opened_semi.sheet.delimiter == ";"
    assert opened_semi.sheet.rows[0][:2] == ["Artikel", "Betrag"]
    assert opened_semi.sheet.rows[1][:2] == ["Miete", "1200"]

    # 3. Windows-1252 / Latin-1 fallback works on CSV (while .md stays strict UTF-8)
    win1252_csv = sandbox / "cafes.csv"
    win1252_csv.write_bytes("Name;Preis\r\nCaf\xe9;4,50\x80\r\n".encode("latin-1"))
    opened_win = await api.get_docs_open(path=str(win1252_csv), principal=alice)
    assert opened_win.sheet is not None
    assert opened_win.sheet.rows[1][0] == "Café"

    # 4. /status returns default_folder without touching disk, and create auto-creates Documents inside home
    alice_home = sandbox / "homes" / "alice"
    alice_home.mkdir(parents=True, exist_ok=True)
    from backend.services import user_spaces

    monkeypatch.setattr(user_spaces, "home_of", lambda _u: str(alice_home))
    status = await api.get_docs_status(principal=alice)
    assert status.default_folder == str(alice_home / "Documents")
    assert not (alice_home / "Documents").exists()  # /status never touches disk

    created = await api.post_docs_create(
        api.DocCreateRequest(folder=status.default_folder, name="QuickStart", kind="doc", blank=True),
        principal=alice,
    )
    assert (alice_home / "Documents" / "QuickStart.kdoc.md").is_file()
    assert created.path.endswith("QuickStart.kdoc.md")
