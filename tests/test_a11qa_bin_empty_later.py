"""A11-QA-3: Empty with a bin on a sleeping drive. The drive is never woken for it; Kiboto remembers
that Empty was pressed and, the first time the drive is awake (the bin is listed or the daily pass
runs), removes what was in that bin when Empty was pressed. Anything deleted after it stays."""

import os
import time
from types import SimpleNamespace

import pytest

from backend import config
from backend.services import recycle_bin


@pytest.fixture
def bins(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(tmp_path / "data")
    monkeypatch.setattr(recycle_bin, "_homes", lambda: str(tmp_path / "no-homes"))
    share = tmp_path / "share"
    share.mkdir()
    b = str(share / recycle_bin.BIN)
    state = {"asleep": True}
    monkeypatch.setattr(recycle_bin, "asleep", lambda d: state["asleep"])
    monkeypatch.setattr(recycle_bin, "all_bins", lambda: [b])
    return share, b, state


def _delete(share, b, name, when=None):
    (share / name).write_text("x")
    entry = recycle_bin.move_to_bin(str(share / name), recycle_dir=b)
    if when is not None:  # deleted at that moment (the note's date)
        info = os.path.join(b, "info", f"{entry}.trashinfo")
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when))
        with open(info, encoding="utf-8") as f:
            lines = [f"DeletionDate={stamp}\n" if ln.startswith("DeletionDate=") else ln for ln in f]
        with open(info, "w", encoding="utf-8") as f:
            f.writelines(lines)
    return os.path.join(b, "files", entry)


def test_a_sleeping_bin_is_emptied_once_its_drive_wakes(bins, monkeypatch):
    from backend.api.files import trash

    share, b, state = bins
    state["asleep"] = False
    private_video = _delete(share, b, "video.mp4")
    state["asleep"] = True
    real = time.time() + 5  # Empty is pressed a few seconds after the delete
    monkeypatch.setattr(trash, "time", SimpleNamespace(time=lambda: real))
    out = trash._empty()
    assert out["skipped_asleep"] == 1 and os.path.lexists(private_video)  # the drive was not woken
    # deleted after Empty was pressed (over the network, while the drive still slept): stays
    later = _delete(share, b, "later.txt", when=real + 3600)
    state["asleep"] = False
    # the drive is up: the next listing carries the Empty out, the hourly limit notwithstanding
    removed = recycle_bin.auto_empty(b, now=real + 7200)
    assert removed == 1
    assert not os.path.lexists(private_video)
    assert os.path.lexists(later)
    # done once: the request is not kept
    assert "empty_asked" not in (recycle_bin._index().get("bins") or {}).get(b, {})


def test_the_daily_pass_carries_it_out_and_never_while_asleep(bins):
    share, b, state = bins
    state["asleep"] = False
    old = _delete(share, b, "old.txt")
    state["asleep"] = True
    recycle_bin.ask_empty(b, time.time() + 2)
    assert recycle_bin.sweep() == 0 and os.path.lexists(old)  # still asleep: nothing read, nothing gone
    state["asleep"] = False
    assert recycle_bin.sweep() == 1 and not os.path.lexists(old)


def test_a_later_request_moves_the_mark_on_never_back(bins):
    _share, b, _state = bins
    recycle_bin.ask_empty(b, 200.0)
    recycle_bin.ask_empty(b, 100.0)
    assert recycle_bin._index()["bins"][b]["empty_asked"] == 200.0


def test_an_item_that_cannot_go_keeps_the_request_for_next_time(bins, monkeypatch):
    share, b, state = bins
    state["asleep"] = False
    old = _delete(share, b, "old.txt")
    recycle_bin.ask_empty(b, time.time() + 2)

    def stuck(recycle_dir, item):
        raise OSError("busy")

    monkeypatch.setattr(recycle_bin, "_remove", stuck)
    assert recycle_bin.auto_empty(b) == 0 and os.path.lexists(old)
    assert recycle_bin._index()["bins"][b]["empty_asked"]  # tried again next time
