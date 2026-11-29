"""Regression tests for r548 user-script isolation and host-door hardening."""

from __future__ import annotations

import os
import threading
from pathlib import Path

from backend.services import host_door


def test_rotate_audit_rotates_regular_files_and_skips_symlinks(tmp_path: Path) -> None:
    log = tmp_path / "door-audit.log"
    assert host_door._rotate_audit(str(log), max_bytes=16) is False

    log.write_text("small", encoding="utf-8")
    assert host_door._rotate_audit(str(log), max_bytes=16) is False

    log.write_text("x" * 32, encoding="utf-8")
    assert host_door._rotate_audit(str(log), max_bytes=16, backups=2) is True
    assert not log.exists()
    assert (tmp_path / "door-audit.log.1").read_text(encoding="utf-8") == "x" * 32

    log.write_text("y" * 32, encoding="utf-8")
    assert host_door._rotate_audit(str(log), max_bytes=16, backups=2) is True
    assert (tmp_path / "door-audit.log.1").read_text(encoding="utf-8") == "y" * 32
    assert (tmp_path / "door-audit.log.2").read_text(encoding="utf-8") == "x" * 32

    # Symlink must never be rotated
    target = tmp_path / "other.txt"
    target.write_text("z" * 64, encoding="utf-8")
    link = tmp_path / "link.log"
    link.symlink_to(target)
    assert host_door._rotate_audit(str(link), max_bytes=16) is False
    assert target.exists()

    # Rotate OSError returns False cleanly
    log.write_text("w" * 32, encoding="utf-8")
    real_replace = os.replace
    try:
        os.replace = lambda a, b: (_ for _ in ()).throw(OSError("rofs"))  # type: ignore[assignment]
        assert host_door._rotate_audit(str(log), max_bytes=16) is False
    finally:
        os.replace = real_replace


def test_serve_bounded_always_releases_semaphore(monkeypatch) -> None:
    sem = threading.BoundedSemaphore(1)
    sem.acquire()
    called = []

    def _fake_serve_one(conn, uids):
        called.append((conn, uids))

    monkeypatch.setattr(host_door, "_serve_one", _fake_serve_one)
    host_door._serve_bounded("fake-conn", {0}, sem)  # type: ignore[arg-type]
    assert called == [("fake-conn", {0})]
    # Semaphore must be free again
    assert sem.acquire(blocking=False) is True
    sem.release()

    # Even if _serve_one raises, semaphore is released
    def _boom(conn, uids):
        raise RuntimeError("boom")

    monkeypatch.setattr(host_door, "_serve_one", _boom)
    sem.acquire()
    try:
        host_door._serve_bounded("fake-conn", {0}, sem)  # type: ignore[arg-type]
    except RuntimeError:
        pass
    assert sem.acquire(blocking=False) is True
    sem.release()


def test_serve_runs_bounded_round_on_unix_socket(tmp_path: Path, monkeypatch) -> None:
    import socket

    sock_path = tmp_path / "door.sock"
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    monkeypatch.setattr(host_door, "allowed_uids", lambda: {0, os.getuid()})

    t = threading.Thread(target=host_door.serve, args=(str(sock_path), 1), daemon=True)
    t.start()
    import time

    reply = b""
    for _ in range(100):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
                c.connect(str(sock_path))
                c.sendall(b'{"op": "no.such.op", "args": {}}\n')
                reply = c.recv(4096)
                break
        except (FileNotFoundError, ConnectionRefusedError):
            time.sleep(0.02)
    t.join(timeout=3)
    assert b'"ok": false' in reply
