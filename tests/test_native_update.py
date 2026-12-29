"""A new Kiboto version on a machine it runs on without a container: made ready beside the running
one from the same signed image, switched by a helper that outlives the restart, and switched back,
with the data as it was, when the new version does not hold."""

import io
import json
import os
import re
import tarfile

import pytest

from backend.services import docker_client, release_floor
from backend.services import native_update as nu


def tar_of(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


IMAGE = {
    "backend": tar_of({"backend/__init__.py": b'__version__ = "9.9.9"\n', "backend/main.py": b"print('hi')\n"}),
    "static": tar_of({"static/index.html": b"<html></html>"}),
    "app.py": tar_of({"app.py": b"# app\n"}),
    "requirements.lock": tar_of({"requirements.lock": b"fastapi==1 --hash=sha256:aa\n"}),
}


class Docker:
    """Stands in for Docker: an image whose /app holds `parts`."""

    def __init__(self, monkeypatch, parts=None, created=201):
        self.parts = dict(IMAGE if parts is None else parts)
        self.created = created
        self.asked = []
        monkeypatch.setattr(docker_client, "request", self.request)
        monkeypatch.setattr(docker_client, "raw_request", self.raw)

    def request(self, method, path, body=None, **k):
        self.asked.append((method, path))
        if path == "/containers/create":
            assert body["Cmd"] == ["true"] and body["NetworkDisabled"] is True  # nothing of the image runs
            return self.created, {"Id": "c1"}
        if method == "GET":
            return 200, {
                "Config": {"Env": ["PATH=/usr/bin", "BUILD_COMMIT=abc1234", "BUILD_DATE=2026-11-21", "SECRET=x"]}
            }
        return 204, None

    def raw(self, method, path, body=None, **k):
        part = path.split("%2Fapp%2F")[-1].split("/app/")[-1]
        return (200, self.parts[part]) if part in self.parts else (404, b"")


def test_the_environment_is_named_by_its_requirements(tmp_path):
    a, b = tmp_path / "a.lock", tmp_path / "b.lock"
    a.write_text("x==1\n")
    b.write_text("x==2\n")
    assert nu.lock_key(str(a)) == nu.lock_key(str(a)) != nu.lock_key(str(b))
    assert len(nu.lock_key(str(a))) == 16


def test_kibotos_files_are_copied_out_of_the_image_and_nothing_runs(tmp_path, monkeypatch):
    docker = Docker(monkeypatch)
    build = nu.extract("ghcr.io/x/kiboto@sha256:1", str(tmp_path / "rel"))
    assert build == {"BUILD_COMMIT": "abc1234", "BUILD_DATE": "2026-11-21"}  # nothing else of its environment
    assert (tmp_path / "rel" / "backend" / "main.py").read_text() == "print('hi')\n"
    assert (tmp_path / "rel" / "static" / "index.html").exists() and (tmp_path / "rel" / "requirements.lock").exists()
    assert (tmp_path / "rel" / "build.env").read_text() == "BUILD_COMMIT=abc1234\nBUILD_DATE=2026-11-21\n"
    assert docker.asked[-1] == ("DELETE", "/containers/c1?force=true")
    assert not [a for a in docker.asked if "/start" in a[1]]


def test_an_image_that_is_not_kiboto_is_refused_and_cleaned_up(tmp_path, monkeypatch):
    docker = Docker(monkeypatch, parts={"backend": IMAGE["backend"]})
    with pytest.raises(nu.UpdateFailed, match="has no static"):
        nu.extract("img", str(tmp_path / "rel"))
    assert docker.asked[-1] == ("DELETE", "/containers/c1?force=true")
    Docker(monkeypatch, created=404)
    with pytest.raises(nu.UpdateFailed, match="could not be opened"):
        nu.extract("img", str(tmp_path / "rel2"))


class Runs:
    """Pretend commands: `python -m venv <dir>` makes the folder; `fail` names a word that fails."""

    def __init__(self):
        self.ran = []
        self.fail = None

    def __call__(self, cmd, timeout=60, cwd=None, env=None):
        self.ran.append(cmd)
        if self.fail and self.fail in " ".join(cmd):
            return 1, "it did not work"
        if cmd[1:3] == ["-m", "venv"]:
            os.makedirs(os.path.join(cmd[-1], "bin"), exist_ok=True)
            with open(os.path.join(cmd[-1], "bin", "python"), "w") as f:
                f.write("")
        return 0, ""

    def did(self, word):
        return [c for c in self.ran if word in " ".join(c)]


def _release(tmp_path, name, lock="x==1\n"):
    rel = tmp_path / "releases" / name
    rel.mkdir(parents=True)
    (rel / "requirements.lock").write_text(lock)
    return str(rel)


def test_versions_with_the_same_requirements_share_one_environment(tmp_path):
    run = Runs()
    one, two = _release(tmp_path, "one"), _release(tmp_path, "two")
    venv = nu.venv_for(one, str(tmp_path), run)
    assert os.path.realpath(os.path.join(one, "venv")) == os.path.realpath(venv)
    assert len(run.did("pip")) == 1 and "--require-hashes" in run.did("pip")[0]
    assert nu.venv_for(two, str(tmp_path), run) == venv and len(run.did("pip")) == 1  # nothing installed again
    other = _release(tmp_path, "three", lock="x==2\n")
    assert nu.venv_for(other, str(tmp_path), run) != venv and len(run.did("pip")) == 2


def test_an_environment_that_was_not_finished_is_made_again(tmp_path):
    run = Runs()
    rel = _release(tmp_path, "one")
    run.fail = "pip"
    with pytest.raises(nu.UpdateFailed, match="Python packages could not be installed"):
        nu.venv_for(rel, str(tmp_path), run)
    assert not os.listdir(tmp_path / "venvs")
    half = tmp_path / "venvs" / nu.lock_key(os.path.join(rel, "requirements.lock"))
    (half / "bin").mkdir(parents=True)  # a power cut during an earlier try
    run.fail = None
    nu.venv_for(rel, str(tmp_path), run)
    assert (half / ".ready").exists() and len(run.did("pip")) == 2


def test_the_new_version_is_made_ready_or_leaves_nothing(tmp_path, monkeypatch):
    Docker(monkeypatch)
    run = Runs()
    rel = nu.prepare("img", "9.9.9", str(tmp_path), run)
    assert os.path.basename(rel).startswith("9.9.9-") and os.path.islink(os.path.join(rel, "venv"))
    assert run.did("import backend.runtime")  # it loads on this machine before anything is switched
    assert run.did("prepared_code.py")[0][-1] == rel  # and its code is prepared while the old one serves
    run.fail = "prepared_code.py"
    assert os.path.isdir(nu.prepare("img", "9.9.9", str(tmp_path / "again"), run))  # never a reason to fail
    run.fail = "import backend.runtime"
    with pytest.raises(nu.UpdateFailed, match="does not load here"):
        nu.prepare("img", "9.9.10", str(tmp_path), run)
    assert [n for n in os.listdir(tmp_path / "releases")] == [os.path.basename(rel)]
    Docker(
        monkeypatch,
        parts={"backend": tar_of({"../outside.py": b"x"}), **{k: v for k, v in IMAGE.items() if k != "backend"}},
    )
    with pytest.raises(nu.UpdateFailed):
        nu.prepare("img", "9.9.11", str(tmp_path), Runs())
    assert not (tmp_path / "outside.py").exists() and not (tmp_path / "releases" / "outside.py").exists()


def test_switching_is_one_step_and_remembers_the_version_before(tmp_path):
    a, b = _release(tmp_path, "a"), _release(tmp_path, "b")
    assert nu.point_at(a, str(tmp_path)) == ""
    assert os.path.realpath(tmp_path / "current") == os.path.realpath(a) and not (tmp_path / "previous").exists()
    assert nu.point_at(b, str(tmp_path)) == os.path.realpath(a)
    assert os.path.realpath(tmp_path / "current") == os.path.realpath(b)
    assert (tmp_path / "previous").read_text().strip() == os.path.realpath(a)
    assert nu.point_at(b, str(tmp_path)) == os.path.realpath(b)  # the same again changes nothing
    assert (tmp_path / "previous").read_text().strip() == os.path.realpath(a)


def _health(monkeypatch, answers):
    answers = list(answers)

    class Res:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return io.StringIO(json.dumps(self.body))

        def __exit__(self, *a):
            return False

    def urlopen(url, timeout=5):
        a = answers.pop(0) if len(answers) > 1 else answers[0]
        if a is None:
            raise OSError("connection refused")
        return Res({"status": a})

    monkeypatch.setattr(nu.urllib.request, "urlopen", urlopen)


def test_healthy_means_ok_and_staying_ok(monkeypatch):
    _health(monkeypatch, [None, "starting", "ok"])
    assert nu.healthy(8082, timeout=5, dwell=0, sleep=lambda s: None) == (True, "ok for 0 s")
    _health(monkeypatch, ["ok", "degraded"])
    monkeypatch.setattr(nu, "DEGRADED_FOR_SECS", 0.0)  # "degraded" for its whole minute
    assert nu.healthy(8082, timeout=5, dwell=60, sleep=lambda s: None) == (
        False,
        "the app reported a failed part (degraded)",
    )
    _health(monkeypatch, [None])
    assert nu.healthy(8082, timeout=0.05, dwell=0, sleep=lambda s: None) == (False, "the new version did not answer")
    _health(monkeypatch, [None])
    crash_loop = nu.healthy(8082, timeout=30, dwell=0, sleep=lambda s: None, stopped=lambda: 3)
    assert crash_loop == (False, "the new version stops as soon as it starts")  # no need to wait the whole time
    assert nu.restarts(lambda cmd, timeout=10: (0, "4")) == 4 and nu.restarts(lambda cmd, timeout=10: (1, "")) == 0
    _health(monkeypatch, ["starting"])
    assert nu.healthy(8082, timeout=0.05, dwell=0, sleep=lambda s: None)[1] == "the new version did not report ok"


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A machine running version `a` with `b` made ready; records what the helper does."""
    a, b = _release(tmp_path, "a"), _release(tmp_path, "b")
    nu.point_at(a, str(tmp_path))
    data = tmp_path / "data"
    data.mkdir()
    steps = []
    results = []
    from backend.services import data_snapshot, self_updater

    snapshots = []
    monkeypatch.setattr(
        data_snapshot,
        "take_snapshot",
        lambda d, **k: steps.append("snapshot") or snapshots.append(k.get("extra") or {}) or str(tmp_path / "snap"),
    )
    monkeypatch.setattr(data_snapshot, "restore_snapshot", lambda s, d: steps.append("restore") or [])
    monkeypatch.setattr(
        self_updater, "write_update_result", lambda d, result, why="", **k: results.append((result, why))
    )

    def run(cmd, timeout=60, cwd=None, env=None):
        if cmd[1] == "show":
            return 0, "0"
        steps.append(
            " ".join(cmd[:2])
            + (":" + os.path.basename(os.path.realpath(tmp_path / "current")) if cmd[1] == "start" else "")
        )
        return 0, ""

    return {
        "prefix": str(tmp_path),
        "a": a,
        "b": b,
        "data": str(data),
        "steps": steps,
        "results": results,
        "run": run,
        "snapshots": snapshots,
    }


def test_the_helper_switches_and_keeps_the_new_version_when_it_holds(machine, monkeypatch):
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (True, "ok for 20 s"))
    assert nu.apply(machine["b"], machine["data"], 8082, "img", machine["prefix"], machine["run"]) == "updated"
    assert machine["steps"] == ["systemctl stop", "snapshot", "systemctl start:b"]  # data saved while nothing runs
    assert machine["snapshots"][0]["from_release"] == "a"  # the data belongs to the version before
    assert machine["results"] == [("updated", "ok for 20 s")]
    assert os.path.realpath(os.path.join(machine["prefix"], "current")) == os.path.realpath(machine["b"])


def test_a_version_that_does_not_hold_is_taken_back_with_the_data_as_it_was(machine, monkeypatch):
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (False, "the new version did not answer"))
    assert nu.apply(machine["b"], machine["data"], 8082, "img", machine["prefix"], machine["run"]) == "rolled_back"
    assert machine["steps"] == [
        "systemctl stop",
        "snapshot",
        "systemctl start:b",
        "systemctl stop",
        "restore",
        "systemctl reset-failed",
        "systemctl start:a",
    ]
    assert machine["results"] == [("rolled_back", "the new version did not answer")]
    assert os.path.realpath(os.path.join(machine["prefix"], "current")) == os.path.realpath(machine["a"])
    assert not os.path.exists(machine["b"])  # the version that failed is removed
    assert not os.path.exists(os.path.join(machine["prefix"], "previous"))  # and is nobody's previous version


def test_without_a_snapshot_nothing_is_switched(machine, monkeypatch):
    from backend.services import data_snapshot

    def full(d, **k):
        raise OSError("No space left on device")

    monkeypatch.setattr(data_snapshot, "take_snapshot", full)
    assert nu.apply(machine["b"], machine["data"], 8082, "img", machine["prefix"], machine["run"]) == "not_applied"
    assert machine["steps"] == ["systemctl stop", "systemctl start:a"]
    assert machine["results"][0][0] == "not_applied" and "No space left" in machine["results"][0][1]


def test_data_that_cannot_be_put_back_is_said(machine, monkeypatch):
    from backend.services import data_snapshot

    def broken(s, d):
        raise OSError("read error")

    monkeypatch.setattr(nu, "healthy", lambda port, **k: (False, "it did not report ok"))
    monkeypatch.setattr(data_snapshot, "restore_snapshot", broken)
    assert nu.apply(machine["b"], machine["data"], 8082, "img", machine["prefix"], machine["run"]) == "recovery_pending"
    assert machine["steps"][-1] == "systemctl stop" and not machine["results"]
    assert nu._marked(machine["prefix"])["undoing"]
    monkeypatch.setattr(data_snapshot, "restore_snapshot", lambda s, d: [])
    assert nu.finish(machine["prefix"], machine["run"]) == "rolled_back"
    assert machine["steps"][-1] == "systemctl start:a"


def test_old_versions_go_but_never_the_current_or_the_previous(tmp_path):
    rels = [_release(tmp_path, f"v{i}") for i in range(6)]
    for i, r in enumerate(rels):
        os.symlink(tmp_path / "venvs" / "k", os.path.join(r, "venv"))
        os.utime(r, (1000 + i, 1000 + i))
    nu.point_at(rels[0], str(tmp_path))  # an old one is still the previous version
    nu.point_at(rels[5], str(tmp_path))
    nu.prune(str(tmp_path), keep=2)
    assert sorted(os.listdir(tmp_path / "releases")) == ["v0", "v4", "v5"]
    nu.prune(str(tmp_path / "nothing-here"))  # no folder: nothing to do


def test_the_switch_is_handed_to_a_helper_that_outlives_the_restart(tmp_path, monkeypatch):
    Docker(monkeypatch)
    nu.point_at(_release(tmp_path, "a"), str(tmp_path))
    run = Runs()
    rel = nu.start("img@sha256:1", "9.9.9", "/var/lib/kiboto", 8082, str(tmp_path), run)
    cmd = run.did("systemd-run")[0]
    assert cmd[cmd.index("-m") :] == [
        "-m",
        "backend.services.native_update",
        "apply",
        rel,
        "/var/lib/kiboto",
        "8082",
        "img@sha256:1",
    ]
    assert "--collect" in cmd and any(a.startswith("--unit") or a == "--unit" for a in cmd)
    assert os.path.realpath(tmp_path / "current").endswith("/a")  # nothing switched yet: the helper does that
    with pytest.raises(nu.UpdateBusy):  # the helper is on its way: a second update waits for it
        nu.start("img", "9.9.11", "/var/lib/kiboto", 8082, str(tmp_path), run)
    nu._let_go(nu._take_over(str(tmp_path)))  # the helper took the lock and finished
    run.fail = "systemd-run"
    with pytest.raises(nu.UpdateFailed, match="could not be handed over"):
        nu.start("img", "9.9.10", "/var/lib/kiboto", 8082, str(tmp_path), run)
    assert len(os.listdir(tmp_path / "releases")) == 2  # a and the first new one; the refused one is gone


def test_the_helpers_entry(monkeypatch, capsys):
    monkeypatch.setattr(nu.time, "sleep", lambda s: None)
    seen = []
    monkeypatch.setattr(
        nu, "apply", lambda rel, data, port, image="": seen.append((rel, data, port, image)) or "updated"
    )
    assert nu.main(["x", "apply", "/opt/kiboto/releases/b", "/var/lib/kiboto", "8082", "img"]) == 0
    assert seen == [("/opt/kiboto/releases/b", "/var/lib/kiboto", 8082, "img")]
    monkeypatch.setattr(nu, "apply", lambda *a: "rolled_back")
    assert nu.main(["x", "apply", "r", "d", "8082"]) == 1
    assert nu.main(["x"]) == 2 and "usage" in capsys.readouterr().out


def test_the_runner_answers_for_a_missing_or_stuck_tool():
    assert nu._run(["true"]) == (0, "")
    assert nu._run(["no-such-tool-kb"])[0] == 127
    assert nu._run(["sleep", "5"], timeout=0.2)[0] == 124


@pytest.fixture
def finished(machine):
    """Version `a` was made ready to its end: it has the link to its Python environment."""
    os.symlink(machine["prefix"], os.path.join(machine["a"], "venv"))
    return machine


def _snapshot(tmp_path, from_release, kind="update", name="20261122-171952-before-update"):
    snap = tmp_path / "data" / "backups" / "pre-update" / name
    snap.mkdir(parents=True)
    (snap / "manifest.json").write_text(
        json.dumps({"kind": kind, "from_release": from_release, "created_at": 5.0, "files": []})
    )
    return str(snap)


def test_the_versions_to_go_back_to_are_releases_still_here(finished, tmp_path, monkeypatch):
    from backend.services import data_snapshot

    monkeypatch.setattr(data_snapshot, "snapshot_root", lambda d: str(tmp_path / "data" / "backups" / "pre-update"))
    nu.point_at(finished["b"], finished["prefix"])
    _snapshot(tmp_path, "a", name="3-before-update")
    _snapshot(tmp_path, "gone-1", name="2-before-update")
    _snapshot(tmp_path, "b", name="1-before-update")  # the version running now is not one to go back to
    _snapshot(tmp_path, "a", kind="revert", name="0-before-revert")
    _snapshot(tmp_path, "../etc", name="00-odd")
    got = nu.versions_to_go_back_to(finished["data"], finished["prefix"])
    assert [(v["id"], v["tag"], v["image_available"]) for v in got] == [
        ("3-before-update", "a", True),
        ("2-before-update", "gone-1", False),
    ]
    assert got[1]["version"] == "gone"


def test_going_back_puts_the_release_and_its_data_back_together(machine, tmp_path, monkeypatch):
    nu.point_at(machine["b"], machine["prefix"])
    snap = _snapshot(tmp_path, "a")
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (True, "ok for 20 s"))
    assert nu.back(snap, machine["data"], 8082, machine["prefix"], machine["run"]) == "reverted"
    assert machine["steps"] == ["systemctl stop", "snapshot", "restore", "systemctl reset-failed", "systemctl start:a"]
    assert machine["snapshots"][-1] == {"kind": "revert"}  # the data of now is kept too
    assert machine["results"] == [("reverted", "ok for 20 s")]


def test_going_back_to_a_release_that_is_gone_changes_nothing(machine, tmp_path):
    snap = _snapshot(tmp_path, "gone-1")
    assert nu.back(snap, machine["data"], 8082, machine["prefix"], machine["run"]) == "not_reverted"
    assert machine["steps"] == [] and "no longer here" in machine["results"][0][1]


def test_going_back_says_when_the_data_could_not_be_put_back_or_it_did_not_hold(machine, tmp_path, monkeypatch):
    from backend.services import data_snapshot

    snap = _snapshot(tmp_path, "a")

    def broken(s, d):
        raise OSError("read error")

    monkeypatch.setattr(data_snapshot, "restore_snapshot", broken)
    assert nu.back(snap, machine["data"], 8082, machine["prefix"], machine["run"]) == "recovery_pending"
    assert machine["steps"][-1] == "systemctl stop" and not machine["results"]
    assert nu._marked(machine["prefix"])["data_changed"]
    monkeypatch.setattr(data_snapshot, "restore_snapshot", lambda s, d: [])
    assert nu.finish(machine["prefix"], machine["run"]) == "not_reverted"
    assert machine["steps"][-1] == "systemctl start:a" and nu._marked(machine["prefix"]) is None
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (False, "the new version did not answer"))
    assert nu.back(snap, machine["data"], 8082, machine["prefix"], machine["run"]) == "not_reverted"


def test_a_version_gone_back_to_that_does_not_start_hands_back_to_the_one_before(machine, tmp_path, monkeypatch):
    """A3: the machine was left on the older version that did not run, with no way back from the page."""
    nu.point_at(machine["b"], machine["prefix"])
    snap = _snapshot(tmp_path, "a")
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (False, "the new version did not answer"))
    assert nu.back(snap, machine["data"], 8082, machine["prefix"], machine["run"]) == "not_reverted"
    assert os.path.basename(os.path.realpath(os.path.join(machine["prefix"], "current"))) == "b"
    assert machine["steps"][-2:] == ["systemctl reset-failed", "systemctl start:b"]
    assert machine["steps"].count("restore") == 2  # the earlier data in, then today's data back
    assert "runs again" in machine["results"][-1][1]


def test_going_back_is_handed_to_a_helper(finished, tmp_path, monkeypatch):
    from backend.services import data_snapshot

    monkeypatch.setattr(data_snapshot, "snapshot_root", lambda d: str(tmp_path / "data" / "backups" / "pre-update"))
    snap = _snapshot(tmp_path, "a")
    with pytest.raises(nu.UpdateFailed, match="not available"):  # the version running now is no way back
        nu.start_back(
            "20261122-171952-before-update", finished["data"], 8082, finished["prefix"], lambda c, timeout=60: (0, "")
        )
    nu.point_at(finished["b"], finished["prefix"])
    seen = []
    nu.start_back(
        "20261122-171952-before-update",
        finished["data"],
        8082,
        finished["prefix"],
        lambda cmd, timeout=60: seen.append(cmd) or (0, ""),
    )
    handed = [c for c in seen if c[0] == "systemd-run"]
    ready = [c for c in seen if "prepared_code.py" in " ".join(c)]
    assert ready[0][-1] == os.path.realpath(finished["a"]) and seen.index(ready[0]) < seen.index(handed[0])
    assert handed[0][-4:] == ["back", snap, finished["data"], "8082"]
    with pytest.raises(nu.UpdateFailed, match="not available"):
        nu.start_back("nope", finished["data"], 8082, finished["prefix"], lambda cmd, timeout=60: (0, ""))
    with pytest.raises(nu.UpdateBusy):  # its helper is on its way
        nu.start_back(
            "20261122-171952-before-update", finished["data"], 8082, finished["prefix"], lambda c, timeout=60: (0, "")
        )
    nu._let_go(nu._take_over(finished["prefix"]))
    monkeypatch.setattr(nu.time, "sleep", lambda s: None)
    with pytest.raises(nu.UpdateFailed, match="could not be handed over"):
        nu.start_back(
            "20261122-171952-before-update",
            finished["data"],
            8082,
            finished["prefix"],
            lambda cmd, timeout=60: (0, "not-found") if cmd[0] == "systemctl" else (1, "no"),
        )


def test_the_helpers_entry_for_going_back(monkeypatch):
    monkeypatch.setattr(nu.time, "sleep", lambda s: None)
    monkeypatch.setattr(nu, "back", lambda snap, data, port: "reverted")
    assert nu.main(["x", "back", "/snap", "/var/lib/kiboto", "8082"]) == 0
    monkeypatch.setattr(nu, "back", lambda snap, data, port: "not_reverted")
    assert nu.main(["x", "back", "/snap", "/var/lib/kiboto", "8082"]) == 1


def test_a_new_release_names_itself_by_its_build(tmp_path):
    rel = tmp_path / "releases" / "edge-20261122171949"
    (rel / "backend").mkdir(parents=True)
    (rel / "backend" / "__init__.py").write_text('__version__ = "2.0.6"\n')
    (rel / "build.env").write_text("BUILD_COMMIT=cdfc4287aba5ecfca797b1ee501096cab774758e\n")
    named = nu._named_by_its_build(str(rel))
    assert os.path.basename(named).startswith("2.0.6-cdfc428-") and os.path.isdir(named) and not rel.exists()
    assert nu._shown(os.path.basename(named)) == "2.0.6 (cdfc428)"
    assert nu._shown("edge-20261122171949") == "edge"
    bare = tmp_path / "releases" / "new-1"
    bare.mkdir()
    assert nu._named_by_its_build(str(bare)) == str(bare)  # nothing to name it by


INSTALL_SH = """#!/bin/sh
HELD="linux-image-amd64 zfs-dkms docker.io"
TOOLS="smartmontools hdparm nvme-cli \\
docker.io samba \\
python3-venv"
say() { :; }
"""


class Dpkg(Runs):
    def __init__(self, installed, apt_fails=0):
        super().__init__()
        self.installed, self.apt_fails = set(installed), apt_fails

    def __call__(self, cmd, timeout=60, cwd=None, env=None):
        self.ran.append(cmd)
        if cmd[0] == "dpkg-query":
            return (
                (0, "install ok installed")
                if cmd[-1] in self.installed
                else (1, f"no packages found matching {cmd[-1]}")
            )
        if cmd[:2] == ["apt-get", "install"]:
            assert env and env.get("DEBIAN_FRONTEND") == "noninteractive"
            if self.apt_fails:
                self.apt_fails -= 1
                return 100, "E: Unable to locate package"
            self.installed.update(c for c in cmd[5:] if not c.startswith("--"))
        return 0, ""


def _with_install_sh(tmp_path, text=INSTALL_SH):
    rel = tmp_path / "rel"
    (rel / "packaging").mkdir(parents=True)
    (rel / "packaging" / "install.sh").write_text(text)
    return str(rel)


def test_the_tools_a_version_installs_are_read_from_its_install_script(tmp_path):
    rel = _with_install_sh(tmp_path)
    assert nu.tools_of(rel) == ["smartmontools", "hdparm", "nvme-cli", "samba", "python3-venv"]  # docker.io is held
    assert nu.tools_of(str(tmp_path / "nothing")) == []
    assert nu.tools_of(_with_install_sh(tmp_path / "x", 'TOOLS="ok $(reboot) -y bad;name"\n')) == ["ok"]


def test_a_tool_the_new_version_needs_is_installed_before_the_switch(tmp_path):
    rel = _with_install_sh(tmp_path)
    run = Dpkg({"smartmontools", "nvme-cli", "samba", "python3-venv"})
    assert nu.add_missing_tools(rel, run) == ["hdparm"]
    assert run.did("apt-get install") == [
        ["apt-get", "install", "-y", "-qq", "--no-install-recommends", "-o", "DPkg::Lock::Timeout=600", "hdparm"]
    ]
    assert nu.add_missing_tools(rel, run) == [] and len(run.did("apt-get install")) == 1  # nothing missing now


def test_out_of_date_package_lists_are_read_again_and_a_failure_does_not_stop_the_update(tmp_path):
    rel = _with_install_sh(tmp_path)
    run = Dpkg({"smartmontools", "nvme-cli", "samba", "python3-venv"}, apt_fails=1)
    assert nu.add_missing_tools(rel, run) == ["hdparm"]
    assert run.did("apt-get update") and len(run.did("apt-get install")) == 2 and "hdparm" in run.installed
    run = Dpkg(set(), apt_fails=2)
    assert nu.add_missing_tools(rel, run) == ["smartmontools", "hdparm", "nvme-cli", "samba", "python3-venv"]
    assert not run.installed  # said in the log; the update goes on


def test_the_helper_starts_the_door_on_the_version_it_switches_to(machine, monkeypatch):
    followed = []
    monkeypatch.setattr(nu, "_door_follows", lambda rel, run: machine["steps"].append("door:" + os.path.basename(rel)))
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (False, "the new version did not answer"))
    nu.apply(machine["b"], machine["data"], 8082, "img", machine["prefix"], machine["run"])
    steps = machine["steps"]
    assert steps.index("door:b") < steps.index("systemctl start:b")  # before Kiboto starts on it
    assert steps.index("door:a") < steps.index("systemctl start:a")  # and back with the version before
    assert followed == []


def test_door_follows_puts_the_units_in_place_and_restarts_the_door(monkeypatch):
    seen = []
    monkeypatch.setattr(nu, "ensure_units", lambda rel, run, **k: seen.append((rel, k)) or [])
    nu._door_follows("/opt/kiboto/releases/x", None)
    assert seen == [("/opt/kiboto/releases/x", {})]  # no door_current: started again whatever it runs

    def broken(rel, run, **k):
        raise OSError("read-only /etc")

    monkeypatch.setattr(nu, "ensure_units", broken)
    nu._door_follows("/opt/kiboto/releases/x", None)  # said in the log; the update goes on


def test_the_helper_hands_back_only_the_snapshots_it_made(tmp_path, monkeypatch):
    """OS9-OSIMAGE-1/-12: never the whole data folder. Samba's private folder (password databases,
    msg.sock), root's logs and their rotated copies stay root's, also inside a snapshot root took."""
    data = tmp_path / "data"
    snap = data / "backups" / "pre-update" / "20261205-101010-before-update"
    (snap / "samba" / "private").mkdir(parents=True)
    (snap / "samba" / "private" / "passdb.tdb").write_text("x")
    (snap / "samba" / "smb.conf").write_text("x")
    (snap / "users.db").write_text("x")
    (snap / "door-audit.log").write_text("")
    (data / "samba" / "private" / "msg.sock").mkdir(parents=True)
    (data / "samba" / "private" / "passdb.tdb").write_text("x")
    (data / "secret.key").write_text("x")
    (data / "door-audit.log.1").write_text("")
    given = []
    real_chown = os.chown

    def chown(p, u, g, dir_fd=None, follow_symlinks=True):
        if isinstance(p, int) or dir_fd is None:
            return real_chown(p, u, g, dir_fd=dir_fd, follow_symlinks=follow_symlinks)  # fwalk's own use, none
        assert follow_symlinks is False  # never through a link, always in a folder held open
        given.append((p, u, g))

    def fchown(fd, u, g):
        given.append(("<top>", u, g))

    monkeypatch.setattr(
        nu.os, "chown", lambda p, u, g, **k: fchown(p, u, g) if isinstance(p, int) else chown(p, u, g, **k)
    )
    real_stat = os.stat
    monkeypatch.setattr(
        nu.os,
        "stat",
        lambda p, *a, **k: (
            os.stat_result((0o40700, 0, 0, 1, 999, 987, 0, 0, 0, 0)) if str(p) == str(data) else real_stat(p, *a, **k)
        ),
    )
    nu._hand_back(str(data))
    names = sorted(g[0] for g in given)
    assert names == sorted(["<top>", snap.name, "samba", "smb.conf", "users.db"])  # the snapshots folder itself first
    assert all(g[1:] == (999, 987) for g in given)
    given.clear()
    monkeypatch.setattr(nu.os, "stat", lambda p, *a, **k: os.stat_result((0o40700, 0, 0, 1, 0, 0, 0, 0, 0, 0)))
    nu._hand_back(str(data))
    assert given == []  # a folder that is root's: nothing changes
    nu._hand_back(str(tmp_path / "missing"))


def test_the_helper_hands_back_before_each_start(machine, monkeypatch):
    monkeypatch.setattr(nu, "_hand_back", lambda d: machine["steps"].append("hand back"))
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (False, "no"))
    nu.apply(machine["b"], machine["data"], 8082, "img", machine["prefix"], machine["run"])
    steps = machine["steps"]
    for i, step in enumerate(steps):
        if step.startswith("systemctl start"):
            assert steps[i - 1] == "hand back", steps


def test_a_download_with_empty_files_is_refused_and_downloaded_again(tmp_path, monkeypatch):
    empty = {
        **IMAGE,
        "backend": tar_of({"backend/__init__.py": b"", "backend/main.py": b""}),
        "packaging": tar_of({"packaging/kiboto.service": b""}),
    }
    docker = Docker(monkeypatch, parts=empty)
    with pytest.raises(nu.UpdateFailed, match="damaged"):
        nu.prepare("ghcr.io/x/kiboto@sha256:ab", "9.9.9", str(tmp_path), Runs())
    assert ("DELETE", "/images/ghcr.io/x/kiboto@sha256:ab") in docker.asked  # the next try downloads it again
    assert os.listdir(tmp_path / "releases") == []
    docker = Docker(monkeypatch, parts={**IMAGE, "packaging": tar_of({"packaging/kiboto.service": b""})})
    with pytest.raises(nu.UpdateFailed, match="damaged"):  # a version is there, but a service file is empty
        nu.prepare("img", "9.9.9", str(tmp_path), Runs())
    monkeypatch.setattr(docker_client, "request", lambda *a, **k: (409, "image is in use"))
    nu._forget("img")  # one that cannot go is said, nothing more


def test_an_empty_service_file_is_never_put_in_place(tmp_path):
    rel = tmp_path / "rel"
    (rel / "packaging").mkdir(parents=True)
    (rel / "packaging" / "kiboto.service").write_text("")
    (rel / "packaging" / "kiboto-door.service").write_text("[Unit]\n")
    units = tmp_path / "units"
    units.mkdir()
    (units / "kiboto.service").write_text("[Unit]\nDescription=Kiboto\n")
    assert nu.ensure_units(str(rel), Runs(), str(units), door_current=lambda: True) == ["kiboto-door.service"]
    assert (units / "kiboto.service").read_text() == "[Unit]\nDescription=Kiboto\n"  # an empty one would mask it


def test_a_start_systemd_refuses_is_an_answer_at_once(machine, monkeypatch):
    def run(cmd, timeout=60, cwd=None, env=None):
        if cmd[1] == "start" and os.path.realpath(os.path.join(machine["prefix"], "current")) == os.path.realpath(
            machine["b"]
        ):
            return 1, "Failed to start kiboto.service: Unit kiboto.service is masked.\n"
        return machine["run"](cmd, timeout, cwd, env)

    monkeypatch.setattr(nu, "healthy", lambda port, **k: (True, "ok"))  # not asked for the version that did not start
    assert nu.apply(machine["b"], machine["data"], 8082, "img", machine["prefix"], run) == "rolled_back"
    assert machine["results"] == [
        (
            "rolled_back",
            "the new version could not be started: Failed to start kiboto.service: Unit kiboto.service is masked.",
        )
    ]


def test_the_result_goes_to_the_data_folders_owner(tmp_path, monkeypatch):
    from backend.services import self_updater

    data = tmp_path / "data"
    data.mkdir()
    given = []
    monkeypatch.setattr(nu.os, "geteuid", lambda: 0)
    monkeypatch.setattr(nu.os, "fchown", lambda fd, u, g: given.append((os.fstat(fd).st_ino, u, g)))
    real_stat = os.stat
    owner = {"uid": 999}
    monkeypatch.setattr(
        nu.os,
        "stat",
        lambda p, *a, **k: (
            os.stat_result((0o40700, 0, 0, 1, owner["uid"], 987, 0, 0, 0, 0))
            if str(p) == str(data)
            else real_stat(p, *a, **k)
        ),
    )
    nu._record(str(data), "rolled_back", "it did not hold", to_image="img")
    assert given == [((data / self_updater.RESULT_FILE).lstat().st_ino, 999, 987)]  # never by its name
    assert json.loads((data / self_updater.RESULT_FILE).read_text())["result"] == "rolled_back"
    given.clear()
    owner["uid"] = 0
    nu._record(str(data), "updated")
    assert given == []  # a folder that is root's: nothing changes
    monkeypatch.setattr(nu.os, "stat", lambda p, *a, **k: (_ for _ in ()).throw(OSError("gone")))
    nu._record(str(data), "updated")  # said in the log, nothing more


def test_going_back_to_a_version_before_kiboto_without_root_runs_it_as_root(tmp_path):
    drop_in = tmp_path / "web-user.conf"
    drop_in.write_text("[Service]\nUser=kiboto\n")
    new, old = tmp_path / "new", tmp_path / "old"
    (new / "backend" / "services").mkdir(parents=True)
    (new / "backend" / "services" / "web_user.py").write_text("")
    (old / "backend" / "services").mkdir(parents=True)
    run = Runs()
    nu._root_for_older(str(new), run, str(drop_in))
    assert drop_in.exists() and run.ran == []  # a version that knows the user kiboto keeps it
    nu._root_for_older(str(old), run, str(drop_in))
    assert not drop_in.exists() and run.ran == [["systemctl", "daemon-reload"]]
    nu._root_for_older(str(old), run, str(drop_in))  # nothing left to take away


def test_python_environments_no_kept_version_uses_go_with_the_versions(tmp_path):
    run = Runs()
    rels = [_release(tmp_path, f"v{i}", lock=f"x=={i}\n") for i in range(4)]
    venvs = [nu.venv_for(r, str(tmp_path), run) for r in rels]
    shared = _release(tmp_path, "v4", lock="x==3\n")  # the newest shares its environment with v3
    nu.venv_for(shared, str(tmp_path), run)
    building = tmp_path / "venvs" / "being-made"
    building.mkdir()  # no .ready yet: an update is making it right now
    for i, r in enumerate([*rels, shared]):
        os.utime(r, (1000 + i, 1000 + i))
    nu.point_at(rels[1], str(tmp_path))  # an old one is still the previous version
    nu.point_at(shared, str(tmp_path))
    nu.prune(str(tmp_path), keep=2)
    assert sorted(os.listdir(tmp_path / "releases")) == ["v1", "v3", "v4"]
    left = set(os.listdir(tmp_path / "venvs"))
    assert left == {os.path.basename(venvs[1]), os.path.basename(venvs[3]), "being-made"}
    assert nu.prune_venvs(str(tmp_path / "nothing-here")) == []


def test_an_image_older_than_the_lowest_version_is_not_installed(tmp_path, monkeypatch):
    """Read from the image's own code: the version the caller names does not count."""
    old = {**IMAGE, "backend": tar_of({"backend/__init__.py": b'__version__ = "2.0.5"\n', "backend/main.py": b"x\n"})}
    Docker(monkeypatch, parts=old)
    run = Runs()
    with pytest.raises(
        nu.UpdateFailed,
        match=r"installs Kiboto " + re.escape(release_floor.shown()) + r" or newer, and the image is 2\.0\.5",
    ):
        nu.prepare("img", "9.9.9", str(tmp_path), run)  # named as a new version: still refused
    assert not os.listdir(tmp_path / "releases") and not run.did("pip")  # nothing of it ran
    nameless = {
        **IMAGE,
        "backend": tar_of({"backend/__init__.py": b'__version__ = "dev"\n', "backend/main.py": b"x\n"}),
    }
    Docker(monkeypatch, parts=nameless)
    with pytest.raises(nu.UpdateFailed, match="does not say which version"):
        nu.prepare("img", "9.9.9", str(tmp_path), Runs())


