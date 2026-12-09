"""filesfix-a: a copy or move that fails for some items says why in plain words, with a code the page
words in its language, and never a system path ("[Errno 20] Not a directory: '/mnt/...'" reached
the person); the task counts how many items failed."""

import errno
import time
from unittest.mock import patch

from backend.services import fs_transfer as ft


def _finished(task_id, tries=500):
    """The task once it ended (a transfer runs in its own thread)."""
    for _ in range(tries):
        info = ft.transfer_manager.get_task(task_id)
        if info and info["status"] in ("completed", "failed", "cancelled"):
            return info
        time.sleep(0.02)
    raise AssertionError("task did not finish")


def test_plain_error_words_without_paths():
    said = ft.plain_error(PermissionError(errno.EACCES, "Permission denied", "/mnt/user/Films/a.mkv"))
    assert said == {"code": "no_permission", "error": "Kiboto may not write there"}
    assert ft.plain_error(OSError(errno.ENOSPC, "No space left", "/mnt/disk1/x"))["code"] == "full"
    assert ft.plain_error(OSError(errno.ENOTDIR, "Not a directory", "/a/b"))["code"] == "gone"
    assert ft.plain_error(RuntimeError("odd")) == {"code": "other", "error": "It could not be copied or moved"}
    assert ft.said_error(OSError(errno.EROFS, "Read-only file system", "/mnt/x")) == "The drive is read-only"
    assert ft.said_error(ValueError("Unsupported archive")) == "Unsupported archive"


def test_failed_items_carry_a_code_and_no_path(tmp_path):
    (tmp_path / "src").mkdir()
    for name in ("ok.txt", "bad.txt"):
        (tmp_path / "src" / name).write_bytes(b"1")
    real = ft._file_with_sidecars

    def refuse(src, dst, *args, **kwargs):
        if src.endswith("bad.txt"):
            raise OSError(errno.ENOTDIR, "Not a directory", f"{dst}.kiboto-part")
        return real(src, dst, *args, **kwargs)

    with patch.object(ft, "_file_with_sidecars", refuse):
        res = ft.execute_transfer(
            [str(tmp_path / "src" / "ok.txt"), str(tmp_path / "src" / "bad.txt")], str(tmp_path / "dst")
        )
    assert res["status"] == "partial" and res["transferred"] == 1
    [err] = res["errors"]
    assert err["path"] == str(tmp_path / "src" / "bad.txt")
    assert err["code"] == "gone"
    assert str(tmp_path) not in err["error"] and "Errno" not in err["error"]


def test_a_task_says_how_many_failed_in_plain_words(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "ok.txt").write_bytes(b"1")
    task = ft.transfer_manager.submit_transfer(
        [str(tmp_path / "src" / "ok.txt"), str(tmp_path / "missing")], str(tmp_path / "dst")
    )
    info = _finished(task.id)
    assert info["status"] == "completed"
    assert info["result"]["failed"] == 1
    assert info["result"]["errors"][0]["code"] == "gone"
    assert str(tmp_path) not in info["error"]
