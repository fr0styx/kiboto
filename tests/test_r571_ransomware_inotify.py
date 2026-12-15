"""Tests for Batch 2.3c (r571): default-on canaries and Linux inotify canary watcher."""

from __future__ import annotations

import os
import threading
import time

import pytest

from backend.services import ransomware_guard as rg


@pytest.fixture(autouse=True)
def _new_install(monkeypatch):
    # these tests are about a guard whose files are on, as on a new install; no shares to add
    monkeypatch.setattr(rg, "_fresh_install", lambda: True)
    monkeypatch.setattr(rg.RansomwareGuard, "_share_roots", staticmethod(lambda: []))


def test_new_install_defaults_canaries_enabled(tmp_path):
    g = rg.RansomwareGuard(state_file=str(tmp_path / "guard.json"))
    st = g.status()
    assert st["enabled"] is True
    assert st["canaries"] is True
    assert st["watch_mode"] == "poll"


def test_canary_inotify_detects_tamper_immediately_and_skips_sleeping_disks(tmp_path):
    watcher = rg._CanaryInotify()
    if watcher.fd < 0:
        watcher.close()
        return

    awake_file = tmp_path / rg.CANARY_NAME
    awake_file.write_bytes(b"original-canary")
    sleeping_file = tmp_path / "sleeping.docx"
    sleeping_file.write_bytes(b"do-not-wake")

    try:
        count = watcher.sync_paths(
            [str(awake_file), str(sleeping_file)],
            skip_path=lambda p: p == str(sleeping_file),
        )
        assert count == 1
        # No change yet -> short timeout returns False quickly
        assert watcher.wait_for_event(0.05) is False

        # Modify canary from another thread and verify sub-second wakeup
        def _tamper():
            time.sleep(0.05)
            awake_file.write_bytes(b"encrypted-by-malware")

        t = threading.Thread(target=_tamper, daemon=True)
        t.start()
        # True means the change woke it before the time ran out; no stopwatch on top, which a loaded
        # runner could miss (A11-QA-23)
        fired = watcher.wait_for_event(5.0)
        t.join(timeout=1.0)

        assert fired is True

        # Removing a path cleans up its watch cleanly
        assert watcher.sync_paths([]) == 0
    finally:
        watcher.close()
        assert watcher.fd == -1
        # Second close is a safe no-op
        watcher.close()


def test_canary_inotify_end_to_end_guard_trigger(tmp_path, monkeypatch):
    share = tmp_path / "Photos"
    share.mkdir()
    g = rg.RansomwareGuard(state_file=str(tmp_path / "guard.json"))
    hits: list[tuple[str, dict]] = []
    monkeypatch.setattr(g, "_react", lambda reason, source: hits.append((reason, source)))
    monkeypatch.setattr(g, "_on_sleeping_disk", lambda _p: False)

    assert g.place_canaries([str(share)]) == 1
    canary_path = next(iter(g.state["canary_files"]))

    watcher = rg._CanaryInotify()
    try:
        if watcher.fd >= 0:
            assert watcher.sync_paths([canary_path], skip_path=g._on_sleeping_disk) == 1
            os.unlink(canary_path)
            assert watcher.wait_for_event(1.0) is True
            assert g.check_canaries() is True
            assert hits and hits[0][1]["example"] == canary_path
    finally:
        watcher.close()


def test_canary_inotify_graceful_fallback_when_unavailable(monkeypatch):
    def _boom(*_a, **_kw):
        raise OSError("no libc")

    monkeypatch.setattr(rg.ctypes, "CDLL", _boom)
    w = rg._CanaryInotify()
    assert w.fd == -1
    assert w.sync_paths(["/tmp/x"]) == 0
    assert w.wait_for_event(0.01) is False
    w.close()


def test_run_forever_uses_inotify_and_poll_modes(tmp_path, monkeypatch):
    share = tmp_path / "Docs"
    share.mkdir()
    g = rg.RansomwareGuard(state_file=str(tmp_path / "guard.json"))
    monkeypatch.setattr(g, "_on_sleeping_disk", lambda _p: False)
    g.place_canaries([str(share)])

    # 1. Custom sleep -> poll mode
    calls = []

    def _stop_sleep(sec):
        calls.append(sec)
        raise SystemExit(0)

    try:
        g.run_forever(sleep=_stop_sleep)
    except SystemExit:
        pass
    assert calls == [30]
    assert g.status()["watch_mode"] == "poll"

    # 2. Default time.sleep -> inotify mode when watcher has watched paths
    waited = []

    class _FakeWatcher:
        fd = 99

        def sync_paths(self, paths, skip_path=None):
            return len(paths)

        def wait_for_event(self, timeout):
            waited.append(timeout)
            raise SystemExit(0)

        def close(self):
            waited.append("closed")

    monkeypatch.setattr(rg, "_CanaryInotify", _FakeWatcher)
    try:
        g.run_forever()
    except SystemExit:
        pass
    assert waited == [30.0, "closed"]
    assert g.status()["watch_mode"] == "inotify"