@pytest.mark.parametrize(
    "line, found",
    [
        ('__version__ = "2.0.6"', (2, 0, 6)),
        ('__version__ = "2.0.7-rc1"', (2, 0, 7)),
        ('__version__ = "10.2.30"', (10, 2, 30)),
        ("__version__ = 'x'", None),
        ('version = "2.0.7"', None),
    ],
)
def test_the_version_is_read_from_the_image(tmp_path, line, found):
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "__init__.py").write_text('"""Kiboto."""\n' + line + "\n")
    assert nu.version_of(str(tmp_path)) == found
    assert nu.version_of(str(tmp_path / "nothing")) is None


def test_the_lowest_version_is_at_most_the_release_that_ships_it():
    """The floor may be the next patch release (the one that ships the fix raises the version to it),
    never further ahead; until then the version running counts (release_floor.floor)."""
    from backend import __version__

    lowest = tuple(int(x) for x in nu.LOWEST_VERSION.split("."))
    major, minor, patch = (int(x) for x in __version__.split("-")[0].split("."))
    assert lowest <= (major, minor, patch + 1)
    assert release_floor.floor() == min(lowest, (major, minor, patch))


@pytest.mark.parametrize(
    "running, floor",
    [("2.1.3", (2, 1, 3)), ("2.1.4", (2, 1, 4)), ("2.2.0-rc1", (2, 1, 4)), ("2.1.3-dev", (2, 1, 3))],
)
def test_the_floor_is_the_lowest_version_or_the_running_one_if_lower(monkeypatch, running, floor):
    import backend

    monkeypatch.setattr(release_floor, "LOWEST_VERSION", "2.1.4")
    monkeypatch.setattr(backend, "__version__", running)
    assert release_floor.floor() == floor
    assert release_floor.below_floor((2, 1, 2)) and release_floor.below_floor(None)
    assert not release_floor.below_floor(floor)


