"""Regression tests for Batch 5.4b Pass 2 (r578) structural debt burn-down."""

from __future__ import annotations

import asyncio
import types
from unittest.mock import patch

import pytest

from backend import docker_client as core_dc
from backend.api import system as system_api
from backend.hardware import disks
from backend.services import app_catalog
from backend.services import docker_client as svc_dc


def test_docker_client_core_module_alias():
    assert svc_dc is core_dc
    assert callable(core_dc.request) and callable(core_dc.call)


def test_fetch_manifest_raw_text_validation_and_fetch():
    assert app_catalog._fetch_manifest_raw_text(None, "  {}  ") == "{}"
    with pytest.raises(ValueError, match="Either"):
        app_catalog._fetch_manifest_raw_text(None, None)
    with pytest.raises(ValueError, match="empty"):
        app_catalog._fetch_manifest_raw_text(None, "   ")
    with pytest.raises(ValueError, match="http"):
        app_catalog._fetch_manifest_raw_text("ftp://example.com/a.json", None)

    with patch("backend.services.safe_fetch.safe_fetch", return_value=(200, {}, b'{"id":"demo"}')):
        assert app_catalog._fetch_manifest_raw_text("https://example.com/app.json", None) == '{"id":"demo"}'
    with patch("backend.services.safe_fetch.safe_fetch", return_value=(404, {}, b"nope")):
        with pytest.raises(ValueError, match="HTTP 404"):
            app_catalog._fetch_manifest_raw_text("https://example.com/missing.json", None)


def test_probe_active_smart_output_standby_and_normal():
    standby_res = types.SimpleNamespace(returncode=2, stdout="Device is in STANDBY mode", stderr="")
    with patch.object(disks.smart_read, "run", return_value=standby_res):
        st, doc, raw = disks._probe_active_smart_output("/dev/sda", "sat", False)
    assert (st, doc, raw) == (True, None, "")

    ok_json = types.SimpleNamespace(returncode=0, stdout='{"smart_status": {"passed": true}}', stderr="")
    ok_raw = types.SimpleNamespace(returncode=0, stdout="Self-test passed", stderr="")
    with patch.object(disks.smart_read, "run", side_effect=[ok_json, ok_raw]) as run:
        st, doc, raw = disks._probe_active_smart_output("/dev/nvme0", "nvme", True)
    assert st is False and doc == {"smart_status": {"passed": True}} and raw == ""
    assert run.call_count == 1  # the JSON answer is enough: one smartctl run per poll (B15)

    no_json = types.SimpleNamespace(returncode=0, stdout="", stderr="")
    with patch.object(disks.smart_read, "run", side_effect=[no_json, ok_raw]) as run:
        st, doc, raw = disks._probe_active_smart_output("/dev/nvme0", "nvme", True)
    assert st is False and doc is None and "Self-test passed" in raw and run.call_count == 2

    with patch.object(disks.smart_read, "run", side_effect=[OSError("err1"), OSError("err2")]):
        st, doc, raw = disks._probe_active_smart_output("/dev/nvme0", "nvme", True)
    assert st is False and doc is None and "err2" in raw


def test_check_edge_channel_update_success_and_fallback():
    class _FakeResp:
        def __init__(self, code, payload):
            self.status_code = code
            self._payload = payload

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, resp=None, err=None):
            self._resp = resp
            self._err = err

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *_a, **_kw):
            if self._err:
                raise self._err
            return self._resp

    ok_resp = _FakeResp(
        200,
        {
            "sha": "abcdef1234567890",
            "commit": {"message": "Feat: polish\ndetails", "author": {"name": "dev", "date": "2026-11-29T00:00:00Z"}},
        },
    )
    with patch("httpx.AsyncClient", return_value=_FakeClient(resp=ok_resp)):
        res = asyncio.run(system_api._check_edge_channel_update({}, "1111111", 1000.0))
    assert res["update_available"] is True and res["latest_version"] == "abcdef1"

    with patch("httpx.AsyncClient", return_value=_FakeClient(err=RuntimeError("offline"))):
        fb = asyncio.run(system_api._check_edge_channel_update({}, "1111111", 2000.0))
    assert fb["update_available"] is False and fb["error"] == "offline"
