"""An app update says how far it is: the copy kept first in bytes of its total (never measured on a
sleeping drive), a job bar made of one weighted slice per app that never goes back, and a note while
a parity check or a drive rebuild runs."""

import pytest

from backend.services import (
    app_backup,
    app_data_guard,
    app_way_back,
    docker_updates,
    safe_update,
    update_progress,
    update_runs,
    whole_app,
)
from backend.services.jobs import job_manager
from tests.test_whole_app import app  # noqa: F401 (the fixture)

GB = 1 << 30


@pytest.fixture
def seen(monkeypatch):
    """Every job update, in order; the storage is quiet unless a test says otherwise."""
    lines = []
    monkeypatch.setattr(job_manager, "update", lambda job_id, **f: lines.append({"job": job_id, **f}))
    monkeypatch.setattr(update_progress, "storage_slow", lambda: "")
    return lines


def _percents(lines):
    return [ln["percent"] for ln in lines if "percent" in ln]


def _bar(weights=None, slow=""):
    return update_progress.Bar("job:1", weights, slow=lambda: slow)


def test_the_bar_is_made_of_weighted_slices_and_never_goes_back(seen):
    bar = _bar([3 * GB, GB])
    first, second = bar.part(0), bar.part(1)
    first.say(0.5, "a", "k")
    first.say(1.0, "a", "k")
    second.say(0.0, "b", "k")  # where the second app starts
    first.say(0.2, "late", "k")  # a step that would take the bar back
    second.sub(0.5, 0.5).say(1.0, "b", "k")
    assert _percents(seen) == [37.5, 75.0, 75.0, 75.0, 100.0]
    assert bar.part(9).start == 0.75  # past the last slice: the last one
    assert _bar([0, 0]).part(1).start == 0.5  # nothing known about either: equal slices


def test_a_parity_check_or_a_rebuild_is_named_beside_the_line(seen):
    _bar(slow="parity").part(0).say(None, "Updating web", "jobs.d.app_updating", {"name": "web"})
    assert seen[-1]["detail_params"] == {
        "name": "web",
        "slow_id": "jobs.d.slow_parity",
        "slow": "A parity check is running, so this takes longer.",
    }
    assert "percent" not in seen[-1]
    _bar(slow="rebuild").part(0).say(0.0, "x", "k")
    assert seen[-1]["detail_params"]["slow"] == "A drive is being rebuilt, so this takes longer."


def test_the_storage_is_asked_at_most_twice_a_minute(seen, monkeypatch):
    asked = []
    bar = update_progress.Bar("job:1", slow=lambda: asked.append(1) or "check")
    for _ in range(5):
        bar.part(0).say(None, "x", "k")
    assert len(asked) == 1 and seen[-1]["detail_params"]["slow_id"] == "jobs.d.slow_check"


class _Pal:
    def __init__(self, kind, busy=False):
        self.kind, self.busy = kind, busy

    def get_platform_type(self):
        return self.kind

    def is_storage_busy(self):
        if self.busy is None:
            raise OSError("zpool is gone")
        return self.busy


@pytest.mark.parametrize(
    ("check", "said"),
    [
        ({"active": True, "action": "check P"}, "parity"),
        ({"active": True, "action": "recon D5"}, "rebuild"),
        ({"active": False, "paused": True, "action": "check P"}, ""),
        ({}, ""),
    ],
)
def test_unraid_says_a_parity_check_or_a_rebuild(monkeypatch, check, said):
    from backend.hardware.pal.base import PlatformType

    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda: _Pal(PlatformType.UNRAID))
    monkeypatch.setattr("backend.hardware.unraid.read_unraid_status", lambda: {"parity_check": check})
    assert update_progress.storage_slow() == said


def test_other_systems_say_a_storage_check(monkeypatch):
    from backend.hardware.pal.base import PlatformType

    pal = _Pal(PlatformType.GENERIC_LINUX, busy=True)
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda: pal)
    assert update_progress.storage_slow() == "check"
    pal.busy = False
    assert update_progress.storage_slow() == ""
    pal.busy = None
    assert update_progress.storage_slow() == ""