def _image_of(version: str) -> dict:
    body = f'__version__ = "{version}"\n'.encode()
    return {**IMAGE, "backend": tar_of({"backend/__init__.py": body, "backend/main.py": b"x\n"})}


@pytest.fixture
def at_216(monkeypatch):
    """This machine runs 2.1.6 with the floor at 2.1.4 (OS10-DOOR-7)."""
    import backend

    monkeypatch.setattr(release_floor, "LOWEST_VERSION", "2.1.4")
    monkeypatch.setattr(backend, "__version__", "2.1.6")


def test_an_older_image_above_the_floor_needs_an_administrators_password(tmp_path, monkeypatch, at_216):
    Docker(monkeypatch, parts=_image_of("2.1.5"))
    with pytest.raises(nu.UpdateFailed, match=re.escape(release_floor.NEEDS_PASSWORD)):
        nu.prepare("img", "9.9.9", str(tmp_path), Runs(), older_ok=False)  # the name asked for does not count
    assert not os.listdir(tmp_path / "releases")
    checked = []
    monkeypatch.setattr(release_floor, "admin_said_yes", lambda user_id, password: checked.append(user_id) or True)
    assert nu.prepare("img", "2.1.5", str(tmp_path), Runs(), older_ok=release_floor.AdminWord("u1", "pw"))
    assert checked == ["u1"]


