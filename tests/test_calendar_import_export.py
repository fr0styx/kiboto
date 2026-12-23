"""Regression tests for Calendar .ics import (body & NAS file) and scoped/shared export."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.api import calendar as cal_api
from backend.auth import AuthenticatedPrincipal
from backend.services import calendar_store as cs


def _person(uid: str = "u-alice", role: str = "share_user", scopes: list[str] | None = None) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {
            "user_id": uid,
            "username": uid,
            "role_id": role,
            "scopes": scopes or ["shares:read", "shares:user_write"],
            "auth_type": "session",
        }
    )


SAMPLE_ICS = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Test//EN\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:ev-import-1@example.org\r\n"
    "DTSTART:20260615T100000Z\r\n"
    "DTEND:20260615T110000Z\r\n"
    "SUMMARY:Imported Meeting\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VTODO\r\n"
    "UID:todo-import-1@example.org\r\n"
    "SUMMARY:Bring Snacks\r\n"
    "END:VTODO\r\n"
    "END:VCALENDAR\r\n"
)


@pytest.mark.asyncio
async def test_calendar_import_and_shared_export(tmp_path: Path, monkeypatch):
    data_file = tmp_path / "calendar.json"
    monkeypatch.setattr(cs, "DATA_FILE", str(data_file))
    monkeypatch.setattr(cs, "_ensure_users_cached", lambda: None, raising=False)
    monkeypatch.setattr(
        cs,
        "people",
        lambda: [{"id": "u-alice", "name": "Alice", "kind": "adult", "admin": True}],
    )
    monkeypatch.setattr(cs, "names", lambda: {"u-alice": "Alice"})

    alice = _person("u-alice", role="admin", scopes=["*"])

    # 1. Import into personal calendar
    imp = await cal_api.import_calendar_ics(cal_api.IcsImportIn(ics=SAMPLE_ICS), principal=alice)
    assert imp["events"] == 1
    assert imp["tasks"] == 1
    assert imp["already"] == 0

    # Re-importing deduplicates by UID
    imp2 = await cal_api.import_calendar_ics(cal_api.IcsImportIn(ics=SAMPLE_ICS), principal=alice)
    assert imp2["events"] == 0
    assert imp2["tasks"] == 0
    assert imp2["already"] == 2

    # 2. Import into Family shared calendar and export specifically Family
    family = cs.transact(lambda s: dict(cs.family_of(s)))
    imp_fam = await cal_api.import_calendar_ics(
        cal_api.IcsImportIn(ics=SAMPLE_ICS, calendar_id=family["id"]),
        principal=alice,
    )
    assert imp_fam["events"] == 1
    assert imp_fam["calendar_id"] == family["id"]

    exp_fam = await cal_api.export_calendar_ics(calendar_id=family["id"], principal=alice)
    body = exp_fam.body.decode("utf-8")
    assert "Imported Meeting" in body
    assert exp_fam.headers["x-content-type-options"] == "nosniff"

    # Export 'all' includes both personal and family
    exp_all = await cal_api.export_calendar_ics(calendar_id="all", principal=alice)
    assert "Imported Meeting" in exp_all.body.decode("utf-8")

    # Unknown calendar_id returns 404
    with pytest.raises(HTTPException) as exc_nf:
        await cal_api.export_calendar_ics(calendar_id="no-such-cal", principal=alice)
    assert exc_nf.value.status_code == 404

    # 3. Import from NAS file via POST /api/calendar/import-file
    share_dir = tmp_path / "share"
    share_dir.mkdir()
    ics_file = share_dir / "invite.ics"
    ics_file.write_text(
        SAMPLE_ICS.replace("ev-import-1", "ev-file-1").replace("todo-import-1", "todo-file-1"),
        encoding="utf-8",
    )
    import backend.config as cfg
    import backend.services.path_access as pa

    monkeypatch.setattr(cfg, "ALLOWED_BROWSE_ROOTS", [str(share_dir)])
    monkeypatch.setattr(pa, "check_user_path_access", lambda path, principal, write=False: None)
    imp_file = await cal_api.import_calendar_ics_file(
        cal_api.IcsImportFileIn(path=str(ics_file)),
        principal=alice,
    )
    assert imp_file["events"] == 1
    assert imp_file["tasks"] == 1
