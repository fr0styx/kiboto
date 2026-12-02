"""Regression tests for Batch 0 P0 security, AI pack lifecycle, and slot-leak hotfixes."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest


def test_app_folders_archive_uses_fchown(monkeypatch, tmp_path):
    from backend.services import app_folders_root as afr

    app_dir = tmp_path / "myapp"
    app_dir.mkdir()
    (app_dir / "data.txt").write_text("ok", encoding="utf-8")
    part_file = tmp_path / "out.tar"

    fchown_calls = []
    orig_fchown = os.fchown

    def fake_fchown(fd, uid, gid):
        fchown_calls.append((fd, uid, gid))

    monkeypatch.setattr(afr, "app_folder", lambda f: str(app_dir))
    monkeypatch.setattr(afr, "_part_path", lambda p: str(part_file))
    monkeypatch.setattr(afr, "_owner_of", lambda p: (1000, 1000))
    monkeypatch.setattr(os, "fchown", fake_fchown)
    monkeypatch.setattr(
        os, "chown", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("path chown must not be used"))
    )
    assert orig_fchown is not None

    out = afr.archive_here(str(app_dir), "out.tar")
    assert out.get("bytes", out.get("size", 0)) > 0
    assert len(fchown_calls) == 1 and fchown_calls[0][1:] == (1000, 1000)


def test_ssh_admin_write_safely_uses_fchown_fchmod(monkeypatch, tmp_path):
    from backend.services import ssh_admin

    target = tmp_path / "authorized_keys"
    fchown_calls = []
    fchmod_calls = []
    monkeypatch.setattr(os, "fchown", lambda fd, u, g: fchown_calls.append((u, g)))
    monkeypatch.setattr(os, "fchmod", lambda fd, m: fchmod_calls.append(m))
    monkeypatch.setattr(os, "chown", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("path chown forbidden")))
    monkeypatch.setattr(os, "chmod", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("path chmod forbidden")))

    ssh_admin._write_safely(str(target), "ssh-ed25519 AAAA test\n", 0o600, 1001, 1001)
    assert target.read_text(encoding="utf-8") == "ssh-ed25519 AAAA test\n"
    assert fchown_calls == [(1001, 1001)]
    assert fchmod_calls == [0o600]


def test_ai_pack_in_use_checks_embedding_host(monkeypatch):
    from backend.services import ai_pack

    monkeypatch.setattr(ai_pack, "base_url", lambda: "http://kiboto-ai:8000")
    assert ai_pack.in_use({"llm_endpoint": "http://ollama:11434", "embedding_host": "http://kiboto-ai:8000/v3"})
    assert ai_pack.in_use({"llm_endpoint": "http://kiboto-ai:8000/v1", "embedding_host": ""})
    assert not ai_pack.in_use({"llm_endpoint": "http://ollama:11434", "embedding_host": "http://ollama:11434"})


def test_ai_pack_idle_tick_checks_real_gpu_queue_running_schema(monkeypatch):
    from backend.services import ai_pack, gpu_queue

    monkeypatch.setattr(ai_pack, "in_use", lambda cfg: True)
    monkeypatch.setattr(ai_pack, "pack_name", lambda: "kiboto-ai")
    monkeypatch.setattr(ai_pack, "_ours_running", lambda: (True, True))
    monkeypatch.setattr(ai_pack, "_LAST_USE", {"at": 0.0})
    stopped = []
    monkeypatch.setattr(ai_pack, "_docker", lambda m, p: stopped.append((m, p)) or (204, {}))

    monkeypatch.setattr(
        gpu_queue, "snapshot", lambda: {"running": {"chat": 1, "search": 0}, "waits": 0, "waited_secs": 0.0}
    )
    assert ai_pack.idle_tick({"idle_unload_minutes": 1}, indexing=False, clock=lambda: 9999.0) is False
    assert stopped == []

    monkeypatch.setattr(
        gpu_queue, "snapshot", lambda: {"running": {"chat": 0, "search": 0}, "waits": 0, "waited_secs": 0.0}
    )
    assert ai_pack.idle_tick({"idle_unload_minutes": 1}, indexing=False, clock=lambda: 9999.0) is True
    assert len(stopped) == 1


def test_ai_pack_ours_running_does_not_mark_models_ready(monkeypatch):
    from backend.services import ai_pack

    monkeypatch.setattr(ai_pack, "_RUNNING", {"at": 0.0, "value": False})
    monkeypatch.setattr(ai_pack, "pack_name", lambda: "kiboto-ai")
    monkeypatch.setattr(
        ai_pack,
        "_docker",
        lambda m, p: (
            200,
            {"Config": {"Labels": {ai_pack._label("kiboto-ai"): "1"}}, "State": {"Running": True}},
        ),
    )
    ours, running = ai_pack._ours_running()
    assert ours is True and running is True
    assert ai_pack._RUNNING["value"] is False


@pytest.mark.asyncio
async def test_ai_apps_stream_releases_slot_on_unexpected_error(monkeypatch):
    from backend.api import ai_apps as api_ai_apps
    from backend.services import ai_apps as svc_ai_apps

    released = []

    class FakeSlot:
        def __init__(self, key):
            self.key = key

        def release(self):
            released.append(self.key)

    def broken_stream(_body):
        raise RuntimeError("boom")
        yield b""  # pragma: no cover

    monkeypatch.setattr(svc_ai_apps, "Slot", FakeSlot)
    monkeypatch.setattr(svc_ai_apps, "chat_stream", broken_stream)
    monkeypatch.setattr(svc_ai_apps, "chat_body", lambda b, m: b)

    req = MagicMock()

    async def _json():
        return {"stream": True, "messages": [{"role": "user", "content": "hi"}]}

    req.json = _json
    principal = MagicMock()
    principal.username = "alice"
    principal.token_id = "tok-1"

    with pytest.raises(RuntimeError, match="boom"):
        await api_ai_apps.openai_chat(req, principal)
    assert len(released) == 1