def test_below_the_floor_is_refused_even_with_a_password(tmp_path, monkeypatch, at_216):
    Docker(monkeypatch, parts=_image_of("2.1.3"))
    with pytest.raises(nu.UpdateFailed, match=r"installs Kiboto 2\.1\.4 or newer, and the image is 2\.1\.3"):
        nu.prepare("img", "2.1.3", str(tmp_path), Runs(), older_ok=True)


def test_a_newer_image_never_asks_for_the_password(tmp_path, monkeypatch, at_216):
    Docker(monkeypatch, parts=_image_of("2.1.7"))

    def never(user_id, password):
        raise AssertionError("the password is checked only for an older version")

    monkeypatch.setattr(release_floor, "admin_said_yes", never)
    assert nu.prepare("img", "2.1.7", str(tmp_path), Runs(), older_ok=release_floor.AdminWord("u1", "wrong"))


def test_a_wrong_password_for_an_older_image_installs_nothing(tmp_path, monkeypatch, at_216):
    from backend.services import admin_verifiers

    Docker(monkeypatch, parts=_image_of("2.1.5"))

    def wrong(user_id, password):
        raise PermissionError("The password is not right.")

    monkeypatch.setattr(admin_verifiers, "check_admin_here", wrong)
    with pytest.raises(PermissionError, match="not right"):
        nu.prepare("img", "2.1.5", str(tmp_path), Runs(), older_ok=release_floor.AdminWord("u1", "nope"))
    assert release_floor.admin_said_yes("u1", "") is False  # no password: nothing is checked, nothing older