def test_the_total_is_walked_but_never_on_a_sleeping_drive(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x").write_bytes(b"1234")
    (tmp_path / "f.db").write_bytes(b"12")
    walked = []

    def size(folder, deadline):
        walked.append(folder)
        return 4, True

    folders = [str(tmp_path / "a"), str(tmp_path / "f.db")]
    assert update_progress.measure(folders, asleep=lambda f: False, size=size) == (6, "")
    walked.clear()
    assert update_progress.measure(folders, asleep=lambda f: True, size=size) == (None, "asleep")
    assert walked == []  # the sleeping drive's folder is not read
    assert update_progress.measure(folders, asleep=lambda f: False, size=lambda f, d: (1, False)) == (None, "long")


def test_the_copy_says_bytes_of_its_total(seen, monkeypatch):
    clock = iter(range(0, 100))
    monkeypatch.setattr(update_progress.time, "monotonic", lambda: float(next(clock)))
    steps = update_progress.AppSteps(_bar().part(0))
    steps.meter._measure = lambda folders: (GB, "")
    steps.copying()
    steps.meter.start(["sonarr", "dozzle"], ["/srv/appdata/sonarr"])
    steps.meter.add(GB // 2)
    assert seen[-1]["detail"] == "Keeping a copy of sonarr, dozzle: 512.0 MB of 1.0 GB"
    assert seen[-1]["detail_id"] == "jobs.d.app_copy_of"
    assert seen[-1]["detail_params"]["done_bytes"] == GB // 2 and seen[-1]["detail_params"]["total_bytes"] == GB
    steps.updating(0, 2, "sonarr")
    steps.updating(1, 2, "dozzle")
    steps.checking()
    # the copy is half the app's slice (1 GiB beside the fixed 1 GiB), then the parts and the check
    assert _percents(seen) == [0.0, 0.0, 25.0, 50.0, 70.0, 90.0]


def test_a_copy_without_a_total_says_why(seen):
    meter = update_progress.CopyMeter(_bar().part(0), measure_fn=lambda f: (None, "asleep"))
    meter.start(["web"], ["/x"])
    meter.add(1536)
    assert seen[0]["detail_id"] == "jobs.d.app_copy_asleep" and "percent" not in seen[0]
    assert "a drive is asleep" in seen[0]["detail"]
    meter = update_progress.CopyMeter(_bar().part(0), measure_fn=lambda f: (None, "long"))
    meter.start(["web"], ["/x"])
    assert seen[-1]["detail"] == "Keeping a copy of web: 0 B so far" and meter.share == 0.0
    assert update_progress.fmt_bytes(1536) == "1.5 KB" and update_progress.fmt_bytes(5 * GB) == "5.0 GB"


def test_without_a_job_nothing_is_said(seen):
    steps = update_progress.AppSteps(None)
    steps.copying()
    steps.updating(0, 1, "x")
    steps.checking()
    assert steps.meter is None and seen == []


def test_each_apps_slice_weighs_as_its_last_measured_data(monkeypatch):
    from backend.services import app_storage

    monkeypatch.setattr(app_storage, "last", lambda: {"apps": {"sonarr": {"data_bytes": GB}, "db": {"data_bytes": 5}}})
    assert update_progress.copy_weights([["sonarr", "db"], ["new"]]) == [2 * GB + 5, GB]
    monkeypatch.setattr(app_storage, "last", lambda: None)
    assert update_progress.copy_weights([["x"]]) == [GB]


def test_the_archive_tells_the_bytes_it_writes(app):  # noqa: F811 (the fixture)
    got = []
    app_backup.create_stack_backup("shop", reason="before-update", data_only=True, progress=got.append)
    assert sum(got) >= len("web") + len("db")  # both folders' files, and the archive's own small files
    single = []
    app_backup.create_app_backup("shop-web-1", reason="before-update", data_only=True, progress=single.append)
    assert len("web") <= sum(single) < sum(got)


def test_the_meter_starts_only_when_an_archive_is_written(monkeypatch):
    calls = []

    class Meter:
        def start(self, names, folders):
            calls.append(("start", names, folders))

        def add(self, n):
            calls.append(("add", n))

    monkeypatch.setattr(app_data_guard, "every_part", lambda app, inspects, stack="", **_kw: ("", inspects))
    monkeypatch.setattr(app_backup, "guard_folders", lambda parts: (["/srv/appdata/kuma"], []))
    monkeypatch.setattr(
        app_backup, "create_app_backup", lambda name, progress=None, **_kw: progress(7) or {"id": "abk_1"}
    )
    monkeypatch.setattr(app_data_guard, "snapshot_folders", lambda app, folders: {"kind": "snapshot", "snapshots": []})
    app_data_guard.guard_data("kuma", [{"Name": "/kuma"}], progress=Meter())
    assert calls == []  # a snapshot is made at once: nothing to count
    monkeypatch.setattr(app_data_guard, "snapshot_folders", lambda app, folders: None)
    app_data_guard.guard_data("kuma", [{"Name": "/kuma"}], progress=Meter())
    assert calls == [("start", ["kuma"], ["/srv/appdata/kuma"]), ("add", 7)]


# --- the jobs -------------------------------------------------------------------------------------


def test_a_whole_app_update_moves_its_bar_forward_only(seen, monkeypatch, tmp_path):
    monkeypatch.setattr(app_way_back, "WAY_BACK_FILE", str(tmp_path / "wb.json"))
    monkeypatch.setattr(
        safe_update,
        "inspect",
        lambda n: {
            "Id": n,
            "Name": "/" + n,
            "Config": {"Image": "demo:1"},
            "State": {"Running": True, "Health": {"Status": "healthy"}},
        },
    )
    monkeypatch.setattr(docker_updates, "pull_container_image", lambda *a, **k: True)
    monkeypatch.setattr(docker_updates, "_pulled_id", lambda img: "downloaded")

    def guard(app, inspects, stack="", progress=None, **_kw):
        progress._measure = lambda folders: (GB, "")
        progress.start(["web", "db"], ["/srv/appdata/web"])
        progress.add(GB)
        return {"kind": "backup", "backup_id": "abk_1"}

    monkeypatch.setattr(safe_update, "guard_data", guard)
    monkeypatch.setattr(safe_update, "started_mark", lambda name: ("id", "t"))
    monkeypatch.setattr(
        docker_updates,
        "update_single_container",
        lambda name, keep_backup=True, **_kw: {"target_name": name, "new_id": f"n-{name}", "was_running": True},
    )
    monkeypatch.setattr("backend.state.add_event", lambda *a, **k: None)
    out = whole_app.run_app_update("job:1", "shop", ["db", "web"])
    assert out["outcome"] == "updated"
    pct = _percents(seen)
    assert pct == sorted(pct) and pct[-1] == 90.0 and pct[0] == 0.0
    said = [ln["detail_id"] for ln in seen]
    assert said[:2] == ["jobs.d.app_copy_first", "jobs.d.app_copy_of"] and said[-1] == "jobs.d.app_checking"


def test_update_all_gives_each_app_its_slice(seen, monkeypatch):
    apps = [
        ("big", {"stack": "big", "parts": [{"name": "big-web"}]}),
        ("solo", {"stack": "", "parts": [{"name": "solo"}]}),
    ]
    monkeypatch.setattr(update_runs, "candidates", lambda only=None: apps)
    monkeypatch.setattr(update_progress, "copy_weights", lambda names: [3.0, 1.0])
    monkeypatch.setattr(docker_updates, "claim_update", lambda key: True)
    monkeypatch.setattr(docker_updates, "release_update", lambda key: None)
    done = __import__("threading").Event()

    def run(job_id, app, info, bar=None):
        bar.say(1.0, "done", "k")  # an app's own steps end at the end of its slice
        bar.say(0.0, "again", "k")  # and never take the bar back
        return {"app": app, "status": "updated"}

    monkeypatch.setattr(update_runs, "_run_app", run)
    monkeypatch.setattr(update_runs, "_finish", lambda job_id, lines: done.set())
    res = update_runs.start_update_all("admin")
    assert done.wait(5) and res["status"] == "started"
    assert _percents(seen) == [0.0, 75.0, 75.0, 75.0, 100.0, 100.0]
    assert [line["detail_params"]["update_app"] for line in seen] == ["big"] * 3 + ["solo"] * 3


def test_one_containers_job_says_its_steps(seen, monkeypatch, tmp_path):
    monkeypatch.setattr(app_way_back, "WAY_BACK_FILE", str(tmp_path / "wb.json"))
    monkeypatch.setattr(safe_update, "inspect", lambda n: {"Id": "old", "Name": "/kuma", "State": {"StartedAt": "t0"}})
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda info, ok: None)
    monkeypatch.setattr(safe_update, "guard_data", lambda app, inspects, stack="", **_kw: {"kind": "none"})
    monkeypatch.setattr(
        docker_updates,
        "update_single_container",
        lambda name, keep, reauth, *c: {"target_name": name, "new_id": "new", "was_running": True},
    )
    monkeypatch.setattr(safe_update, "wait_healthy", lambda cid, **kw: (True, ""))
    safe_update.update_container_safely("kuma", bar=_bar().part(0))
    assert [ln["detail_id"] for ln in seen] == ["jobs.d.app_copy_first", "jobs.d.app_updating", "jobs.d.app_checking"]
    assert _percents(seen) == [0.0, 0.0, 80.0]


def test_app_update_watch_is_the_actual_server_window(seen, monkeypatch):
    b = _bar()
    b.current_app = "media"
    steps = update_progress.AppSteps(b.part(0))
    now = [0.0]

    def nap(seconds):
        now[0] += seconds

    monkeypatch.setattr(safe_update, "inspect", lambda _: {"State": {"Running": True}})
    assert safe_update.wait_healthy("web", nap, lambda: now[0], steps.checking) == (True, "")
    assert now[0] == 60
    assert seen[-1]["detail_params"] == {"duration": 60, "elapsed": 57, "update_app": "media"}
    assert {row["percent"] for row in seen} == {80}
    steps.restoring()
    assert seen[-1]["detail_id"] == "jobs.d.app_restoring"
    assert seen[-1]["detail_params"] == {"update_app": "media"}


def test_a_real_health_check_does_not_promise_a_fixed_wait(monkeypatch):
    checks = iter(["starting", "healthy"])
    monkeypatch.setattr(
        safe_update, "inspect", lambda _: {"State": {"Running": True, "Health": {"Status": next(checks)}}}
    )
    samples = []
    assert safe_update.wait_healthy("example", lambda _: None, progress=lambda *a: samples.append(a)) == (True, "")
    assert samples == []
