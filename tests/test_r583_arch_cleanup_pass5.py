"""Regression tests for r583 architectural cleanup (5 decomposed long functions)."""

from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.asyncio
async def test_remotes_mobile_oauth_page_templates():
    from backend.api import remotes

    resp_404 = await remotes.get_mobile_oauth_page("nonexistent-sid", MagicMock(headers={}))
    assert resp_404.status_code == 404
    assert "This sign-in has ended" in resp_404.body.decode()

    remotes._ACTIVE_OAUTH_SESSIONS["sid-r583"] = {
        "provider_type": "onedrive",
        "auth_url": "https://login.example.com/oauth",
    }
    try:
        resp_ok = await remotes.get_mobile_oauth_page("sid-r583", MagicMock(headers={"accept-language": "de"}))
        assert resp_ok.status_code == 200
        body = resp_ok.body.decode()
        assert "Microsoft OneDrive verbinden" in body and 'lang="de"' in body
        assert "https://login.example.com/oauth" in body
    finally:
        remotes._ACTIVE_OAUTH_SESSIONS.pop("sid-r583", None)


def test_storage_chassis_detection_helpers():
    from backend.hardware import storage

    assert storage._match_dt_chassis_model("", 4) is None
    assert storage._match_dt_chassis_model("zettlab wy110 d4", 4) == "d4"
    assert storage._match_dt_chassis_model("zettlab wy140 d8u", 4) == "d8u"
    assert storage._match_dt_chassis_model("zettlab wy120 d6u", 8) == "d8u"

    assert storage._match_dmi_chassis_model("aoostar wtr pro", "wtr pro", "", "", 4) == ("d4", False)
    assert storage._match_dmi_chassis_model("zettlab wy140", "d8u", "", "", 8) == ("d8u", False)
    assert storage._match_dmi_chassis_model("zettlab wy120", "d6u", "", "", 8) == ("d8u", False)
    assert storage._match_dmi_chassis_model("generic pc", "pc", "", "", 2) == (None, False)

    with patch.object(storage, "_unraid_reports_d8u", return_value=False):
        assert storage._match_dmi_chassis_model("zettlab wy120", "d6u", "", "", 4) == ("d6u", True)


def test_weather_test_mode_helper():
    from backend.services.chat_web_tools import _test_mode_weather_response

    ambig = _test_mode_weather_response("Santo Domingo")
    assert ambig["is_ambiguous"] is True
    assert len(ambig["candidates"]) == 2

    cl = _test_mode_weather_response("Santo Domingo, Chile")
    assert cl["is_ambiguous"] is False
    assert cl["country"] == "Chile"


def test_chat_synthesis_education_helper():
    from backend.services.chat_synthesis import _synthesize_education_paragraph

    p1 = _synthesize_education_paragraph(
        "where did ada study",
        "Ada Lovelace",
        [{"snippet": "Ada Lovelace studied mathematics and attended private tutoring at university level in London."}],
        "",
    )
    assert "Ada Lovelace" in p1
    assert "[1]" in p1

    p2 = _synthesize_education_paragraph(
        "where did ada study",
        "Ada Lovelace",
        [{"snippet": "Short bio note."}],
        "Direct note.",
    )
    assert "Regarding education" in p2


def test_files_browse_helpers(tmp_path):
    from backend.api.files import browse

    (tmp_path / "docs").mkdir()
    (tmp_path / ".RecycleBin").mkdir()
    principal = MagicMock(username="alice")

    def ensure_home(username, quota_bytes=0):  # made as every home is (OS9-FILESMEDIA-16)
        (tmp_path / username).mkdir()

    with patch("backend.services.user_spaces.ensure_home", ensure_home):
        use_scandir, entries = browse._scan_local_dir_entries(str(tmp_path), True, False, principal)
    assert use_scandir is True
    names = [e.name for e in entries]
    assert "alice" in names
    assert ".RecycleBin" not in names

    with patch.object(
        browse,
        "_scan_remote_dir_isolated",
        return_value=[
            {"name": "alice", "path": "/mnt/remotes/x/alice", "is_dir": True},
            {"name": "bob", "path": "/mnt/remotes/x/bob", "is_dir": True},
        ],
    ):
        remote_items = browse._browse_remote_entries("/mnt/remotes/x", False, True, False, principal)
    assert [i["name"] for i in remote_items] == ["alice"]
    assert remote_items[0]["mode"] == "0755"