def test_going_back_to_a_kept_release_below_the_floor_needs_the_password(finished, tmp_path, monkeypatch, at_216):
    from backend.services import data_snapshot

    monkeypatch.setattr(data_snapshot, "snapshot_root", lambda d: str(tmp_path / "data" / "backups" / "pre-update"))
    _snapshot(tmp_path, "a")
    nu.point_at(finished["b"], finished["prefix"])
    (tmp_path / "releases" / "a" / "backend").mkdir(parents=True, exist_ok=True)
    (tmp_path / "releases" / "a" / "backend" / "__init__.py").write_text('__version__ = "2.1.2"\n')
    seen = []
    run = lambda cmd, timeout=60: seen.append(cmd) or (0, "")  # noqa: E731
    sid = "20261122-171952-before-update"
    with pytest.raises(nu.UpdateFailed, match=re.escape(release_floor.NEEDS_PASSWORD)):
        nu._start_back_here(sid, finished["data"], 8082, finished["prefix"], run, older_ok=False)
    assert seen == []  # nothing was handed over
    nu._start_back_here(sid, finished["data"], 8082, finished["prefix"], run, older_ok=True)
    assert [c for c in seen if c[0] == "systemd-run"]
    nu._let_go(nu._take_over(finished["prefix"]))
    (tmp_path / "releases" / "a" / "backend" / "__init__.py").write_text('__version__ = "2.1.5"\n')
    seen.clear()
    nu._start_back_here(sid, finished["data"], 8082, finished["prefix"], run, older_ok=False)  # above the floor
    assert [c for c in seen if c[0] == "systemd-run"]


