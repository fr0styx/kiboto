"""Skip intro (vidcv-f): marks by hand that win, the shared opening found in a season's
fingerprints, and the background pass that is on unless an administrator turned it off, reads only
awake drives, one season at a time, and does nothing while fpcalc may not run. fpcalc is faked: its prints are generated here."""

import json
import os
import random
import subprocess
import uuid
from pathlib import Path

import pytest

from backend import media_tools
from backend.services import scheduler, video_catalog, video_intros, video_library
from tests.test_video_offline import _entry

STEP = video_intros.STEP_S


def _noise(rng: random.Random, n: int) -> list[int]:
    return [rng.getrandbits(32) for _ in range(n)]


def _blur(rng: random.Random, points: list[int]) -> list[int]:
    """The same sound read from another file: a bit or two of each point differs."""
    return [p ^ (1 << rng.randrange(32)) if rng.random() < 0.5 else p for p in points]


def _episode(rng: random.Random, tune: list[int] | None, at: int, total: int = 4800) -> list[int]:
    """Ten minutes of an episode's prints with the season's tune starting at point `at`."""
    prints = _noise(rng, total)
    if tune:
        prints[at : at + len(tune)] = _blur(rng, tune)
    return prints


@pytest.fixture()
def data(monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    monkeypatch.setattr(video_intros, "PAUSE_S", 0)
    return tmp_path


# --- fpcalc's output -----------------------------------------------------------------------------


def test_fpcalc_prints_are_read_as_json_or_as_lines():
    assert video_intros.parse_prints(json.dumps({"duration": 600.0, "fingerprint": [1, 4294967295, -1]})) == [
        1,
        4294967295,
        4294967295,
    ]
    assert video_intros.parse_prints("DURATION=600\nFINGERPRINT=5,6,7\n") == [5, 6, 7]
    for nothing in (None, "", "{not json", '{"fingerprint": ["x"]}', "DURATION=600"):
        assert video_intros.parse_prints(nothing) == []


# --- comparing two episodes --------------------------------------------------------------------------


def test_the_shared_tune_is_found_where_it_plays_in_each_episode():
    rng = random.Random(7)
    tune = _noise(rng, 400)  # about 50 seconds
    a, b = _episode(rng, tune, 200), _episode(rng, tune, 650)
    found = video_intros.shared_opening(a, b)
    assert found is not None
    (sa, ea), (sb, eb) = found
    assert abs(sa - 200 * STEP) < 1 and abs(ea - 600 * STEP) < 1
    assert abs(sb - 650 * STEP) < 1 and abs(eb - 1050 * STEP) < 1


def test_no_intro_without_a_shared_stretch_or_with_one_too_short_or_too_long():
    rng = random.Random(8)
    assert video_intros.shared_opening(_noise(rng, 3000), _noise(rng, 3000)) is None
    short = _noise(rng, 60)  # about 7 seconds: a sound effect, not an intro
    assert video_intros.shared_opening(_episode(rng, short, 100), _episode(rng, short, 300)) is None
    same = _noise(rng, 3000)  # the same file twice, or a long recap
    assert video_intros.shared_opening(same, list(same)) is None


def test_a_season_gets_each_episodes_intro_and_one_without_the_tune_gets_none():
    rng = random.Random(9)
    tune = _noise(rng, 300)
    prints = {
        "/s/E1.mkv": _episode(rng, tune, 0),
        "/s/E2.mkv": _episode(rng, tune, 120),
        "/s/E3.mkv": _episode(rng, tune, 800),
        "/s/E4.mkv": _episode(rng, None, 0),  # the finale has no opening
        "/s/E5.mkv": [],  # fpcalc could not read it
    }
    found = video_intros.find_in_season(prints)
    assert set(found) == {"/s/E1.mkv", "/s/E2.mkv", "/s/E3.mkv"}
    assert found["/s/E1.mkv"][0] < 1 and abs(found["/s/E3.mkv"][0] - 800 * STEP) < 1
    assert all(abs((e - s) - 300 * STEP) < 1.5 for s, e in found.values())


# --- marks ----------------------------------------------------------------------------------------


def test_a_mark_wins_over_what_was_found_and_removing_it_leaves_that(data):
    path = "/mnt/pool/TV/Show/Season 1/Show S01E02.mkv"
    assert video_intros.intro_for(path) is None
    video_intros._keep("show|1", "sig", [{"path": path}], {path: (30.0, 85.5)})
    assert video_intros.intro_for(path) == {"start": 30.0, "end": 85.5, "source": "found"}
    assert video_intros.mark(path, 31.04, 90) == {"start": 31.0, "end": 90.0, "source": "marked"}
    assert video_intros.intro_for(path) == {"start": 31.0, "end": 90.0, "source": "marked"}
    assert video_intros.public()["marked"] == 1 and video_intros.public()["found"] == 1
    assert video_intros.unmark(path) == {"start": 30.0, "end": 85.5, "source": "found"}


@pytest.mark.parametrize("start,end", [(10, 10.5), (50, 20), (-1, 30), (0, 601)])
def test_a_mark_must_be_an_intro(data, start, end):
    with pytest.raises(ValueError):
        video_intros.mark("/v.mkv", start, end)
    assert video_intros.intro_for("/v.mkv") is None


def test_a_broken_row_is_no_intro(data):
    with open(video_intros.data_file(), "w", encoding="utf-8") as f:
        json.dump({"marked": {"/a.mkv": {"start": "x"}, "/b.mkv": {"start": 9, "end": 3}}, "found": []}, f)
    assert video_intros.intro_for("/a.mkv") is None and video_intros.intro_for("/b.mkv") is None


# --- the background pass ---------------------------------------------------------------------------


@pytest.fixture()
def season(data, monkeypatch):
    """A season of three episodes in Kib's index whose prints share a tune, a film and a lone episode;
    fpcalc faked (the runner records what it read)."""
    rng = random.Random(11)
    tune = _noise(rng, 320)
    root = "/mnt/pool/TV/Show/Season 1"
    paths = [f"{root}/Show S01E0{n}.mkv" for n in (1, 2, 3)]
    prints = {paths[0]: _episode(rng, tune, 40), paths[1]: _episode(rng, tune, 400), paths[2]: _episode(rng, tune, 0)}
    entries = [_entry(p) for p in paths]
    entries += [_entry("/mnt/pool/Films/Film (1999).mkv"), _entry("/mnt/pool/TV/Other/Season 2/Other S02E01.mkv")]
    monkeypatch.setattr(video_catalog, "entries", lambda: entries)
    monkeypatch.setattr(video_library, "asleep", lambda p, **_kw: False)
    monkeypatch.setattr(media_tools, "fpcalc_version", lambda: "1.6.2")
    read: list[str] = []

    def fake_fpcalc(path, **_kw):
        read.append(path)
        return json.dumps({"duration": 600.0, "fingerprint": prints[path]})

    monkeypatch.setattr(video_intros, "RUNNER", fake_fpcalc)
    return paths, entries, read


def test_on_by_default_when_never_chosen(season):
    """A new NAS, and one whose file holds marks but no choice (from before it was on by default),
    compares episodes; nothing is written until someone chooses."""
    paths, entries, read = season
    assert video_intros.public() == {"on": True, "ready": True, "found": 0, "marked": 0}
    assert video_intros.due() is True
    video_intros.mark(paths[0], 5, 40)  # an older file: marks, and no "on" key
    assert "on" not in json.loads(Path(video_intros.data_file()).read_text())
    assert video_intros.is_on() is True and video_intros.public()["on"] is True
    assert video_intros.tick(10_000.0) == entries[0]["show_key"] + "|1" and read


def test_turned_off_stays_off_and_nothing_is_read(season):
    _paths, _entries, read = season
    assert video_intros.set_on(False) == {"on": False, "ready": True, "found": 0, "marked": 0}
    assert json.loads(Path(video_intros.data_file()).read_text())["on"] is False
    assert video_intros.is_on() is False and video_intros.due() is False
    assert video_intros.tick(10_000.0) is None and read == []
    assert video_intros.set_on(True)["on"] is True and video_intros.due() is True


def test_not_ready_while_fpcalc_may_not_run(season, monkeypatch):
    _paths, _entries, read = season
    video_intros.set_on(True)
    monkeypatch.setattr(video_intros, "RUNNER", None)
    assert video_intros.ready() is False and video_intros.due() is False
    assert video_intros.tick(10_000.0) is None and read == []
    monkeypatch.setattr(video_intros, "RUNNER", lambda p, **_kw: "")
    monkeypatch.setattr(media_tools, "fpcalc_version", lambda: "")
    assert video_intros.ready() is False


def test_one_season_a_tick_then_again_only_when_it_changes(season):
    paths, entries, read = season
    assert video_intros.set_on(True)["on"] is True and video_intros.due() is True
    assert video_intros.tick(10_000.0) == entries[0]["show_key"] + "|1"
    assert sorted(read) == sorted(paths)  # the film and the lone episode are never read
    for p in paths:
        assert video_intros.intro_for(p)["source"] == "found"
    assert abs(video_intros.intro_for(paths[1])["start"] - 400 * STEP) < 1
    assert video_intros.tick(10_100.0) is None  # too soon
    assert video_intros.tick(20_000.0) is None and len(read) == 3  # nothing changed
    entries[1] = {**entries[1], "size": 2}  # the file was replaced
    assert video_intros.tick(30_000.0) is not None and len(read) == 6


def test_a_season_whose_drive_sleeps_waits(season, monkeypatch):
    paths, _entries, read = season
    video_intros.set_on(True)
    monkeypatch.setattr(video_library, "asleep", lambda p, **_kw: p == paths[2])
    assert video_intros.tick(10_000.0) is None and read == []
    monkeypatch.setattr(video_library, "asleep", lambda p, **_kw: False)
    assert video_intros.tick(20_000.0) is not None and len(read) == 3


def test_an_episode_fpcalc_cannot_read_is_left_without_an_intro(season, monkeypatch):
    paths, _entries, _read = season
    video_intros.set_on(True)
    real = video_intros.RUNNER

    def failing(path, **_kw):
        if path == paths[0]:
            raise OSError("no sound")
        return real(path)

    monkeypatch.setattr(video_intros, "RUNNER", failing)
    assert video_intros.tick(10_000.0) is not None
    assert video_intros.intro_for(paths[0]) is None and video_intros.intro_for(paths[1]) is not None


def test_the_scheduler_starts_a_pass_only_when_it_is_due(monkeypatch):
    started = []
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a, **_kw: started.append(name) or True)
    monkeypatch.setattr(video_intros, "due", lambda *_a, **_kw: False)
    scheduler._run_intros(1.0)
    monkeypatch.setattr(video_intros, "due", lambda *_a, **_kw: True)
    scheduler._run_intros(2.0)
    assert started == ["intros"]

    def broken(*_a, **_kw):
        raise OSError("disk")

    monkeypatch.setattr(video_intros, "due", broken)
    scheduler._run_intros(3.0)  # logged, never raised
    assert started == ["intros"]


