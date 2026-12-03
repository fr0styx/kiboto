"""A share nobody writes to while its folder is replaced: the conversion to a subvolume and the
rollback by a swap stop the apps that bind it, close Samba and NFS, keep the old folder and copy over
what reached it (storage re-audit, 3 Dec)."""

import os

import pytest

from backend.hardware.pal import generic_linux as gl
from backend.services import share_quiet
from backend.services import snapshot_service as snaps
from tests.test_nrel57_swap_convert import SwapPal, _btrfs


class Docker:
    """A stand-in for Docker's API: containers with their bind sources."""

    def __init__(self, containers, refuse_stop=()):
        self.containers, self.refuse_stop, self.calls = containers, set(refuse_stop), []

    def __call__(self, method, path, body=None, timeout=15.0, headers=None):
        self.calls.append((method, path))
        if path == "/containers/json":
            return 200, [{"Id": cid, "Names": [f"/{c['name']}"]} for cid, c in self.containers.items()]
        cid = path.split("/")[2].split("?")[0]
        if method == "GET":
            return 200, {"Mounts": [{"Source": s} for s in self.containers[cid]["mounts"]]}
        if path.endswith("/stop?t=30"):
            return (500, {}) if cid in self.refuse_stop else (204, None)
        return 204, None

    def verbs(self, cid):
        return [p.rsplit("/", 1)[1].split("?")[0] for m, p in self.calls if m == "POST" and f"/{cid}/" in p]


@pytest.fixture
def share(tmp_path):
    root = tmp_path / "pool" / "photos"
    (root / "album").mkdir(parents=True)
    return root


def _docker(monkeypatch, share, refuse_stop=()):
    d = Docker(
        {
            "aaa": {"name": "immich", "mounts": [str(share / "album")]},
            "bbb": {"name": "plex", "mounts": [str(share.parent / "movies")]},
            "ccc": {"name": "self", "mounts": [str(share)]},
        },
        refuse_stop,
    )
    monkeypatch.setattr("backend.docker_client.docker_request", d)
    monkeypatch.setattr("backend.runtime.own_container_refs", lambda: ("ccc",))
    return d


def _runner(calls, exports=""):
    def run(cmd):
        calls.append(cmd)
        if cmd == ["exportfs"]:
            return 0, exports, ""
        return 0, "", ""

    return run


def test_the_apps_on_the_share_stop_and_samba_and_nfs_close_until_the_end(share, monkeypatch):
    d, calls = _docker(monkeypatch, share), []
    exports = f"{share}/album\n\t\t192.168.1.0/24\n{share.parent}/movies  host\n"
    with share_quiet.quiet_share("photos", str(share), _runner(calls, exports), freeze=True) as q:
        assert d.verbs("aaa") == ["stop"] and d.verbs("bbb") == [] and d.verbs("ccc") == []  # never Kiboto itself
        assert ["smbcontrol", "all", "close-share", "photos"] in calls
        assert ["exportfs", "-u", f"192.168.1.0/24:{share}/album"] in calls
        assert not any(c[:2] == ["exportfs", "-u"] and "movies" in c[2] for c in calls)
        assert q.frozen and ["mount", "-o", "remount,bind,ro", str(share)] in calls
        q.thaw()
        assert ["umount", str(share)] in calls and not q.frozen
    assert d.verbs("aaa") == ["stop", "start"] and ["exportfs", "-ra"] in calls
    assert calls.count(["smbcontrol", "all", "close-share", "photos"]) == 2


def test_everything_comes_back_when_the_work_fails(share, monkeypatch):
    d, calls = _docker(monkeypatch, share), []
    with pytest.raises(OSError), share_quiet.quiet_share("photos", str(share), _runner(calls), freeze=True):
        raise OSError("disk full")
    assert d.verbs("aaa") == ["stop", "start"] and ["umount", str(share)] in calls


def test_an_app_that_will_not_stop_changes_nothing(share, monkeypatch):
    d = _docker(monkeypatch, share, refuse_stop={"ddd"})
    d.containers["ddd"] = {"name": "nextcloud", "mounts": [str(share)]}
    calls = []
    with pytest.raises(share_quiet.NotQuiet, match="nextcloud could not be stopped"):
        with share_quiet.quiet_share("photos", str(share), _runner(calls)):
            pytest.fail("the block must not run")
    assert calls == []  # Samba, NFS and the share itself untouched
    assert d.verbs("aaa") == ["stop", "start"]  # the app stopped before it runs again