def test_the_door_passes_the_password_on_and_checks_it_only_when_needed(monkeypatch):
    from backend.services import host_door

    assert set(host_door.OPERATIONS["update.start"].args) == {"image", "version", "user_id", "password"}
    assert set(host_door.OPERATIONS["update.back"].args) == {"snapshot_id", "user_id", "password"}
    asked = {}
    monkeypatch.setattr(nu, "start_back", lambda sid, data, port, **kw: asked.update(kw))
    host_door._update_back("s1", "u1", "pw")
    word = asked["older_ok"]
    assert isinstance(word, release_floor.AdminWord) and (word.user_id, word.password) == ("u1", "pw")
    from backend.services import image_signature

    monkeypatch.setattr(image_signature, "install_allowed", lambda image: "sha256:1")
    monkeypatch.setattr(image_signature, "pinned_ref", lambda image, digest: image + "@" + digest)
    monkeypatch.setattr(nu, "start", lambda *a, **kw: asked.update(kw) or "rel")
    assert host_door._update_start("img", "2.1.5", "u2", "pw2") == "rel"
    assert asked["older_ok"].user_id == "u2" and asked["unpack"] == "img@sha256:1"


class Images:
    """Docker's image list, and what was asked to be removed."""

    def __init__(self, monkeypatch, images, refuse=()):
        self.images, self.refuse, self.deleted = images, set(refuse), []
        monkeypatch.setattr(nu.docker_client, "request", self.request)

    def request(self, method, path, body=None, **k):
        if method == "GET" and path == "/images/json":
            return 200, self.images
        if method == "DELETE" and path.startswith("/images/"):
            image_id = path.split("/images/", 1)[1].split("?", 1)[0]
            self.deleted.append(image_id)
            return (409, "image is being used by a container") if image_id in self.refuse else (200, [])
        return 404, None