# --- the API -------------------------------------------------------------------------------------


@pytest.fixture()
def episode(monkeypatch, tmp_path):
    """An episode Kib's index knows, in a folder of the pool."""
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    folder = os.path.realpath(os.path.join(os.environ["POOL_PATH"], f"vint-{uuid.uuid4().hex[:8]}", "Season 1"))
    os.makedirs(folder)
    path = os.path.join(folder, "Show S01E01.mkv")
    with open(path, "wb") as f:
        f.write(b"\0" * 16)
    index = {path: _entry(path)}
    monkeypatch.setattr(video_catalog, "by_path", lambda p: index.get(p))
    monkeypatch.setattr(video_catalog, "entries", lambda: list(index.values()))
    monkeypatch.setattr(video_library, "asleep", lambda p, **_kw: False)
    yield path
    import shutil

    shutil.rmtree(os.path.dirname(folder), ignore_errors=True)


def test_anyone_who_may_watch_marks_the_intro_and_the_pages_show_it(client, auth_headers, episode, monkeypatch):
    from backend.api import videos_intros
    from tests.test_videos_app import _login

    kid = _login(client, f"vi_{uuid.uuid4().hex[:6]}", "kid")
    monkeypatch.setattr(videos_intros, "indexed_path_checker", lambda p: lambda path: path == episode)
    r = client.put("/api/videos/intro", json={"path": episode, "start": 12, "end": 70.25}, headers=kid)
    assert r.status_code == 200, r.text
    assert r.json() == {"intro": {"start": 12.0, "end": 70.2, "source": "marked"}}
    item = client.get("/api/videos/item", params={"path": episode}, headers=auth_headers).json()
    assert item["intro"] == {"start": 12.0, "end": 70.2, "source": "marked"}
    bad = client.put("/api/videos/intro", json={"path": episode, "start": 70, "end": 12}, headers=kid)
    assert bad.status_code == 422
    gone = client.delete("/api/videos/intro", params={"path": episode}, headers=auth_headers)
    assert gone.status_code == 200 and gone.json() == {"intro": None}


