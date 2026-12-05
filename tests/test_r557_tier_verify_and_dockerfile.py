"""Regression tests for Batch 1.4 (r557): tier_mover SHA-256 verification & Dockerfile layer dedup."""

from __future__ import annotations

import errno
import os
from pathlib import Path

from backend.services import tier_mover


def test_tier_mover_verifies_sha256_and_preserves_user_xattr(tmp_path: Path) -> None:
    fast = tmp_path / "fast"
    slow = tmp_path / "slow"
    fast.mkdir()
    slow.mkdir()
    src = fast / "video.bin"
    payload = b"kiboto-tier-data-" * 4096
    src.write_bytes(payload)
    xattr_supported = False
    try:
        os.setxattr(src, "user.kiboto.tag", b"family")
        xattr_supported = True
    except OSError as e:
        if e.errno not in (errno.ENOTSUP, errno.EPERM, errno.EACCES):
            raise

    status, moved = tier_mover.move_one(str(fast), str(slow), "video.bin", keep_free=0)
    assert status == "moved"
    assert moved == len(payload)
    assert not src.exists()
    dst = slow / "video.bin"
    assert dst.read_bytes() == payload
    if xattr_supported:
        assert os.getxattr(dst, "user.kiboto.tag") == b"family"


def test_tier_mover_aborts_and_keeps_source_on_checksum_mismatch(monkeypatch, tmp_path: Path) -> None:
    fast = tmp_path / "fast"
    slow = tmp_path / "slow"
    fast.mkdir()
    slow.mkdir()
    src = fast / "important.dat"
    src.write_bytes(b"original-bytes")

    monkeypatch.setattr(
        tier_mover, "_hash_at", lambda dir_fd, name, **_kw: "0" * 64 if name.endswith(tier_mover.PART) else "1" * 64
    )
    status, moved = tier_mover.move_one(str(fast), str(slow), "important.dat", keep_free=0)
    assert status == "corrupt"
    assert moved == 0
    assert src.exists() and src.read_bytes() == b"original-bytes"
    assert not (slow / "important.dat").exists()
    assert not (slow / ("important.dat" + tier_mover.PART)).exists()


def test_dockerfile_deduplicates_playwright_node_in_single_run() -> None:
    df = Path("Dockerfile").read_text(encoding="utf-8")
    assert "--mount=type=bind,from=node:" in df
    assert "pip uninstall -y playwright" in df
    assert "COPY --from=node:" not in df