def test_after_an_update_holds_kibotos_images_go_and_nothing_else(monkeypatch):
    from backend import legacy_names

    images = Images(
        monkeypatch,
        [
            {"Id": "sha256:new", "RepoTags": ["ghcr.io/fr0styx/kiboto:2.0.7"], "RepoDigests": []},
            {"Id": "sha256:digest-only", "RepoTags": None, "RepoDigests": ["ghcr.io/fr0styx/kiboto@sha256:ab"]},
            {"Id": "sha256:old-name", "RepoTags": [f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:latest"]},
            {"Id": "sha256:app", "RepoTags": ["lscr.io/linuxserver/jellyfin:latest"], "RepoDigests": []},
            {"Id": "sha256:lookalike", "RepoTags": ["ghcr.io/fr0styx/kiboto-evil:1"], "RepoDigests": []},
            {"Id": "sha256:in-use", "RepoTags": ["ghcr.io/fr0styx/kiboto:edge"]},
        ],
        refuse={"sha256:in-use"},
    )
    assert nu.forget_images() == ["sha256:new", "sha256:digest-only", "sha256:old-name"]
    assert "sha256:app" not in images.deleted and "sha256:lookalike" not in images.deleted


def test_a_docker_that_does_not_answer_is_not_an_update_failure(monkeypatch):
    def broken(*a, **k):
        raise nu.docker_client.DockerError(0, "no socket")

    monkeypatch.setattr(nu.docker_client, "request", broken)
    assert nu.forget_images() == []


@pytest.mark.parametrize(
    "ref, repo",
    [
        ("ghcr.io/fr0styx/kiboto:2.0.7", "ghcr.io/fr0styx/kiboto"),
        ("ghcr.io/fr0styx/kiboto@sha256:ab", "ghcr.io/fr0styx/kiboto"),
        ("localhost:5000/fr0styx/kiboto:x", "localhost:5000/fr0styx/kiboto"),
        ("busybox:1.37", "busybox"),
    ],
)
def test_the_repository_of_an_image_reference(ref, repo):
    assert nu._image_repo(ref) == repo


def test_the_installer_removes_the_image_it_copied_kiboto_out_of():
    with open(
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging", "install.sh"),
        encoding="utf-8",
    ) as f:
        text = f.read()
    part = text[text.index('--image | "")') :]
    part = part[: part.index(";;")]
    assert part.index("wait_up") < part.index('docker rmi "$image"') < part.index('rm -f "$ETC/install-started"')


def test_the_images_own_python_packages_come_along_when_they_fit_this_python(tmp_path, monkeypatch):
    here = f"python{nu.sys.version_info[0]}.{nu.sys.version_info[1]}"
    site = f"/opt/kiboto/venv/lib/{here}/site-packages"
    docker = Docker(monkeypatch)
    real = docker.request

    def with_site(method, path, body=None, **k):
        if method == "GET" and path.endswith("/json"):
            return 200, {"Config": {"Env": ["BUILD_COMMIT=abc1234", f"KIBOTO_SITE={site}"]}}
        return real(method, path, body, **k)

    monkeypatch.setattr(docker_client, "request", with_site)
    copied = []

    def run(cmd, timeout=60, cwd=None, env=None):
        copied.append(cmd)
        os.makedirs(os.path.join(cmd[-1], "fastapi"))
        return 0, ""

    rel = tmp_path / "rel"
    nu.extract("img", str(rel), str(tmp_path), run)
    assert copied == [["docker", "cp", f"c1:{site}", str(rel / "site-packages")]]
    # the environment takes them: no pip, nothing downloaded
    runs = Runs()
    venv = nu.venv_for(str(rel), str(tmp_path), runs)
    assert not runs.did("pip") and os.path.isdir(os.path.join(venv, "lib", here, "site-packages", "fastapi"))
    assert not (rel / "site-packages").exists()
    # a second version with the same requirements copies nothing: the environment is there
    copied.clear()
    nu.extract("img", str(tmp_path / "rel2"), str(tmp_path), run)
    assert copied == []


def test_packages_for_another_python_or_place_are_never_copied(tmp_path, monkeypatch):
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "requirements.lock").write_text("x==1\n")
    ran = []
    run = lambda cmd, timeout=60, cwd=None, env=None: ran.append(cmd) or (0, "")  # noqa: E731
    for site in ("/opt/kiboto/venv/lib/python2.7/site-packages", "/etc/x/python3.13/site-packages", ""):
        assert nu._site_from_image("c1", site, str(rel), str(tmp_path), run) is False
    here = f"python{nu.sys.version_info[0]}.{nu.sys.version_info[1]}"
    failing = lambda cmd, timeout=60, cwd=None, env=None: (1, "no such path")  # noqa: E731
    good = f"/opt/kiboto/venv/lib/{here}/site-packages"
    assert nu._site_from_image("c1", good, str(rel), str(tmp_path), failing) is False  # pip makes it then
    assert ran == []


class Zed(Dpkg):
    """dpkg-query answers with a version for the ZFS tools."""

    def __init__(self, installed, zfs="2.3.9-0+deb13u1", apt_fails=0):
        super().__init__(installed, apt_fails)
        self.zfs = zfs

    def __call__(self, cmd, timeout=60, cwd=None, env=None):
        if cmd[0] == "dpkg-query" and cmd[-1] == "zfsutils-linux" and self.zfs:
            self.ran.append(cmd)
            return 0, f"install ok installed {self.zfs}"
        return super().__call__(cmd, timeout, cwd, env)


def test_zfs_event_daemon_comes_at_the_zfs_tools_version_and_is_held():
    """B7: zfsutils-linux only recommends zfs-zed, so installs made with --no-install-recommends had no
    event daemon and a hot spare never took over."""
    run = Zed(set())
    assert nu.add_zfs_events(run) is True
    assert run.did("apt-get install") == [
        [
            "apt-get",
            "install",
            "-y",
            "-qq",
            "--no-install-recommends",
            "-o",
            "DPkg::Lock::Timeout=600",
            "--allow-change-held-packages",
            "zfs-zed=2.3.9-0+deb13u1",
        ]
    ]
    assert ["apt-mark", "hold", "zfs-zed"] in run.ran
    run.installed.add("zfs-zed")
    assert nu.add_zfs_events(run) is False and len(run.did("apt-get install")) == 1  # there now


def test_no_event_daemon_without_zfs_or_with_a_strange_version_or_when_apt_fails():
    run = Zed(set(), zfs="")
    assert nu.add_zfs_events(run) is False and not run.did("apt-get install")
    run = Zed(set(), zfs="2.3;reboot")
    assert nu.add_zfs_events(run) is False and not run.did("apt-get install")
    run = Zed(set(), apt_fails=1)
    assert nu.add_zfs_events(run) is False and not any(c[:2] == ["apt-mark", "hold"] for c in run.ran)


def test_missing_tools_also_bring_the_zfs_event_daemon(tmp_path):
    rel = _with_install_sh(tmp_path)
    run = Zed({"smartmontools", "hdparm", "nvme-cli", "samba", "python3-venv"})
    assert nu.add_missing_tools(rel, run) == []  # TOOLS are all there; zfs-zed is not one of them
    assert "zfs-zed=2.3.9-0+deb13u1" in run.installed


def test_an_update_whose_root_service_does_not_run_its_code_is_not_kept(monkeypatch, tmp_path):
    """A5: the page answered, the root service did not start, and the update was kept."""
    from backend import door
    from backend.services import native_update, web_user

    rel = tmp_path / "rel"
    (rel / "backend").mkdir(parents=True)
    (rel / "backend" / "a.py").write_text("x = 1\n")
    want = door.version(str(rel / "backend"))
    monkeypatch.setattr(web_user, "is_on", lambda: True)
    monkeypatch.setattr(door, "wait_open", lambda timeout=10.0, sock=None: True)
    monkeypatch.setattr(door, "call", lambda op, timeout=5, **k: "other:" + want.rsplit(":", 1)[-1])
    assert native_update.door_runs(str(rel)) == (True, "")  # the build part may differ, the code may not
    monkeypatch.setattr(door, "call", lambda op, timeout=5, **k: "x:000000000000")
    assert native_update.door_runs(str(rel))[0] is False
    monkeypatch.setattr(door, "call", lambda op, timeout=5, **k: (_ for _ in ()).throw(door.DoorError("no")))
    assert "did not answer" in native_update.door_runs(str(rel))[1]
    monkeypatch.setattr(door, "wait_open", lambda timeout=10.0, sock=None: False)
    assert "did not start" in native_update.door_runs(str(rel), wait=0)[1]
    monkeypatch.setattr(web_user, "is_on", lambda: False)
    assert native_update.door_runs(str(rel)) == (True, "")  # the page is root there: no root service


def test_the_console_goes_back_to_the_version_before_the_last_update(monkeypatch, tmp_path, capsys):
    """A5: `kiboto revert` when the page's Revert can't reach the root service; never the release
    running now (after a rolled-back update its snapshot is the newest), only one still here."""
    from backend.services import data_snapshot, native_update

    prefix = tmp_path / "opt"
    (prefix / "releases" / "2.1.1-abc").mkdir(parents=True)
    (prefix / "releases" / "2.1.1-abc" / "venv").symlink_to(tmp_path)
    (prefix / "releases" / "2.1.2-def").mkdir(parents=True)
    (prefix / "current").symlink_to(prefix / "releases" / "2.1.2-def")
    started = []
    monkeypatch.setattr(
        native_update, "_begin_back", lambda snap, data, port, prefix, run: started.append((snap["id"], port))
    )
    monkeypatch.setattr(native_update, "_older_all_the_same", lambda rel: True)
    snaps = [
        {"id": "s4", "kind": "update", "from_release": "2.1.2-def"},  # the running one: skipped
        {"id": "s3", "kind": "manual"},
        {"id": "s2", "kind": "update", "from_release": "2.1.1-abc"},
    ]
    monkeypatch.setattr(data_snapshot, "list_snapshots", lambda d: snaps)
    assert native_update.back_latest(str(tmp_path), prefix=str(prefix)) == 0
    assert started[0][0] == "s2" and "2.1.1" in capsys.readouterr().out
    assert native_update.main(["x", "back-latest", str(tmp_path)]) in (0, 1)

    def refused(*a):
        raise native_update.UpdateFailed("that earlier version is not available")

    monkeypatch.setattr(native_update, "_begin_back", refused)
    assert native_update.back_latest(str(tmp_path), prefix=str(prefix)) == 1
    monkeypatch.setattr(data_snapshot, "list_snapshots", lambda d: [])
    assert native_update.back_latest(str(tmp_path), prefix=str(prefix)) == 1


def test_the_checked_digest_names_the_image_that_is_unpacked():
    """A14: the door checked a digest, then unpacked by the tag, which could point elsewhere by then."""
    from backend.services import image_signature as sig

    d = "sha256:" + "b" * 64
    assert sig.pinned_ref("ghcr.io/fr0styx/kiboto:2.1.2", d) == "ghcr.io/fr0styx/kiboto@" + d
    assert sig.pinned_ref("ghcr.io/fr0styx/kiboto@" + d, d) == "ghcr.io/fr0styx/kiboto@" + d
    assert sig.pinned_ref("ghcr.io/someone/else:1", d) == "ghcr.io/someone/else:1"
    assert sig.pinned_ref("ghcr.io/fr0styx/kiboto:2.1.2", "") == "ghcr.io/fr0styx/kiboto:2.1.2"
    assert sig.pinned_ref("kiboto", d) == "kiboto"


def test_the_update_unpacks_what_it_is_told_to(monkeypatch, tmp_path):
    from backend.services import native_update

    seen = []
    monkeypatch.setattr(
        native_update, "prepare", lambda image, version, prefix, run, **_kw: seen.append(image) or str(tmp_path)
    )
    native_update.start(
        "repo:tag",
        "2.1.2",
        str(tmp_path),
        8082,
        prefix=str(tmp_path),
        run=lambda *a, **k: (0, ""),
        unpack="repo@sha256:x",
    )
    assert seen == ["repo@sha256:x"]


def test_a_503_with_degraded_is_read_and_a_passing_one_is_waited_out(monkeypatch):
    """The app answers "degraded" with a 503: urlopen raises, and the status is in the error's body.
    It was read as no answer, so a broken version was rolled back only after the whole wait, said as
    "did not answer". A part that is only slow to come up (degraded, then ok) is waited out."""
    import urllib.error

    answers = ["degraded", "degraded", "ok"]

    def urlopen(url, timeout=5):
        a = answers.pop(0) if len(answers) > 1 else answers[0]
        body = io.BytesIO(json.dumps({"status": a}).encode())
        if a == "degraded":
            raise urllib.error.HTTPError(url, 503, "Service Unavailable", {}, body)

        class Res:
            def __enter__(self):
                return io.StringIO(json.dumps({"status": a}))

            def __exit__(self, *e):
                return False

        return Res()

    monkeypatch.setattr(nu.urllib.request, "urlopen", urlopen)
    assert nu._health_status(8082) == "degraded"
    assert nu.healthy(8082, timeout=5, dwell=0, sleep=lambda s: None) == (True, "ok for 0 s")
    answers[:] = ["degraded"]
    monkeypatch.setattr(nu, "DEGRADED_FOR_SECS", 0.0)
    assert nu.healthy(8082, timeout=5, dwell=0, sleep=lambda s: None) == (
        False,
        "the app reported a failed part (degraded)",
    )


def test_the_root_service_is_waited_for_before_kiboto_starts(monkeypatch, tmp_path):
    """An update from a version whose web process ran as root: the door's first start hands the
    data folder over (chown -R), longer than the 120 s Kiboto's start is given, and the update was
    rolled back as "could not be started". The door's start job is waited for first, as long as the
    unit allows it."""
    (tmp_path / "kiboto-door.service").write_text("[Service]\n", encoding="utf-8")
    monkeypatch.setattr(nu, "UNIT_DIR", str(tmp_path))
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (True, "ok for 20 s"))
    ran = []

    def run(cmd, timeout=0):
        ran.append((cmd, timeout))
        return 0, ""

    assert nu._start_and_check(8082, run) == (True, "ok for 20 s")
    assert ran[0] == (["systemctl", "start", "kiboto-door.service"], nu.DOOR_START_SECS)
    assert ran[1][0] == ["systemctl", "start", nu.SERVICE]
    ran.clear()
    (tmp_path / "kiboto-door.service").unlink()  # the Companion, or a machine without the door
    nu._start_and_check(8082, run)
    assert ran[0][0] == ["systemctl", "start", nu.SERVICE]