def test_a_video_they_may_not_open_cannot_be_marked(client, auth_headers, episode, monkeypatch):
    from backend.api import videos_intros
    from tests.test_videos_app import _login

    kid = _login(client, f"vi_{uuid.uuid4().hex[:6]}", "kid")
    monkeypatch.setattr(videos_intros, "indexed_path_checker", lambda p: lambda path: False)
    r = client.put("/api/videos/intro", json={"path": episode, "start": 1, "end": 30}, headers=kid)
    assert r.status_code == 404 and video_intros.intro_for(episode) is None
    assert client.delete("/api/videos/intro", params={"path": episode}, headers=kid).status_code == 404
    assert client.delete("/api/videos/intro", params={"path": "relative.mkv"}, headers=auth_headers).status_code == 400


def test_only_an_administrator_turns_finding_intros_on(client, auth_headers, episode, monkeypatch):
    from tests.test_videos_app import _login

    monkeypatch.setattr(media_tools, "fpcalc_version", lambda: "1.6.2")

    adult = _login(client, f"vi_{uuid.uuid4().hex[:6]}", "user")
    assert client.put("/api/videos/intros", json={"on": True}, headers=adult).status_code == 403
    assert client.get("/api/videos/library", headers=adult).json()["intros"] is None
    r = client.put("/api/videos/intros", json={"on": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["on"] is True
    lib = client.get("/api/videos/library", headers=auth_headers).json()
    assert lib["intros"]["on"] is True and lib["intros"]["ready"] is True
    monkeypatch.setattr(media_tools, "fpcalc_version", lambda: "")  # a machine without fpcalc
    assert client.get("/api/videos/library", headers=auth_headers).json()["intros"]["ready"] is False


def test_the_player_reads_the_intro_with_the_files_details(client, auth_headers, tmp_path, monkeypatch):
    from backend import config
    from tests.media_samples import make_mkv

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    folder = os.path.realpath(os.path.join(os.environ["POOL_PATH"], f"vint-{uuid.uuid4().hex[:8]}"))
    os.makedirs(folder)
    try:
        path = make_mkv(os.path.join(folder, "Show S01E01.mkv"), seconds=2, chapters=False)
        video_intros.mark(path, 0, 1.5)
        info = client.get("/api/fs/media/info", params={"path": path}, headers=auth_headers)
        assert info.status_code == 200, info.text
        assert info.json()["intro"] == {"start": 0.0, "end": 1.5, "source": "marked"}
    finally:
        import shutil

        shutil.rmtree(folder, ignore_errors=True)


# --- running fpcalc (intro_prints) -------------------------------------------------------------------


def test_fpcalc_runs_without_root_at_idle_priority_with_a_time_limit(monkeypatch):
    from backend.services import intro_prints

    monkeypatch.setattr(media_tools, "program", lambda name: f"/opt/kiboto/packaging/bin/{name}")
    monkeypatch.setattr(intro_prints.shutil, "which", lambda name: f"/usr/bin/{name}")
    calls = []

    def fake_run(cmd, *, timeout, **kw):
        calls.append((cmd, timeout, kw))
        return subprocess.CompletedProcess(cmd, 0, '{"duration": 600.0, "fingerprint": [1, 2]}', "")

    monkeypatch.setattr(intro_prints, "run_bounded", fake_run)
    path = "/mnt/pool/TV/Show/Season 1/Show S01E01.mkv"
    assert intro_prints.read(path) == '{"duration": 600.0, "fingerprint": [1, 2]}'
    cmd, timeout, kw = calls[0]
    assert cmd == [
        "/usr/bin/ionice", "-c", "3",
        "/usr/bin/nice", "-n", "19",
        "/opt/kiboto/packaging/bin/fpcalc", "-raw", "-json", "-length", "600", path,
    ]  # fmt: skip
    assert timeout == intro_prints.TIMEOUT_S == 180.0
    assert kw == {"capture_output": True, "text": True, "check": False}
    assert "user" not in kw and "sudo" not in cmd  # the web process's own user, never root


def test_fpcalc_is_left_out_where_it_cannot_run(monkeypatch):
    from backend.services import intro_prints

    calls = []
    monkeypatch.setattr(intro_prints, "run_bounded", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(media_tools, "program", lambda name: "")
    assert intro_prints.argv("/v.mkv") == [] and intro_prints.read("/v.mkv") is None
    monkeypatch.setattr(media_tools, "program", lambda name: "/bin/fpcalc")
    assert intro_prints.read("-version") is None  # never a path that reads as an option
    monkeypatch.setattr(intro_prints.shutil, "which", lambda name: None)  # no nice or ionice here
    assert intro_prints.argv("/v.mkv") == ["/bin/fpcalc", "-raw", "-json", "-length", "600", "/v.mkv"]
    assert calls == []


def test_a_file_fpcalc_cannot_read_gives_no_prints(monkeypatch):
    from backend.services import intro_prints

    monkeypatch.setattr(media_tools, "program", lambda name: "/bin/fpcalc")
    monkeypatch.setattr(
        intro_prints, "run_bounded", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 3, "", "no audio")
    )
    assert intro_prints.read("/v.mkv") is None


def test_the_household_runner_is_fpcalc(monkeypatch):
    from backend.services import intro_prints

    seen = []
    monkeypatch.setattr(intro_prints, "read", lambda path: seen.append(path) or "{}")
    assert video_intros._fpcalc("/v.mkv") == "{}" and seen == ["/v.mkv"]