def test_without_docker_there_is_nothing_to_stop(share, monkeypatch):
    def gone(*a, **kw):
        raise RuntimeError("Docker socket not reachable")

    monkeypatch.setattr("backend.docker_client.docker_request", gone)
    assert share_quiet.apps_on(str(share)) == []


def test_a_write_that_reaches_the_old_folder_is_carried_over_and_the_old_folder_kept(tmp_path, monkeypatch):
    share = tmp_path / "docs"
    share.mkdir()
    (share / "a.txt").write_text("before")
    a = gl.GenericLinuxStorageAdapter(str(tmp_path))
    monkeypatch.setattr(a, "_run_cmd", _btrfs([]))

    def late_write():  # after the copy, before the rename: it lands in what becomes the old folder
        (share / "late.txt").write_text("written during the copy")

    old = a.convert_to_subvolume(str(share), before_swap=late_write)
    assert (share / "late.txt").read_text() == "written during the copy"
    assert (share / "a.txt").read_text() == "before" and os.path.isdir(old)


def test_a_hold_that_cannot_be_lifted_changes_nothing(tmp_path, monkeypatch):
    share = tmp_path / "docs"
    share.mkdir()
    (share / "a.txt").write_text("keep")
    a = gl.GenericLinuxStorageAdapter(str(tmp_path))
    monkeypatch.setattr(a, "_run_cmd", _btrfs([]))

    def stuck():
        raise RuntimeError("The share's read-only hold could not be lifted (busy); nothing was changed.")

    with pytest.raises(RuntimeError, match="nothing was changed"):
        a.convert_to_subvolume(str(share), before_swap=stuck)
    assert sorted(os.listdir(tmp_path)) == ["docs"] and (share / "a.txt").read_text() == "keep"


@pytest.fixture
def pal(tmp_path, monkeypatch):
    p = SwapPal(tmp_path)
    monkeypatch.setattr(snaps, "_pal", lambda: p)
    monkeypatch.setattr(snaps, "SCHEDULES_FILE", str(tmp_path / "schedules.json"))
    monkeypatch.setattr(snaps, "_set_previous_versions", lambda share, on: None)
    monkeypatch.setattr("backend.services.encrypted_folders.listing", lambda: [])
    return p


def test_the_swap_runs_with_the_apps_stopped_from_before_the_safety_snapshot(pal, monkeypatch):
    (pal.live / "a.jpg").write_text("old")
    pal.create_snapshot("tank", "photos", "photos@auto-1")
    order = []
    monkeypatch.setattr(share_quiet, "_stop", lambda apps: order.append("stop") or [{"id": "x", "name": "immich"}])
    monkeypatch.setattr(share_quiet, "_start", lambda apps: order.append("start"))
    monkeypatch.setattr(share_quiet, "apps_on", lambda root: [{"id": "x", "name": "immich"}])
    real_create, real_swap = pal.create_snapshot, pal.swap_in_snapshot
    monkeypatch.setattr(pal, "create_snapshot", lambda *a, **kw: order.append("safety") or real_create(*a, **kw))
    monkeypatch.setattr(pal, "swap_in_snapshot", lambda *a: order.append("swap") or real_swap(*a))
    res = snaps.rollback("photos@auto-1", pal=pal, pool_id="tank")
    assert res["method"] == "swap" and order == ["stop", "safety", "swap", "start"]


def test_an_app_that_will_not_stop_refuses_the_rollback_with_nothing_changed(pal, monkeypatch):
    # a copy needs the apps stopped for its own swap as well (3 Dec), so it is no way around them
    (pal.live / "a.jpg").write_text("now")
    pal.create_snapshot("tank", "photos", "photos@auto-1")

    def refuse(root):
        raise share_quiet.NotQuiet("The app immich could not be stopped, so nothing was changed.")

    monkeypatch.setattr(share_quiet, "apps_on", refuse)
    with pytest.raises(share_quiet.NotQuiet, match="nothing was changed"):
        snaps.rollback("photos@auto-1", pal=pal, pool_id="tank")
    assert not pal.swapped and not [n for n in pal.created if "before-rollback" in n]
    assert (pal.live / "a.jpg").read_text() == "now"
