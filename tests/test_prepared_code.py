"""Kiboto's code is prepared once, when a version is put in place, and not at every start: the web
process may not write beside its own code, so nothing ever kept what Python had prepared."""

import fcntl
import importlib.util
import multiprocessing
import os
import signal
import sys
import threading
import time

import pytest

from backend.services import native_update as nu
from backend.services import prepared_code

SCRIPT = os.path.join("backend", "services", "prepared_code.py")
UNIT = os.path.join("packaging", "kiboto-door.service")


@pytest.fixture
def release(tmp_path, monkeypatch):
    """A release folder with its own small Python environment, and `sync` recorded."""
    rel = tmp_path / "releases" / "1.0.0-a"
    (rel / "backend" / "services").mkdir(parents=True)
    (rel / "backend" / "__init__.py").write_text("")
    (rel / "backend" / "main.py").write_text("NAME = 'one'\n")
    (rel / "backend" / "services" / "deep.py").write_text("X = 1\n")
    site = tmp_path / "venvs" / "k" / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}" / "site-packages"
    (site / "lib").mkdir(parents=True)
    (site / "lib" / "__init__.py").write_text("Y = 2\n")
    (site / "lib" / "broken_example.py").write_text("this is not ( python\n")
    (tmp_path / "venvs" / "k" / "bin").mkdir()
    os.symlink(sys.executable, tmp_path / "venvs" / "k" / "bin" / "python")
    os.symlink(tmp_path / "venvs" / "k", rel / "venv")
    synced = []
    monkeypatch.setattr(prepared_code, "_on_disk", synced.append)
    monkeypatch.setattr(prepared_code, "WORKERS", 1)
    return rel, site, synced


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _bytes(path):
    with open(path, "rb") as f:
        return f.read()


def pyc(path):
    return importlib.util.cache_from_source(str(path))


def test_a_release_and_its_packages_are_prepared_once(release):
    rel, site, synced = release
    before = os.stat(rel).st_mtime_ns
    assert prepared_code.prepare(str(rel)) == []
    for src in (rel / "backend" / "main.py", rel / "backend" / "services" / "deep.py", site / "lib" / "__init__.py"):
        assert os.path.exists(pyc(src)), src
    assert synced == [str(rel / "backend"), os.path.realpath(site)]  # on the disk before it is marked
    assert os.stat(rel).st_mtime_ns == before  # the versions kept are ordered by their folders' times
    # done: the next start changes nothing, though a package's broken example has no copy
    stamp = os.stat(pyc(rel / "backend" / "main.py")).st_mtime_ns
    assert prepared_code.prepare(str(rel)) == [] and len(synced) == 2
    assert os.stat(pyc(rel / "backend" / "main.py")).st_mtime_ns == stamp


def test_a_changed_file_is_never_run_from_an_old_copy(release):
    rel, _, _ = release
    main = rel / "backend" / "main.py"
    prepared_code.prepare(str(rel))
    main.write_text("NAME = 'another'\n")  # the mark is still there and says it is all prepared
    code = "import sys, backend.main as m; print(m.NAME, file=sys.stderr)"
    assert nu._run([sys.executable, "-c", code], cwd=str(rel)) == (0, "another")


def test_half_a_file_a_power_cut_left_is_made_again(release):
    rel, _, _ = release
    main = rel / "backend" / "main.py"
    prepared_code.prepare(str(rel))
    whole = _bytes(pyc(main))
    _cut_short(rel, main)
    assert prepared_code.prepare(str(rel)) == []
    assert _bytes(pyc(main)) == whole


def _mark_of(rel):
    return rel / "backend" / "__pycache__" / prepared_code.MARK


def _cut_short(rel, source):
    """What a power cut or a full disk leaves: no mark, and a copy whose head is good, so Python takes
    it for a whole one."""
    _mark_of(rel).unlink(missing_ok=True)
    whole = _bytes(pyc(source))
    with open(pyc(source), "wb") as f:
        f.write(whole[:20])


def _starts(rel):
    code = "import sys, backend.main as m, backend.services.deep; print(m.NAME, file=sys.stderr)"
    return nu._run([sys.executable, "-B", "-c", code], cwd=str(rel))


def test_a_copy_cut_short_in_a_folder_that_takes_no_changes_does_not_stop_kiboto(release, monkeypatch):
    """No file can be made or removed there, only emptied. Stood in for: root, who runs this, may write
    anywhere, and so may the tests on CI."""
    rel, _, _ = release
    prepared_code.prepare(str(rel))
    deep = rel / "backend" / "services" / "deep.py"
    _cut_short(rel, deep)
    assert _starts(rel)[0] != 0  # that is what must not stay
    folder = os.path.dirname(pyc(deep))
    real_remove, real_compile = os.remove, prepared_code.compileall.compile_dir

    def remove(path, **k):
        if os.path.dirname(path) == folder:
            raise PermissionError(13, "Permission denied", path)
        real_remove(path, **k)

    def compile_dir(where, **k):
        real_compile(where, **k)
        if where == str(rel / "backend"):
            os.truncate(pyc(deep), 0)  # as it was left: no new copy came in its place

    with monkeypatch.context() as m:
        m.setattr(prepared_code.os, "remove", remove)
        m.setattr(prepared_code.compileall, "compile_dir", compile_dir)
        wrong = prepared_code.prepare(str(rel))
        assert len(wrong) == 1 and "deep.py has no whole copy" in wrong[0]
        assert not prepared_code._marked(str(_mark_of(rel)))[0]
        assert _starts(rel) == (0, "one")
    assert prepared_code.prepare(str(rel)) == []  # it takes changes again: the next start mends it
    assert prepared_code._is_whole(pyc(deep)) and _starts(rel) == (0, "one")


def test_a_copy_the_disk_took_only_half_of_is_found(release, monkeypatch):
    """compileall says nothing when a full disk takes only part of a copy."""
    rel, _, _ = release
    real = prepared_code.compileall.compile_dir
    main = rel / "backend" / "main.py"

    def short(folder, **k):
        real(folder, **k)
        if folder == str(rel / "backend"):
            _cut_short(rel, main)

    monkeypatch.setattr(prepared_code.compileall, "compile_dir", short)
    assert "main.py has no whole copy" in prepared_code.prepare(str(rel))[0]
    assert not os.path.exists(pyc(main)) and not _mark_of(rel).exists() and _starts(rel) == (0, "one")


def test_little_free_space_is_said_and_nothing_is_begun(release, monkeypatch):
    rel, _, synced = release
    prepared_code.prepare(str(rel))
    _cut_short(rel, rel / "backend" / "main.py")
    monkeypatch.setattr(prepared_code, "SPARE", 1 << 62)
    assert "MB is free" in prepared_code.prepare(str(rel))[0] and len(synced) == 2
    assert not os.path.exists(pyc(rel / "backend" / "main.py")) and _starts(rel) == (0, "one")
    monkeypatch.setattr(prepared_code, "SPARE", 0)  # there is space again
    assert prepared_code.prepare(str(rel)) == [] and _mark_of(rel).exists()


def test_without_a_mark_to_write_nothing_is_begun_and_a_run_cut_off_three_times_is_the_last(release, monkeypatch):
    rel, _, _ = release
    prepared_code.prepare(str(rel))
    _mark_of(rel).unlink()
    began = []

    def cut_off(folder, **k):
        began.append(folder)
        raise SystemExit

    monkeypatch.setattr(prepared_code.compileall, "compile_dir", cut_off)
    _mark_of(rel).mkdir()  # nothing can be written there
    assert len(prepared_code.prepare(str(rel))) == 1 and began == []
    _mark_of(rel).rmdir()
    for _ in range(3):
        with pytest.raises(SystemExit):  # as the time limit ends it
            prepared_code.prepare(str(rel))
    assert "not tried again" in prepared_code.prepare(str(rel))[0] and len(began) == 3


def test_a_second_run_waits_and_then_has_nothing_to_do(release, monkeypatch):
    """Going back a minute after an update: the root service prepares that version at the same time. The
    second run must not say "done" over copies the first one has not brought to the disk yet."""
    rel, _, _ = release
    reached, go_on, synced = threading.Event(), threading.Event(), []

    def slow_disk(folder):
        synced.append(folder)
        reached.set()
        assert go_on.wait(20)

    monkeypatch.setattr(prepared_code, "_on_disk", slow_disk)
    said = []
    runs = [threading.Thread(target=lambda: said.append(prepared_code.prepare(str(rel)))) for _ in range(2)]
    runs[0].start()
    assert reached.wait(20)
    runs[1].start()
    runs[1].join(0.3)
    assert runs[1].is_alive() and len(synced) == 1  # it began nothing of its own
    assert not prepared_code._marked(str(_mark_of(rel)))[0]
    go_on.set()
    for r in runs:
        r.join(20)
    assert said == [[], []] and len(synced) == 2  # the code and its packages, once each


@pytest.mark.single_thread
def test_the_lock_ends_with_the_run_and_not_with_a_worker_left_behind(release):
    rel, _, _ = release
    with prepared_code._one_run(str(rel)):
        worker = multiprocessing.get_context("fork").Process(target=signal.pause, daemon=True)
        worker.start()
    fd = os.open(rel, os.O_RDONLY)
    try:
        deadline = time.monotonic() + 10  # the worker closes its copy as soon as it runs
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                assert time.monotonic() < deadline, "a worker still holds the lock"
                time.sleep(0.02)
        assert worker.is_alive()
    finally:
        os.close(fd)
        worker.kill()
        worker.join(5)
    assert prepared_code.prepare(str(rel) + "-gone")[0].startswith(f"{rel}-gone: ")


def test_without_a_whole_disk_write_nothing_is_marked(release, monkeypatch):
    rel, _, _ = release

    def full(folder):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(prepared_code, "_on_disk", full)
    wrong = prepared_code.prepare(str(rel))
    assert len(wrong) == 2 and not prepared_code._marked(str(_mark_of(rel)))[0]
    assert not os.path.exists(pyc(rel / "backend" / "main.py"))


def test_only_the_disk_the_code_is_on_is_written(monkeypatch, tmp_path):
    class Libc:
        answer = 0
        asked: list = []

        def syncfs(self, fd):
            self.asked.append(os.path.samestat(os.fstat(fd), os.stat(tmp_path)))
            return self.answer

    monkeypatch.setattr(prepared_code.ctypes, "CDLL", lambda *a, **k: Libc())
    prepared_code._on_disk(str(tmp_path))
    assert Libc.asked == [True]
    Libc.answer = -1
    with pytest.raises(OSError, match="could not be written"):
        prepared_code._on_disk(str(tmp_path))


def test_what_goes_wrong_is_said_and_is_only_an_exit_code(release, capsys, monkeypatch):
    rel, site, _ = release
    monkeypatch.setattr(prepared_code.os, "umask", lambda m: 0)
    monkeypatch.setattr(prepared_code.os, "nice", lambda n: 0)
    assert prepared_code.main(["x"]) == 2
    assert prepared_code.main(["x", str(rel)]) == 0
    os.remove(rel / "venv")  # a release whose environment is gone
    assert prepared_code.main(["x", str(rel)]) == 1
    assert "starts a little slower" in capsys.readouterr().err
    for words in ("cpython-1\n", "", "cpython-1 try 2\n"):  # another Python's, or half a mark
        _mark_of(rel).write_text(words)
        assert prepared_code._marked(str(_mark_of(rel))) == (False, 0)


def test_the_script_needs_nothing_of_kiboto(tmp_path):
    """It prepares a kept release from before it, with that release's own Python: standard library only."""
    import ast

    tree = ast.parse(_read(SCRIPT))
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert names <= set(sys.stdlib_module_names)
    assert nu._run([sys.executable, "-I", os.path.abspath(SCRIPT)])[0] == 2


def test_the_root_service_prepares_the_code_before_anything_of_kiboto_runs():
    """A first install, an update an older version made and a machine that lost power all pass here."""
    lines = [x.strip() for x in _read(UNIT).splitlines()]
    starts = [x for x in lines if x.startswith("ExecStart")]
    here = "/opt/kiboto/current"
    # "-": a failure never keeps the service from starting, and neither does a hang
    assert starts[0] == f"ExecStartPre=-/usr/bin/timeout -k 10 180 {here}/venv/bin/python -I {here}/{SCRIPT} {here}"


def test_the_updater_prepares_a_version_and_a_failure_is_only_logged(tmp_path, caplog):
    seen = []
    rel = str(tmp_path / "releases" / "2.0.0-b")
    assert nu.prepare_code(rel, lambda cmd, **k: seen.append(cmd) or (0, "")) is True
    assert seen == [[f"{rel}/venv/bin/python", "-I", os.path.abspath(SCRIPT), rel]]
    assert nu.prepare_code(rel, lambda cmd, **k: (1, "no space left")) is False
    assert "no space left" in caplog.text

    def no_python(cmd, **k):
        raise PermissionError("not allowed")

    assert nu.prepare_code(rel, no_python) is False
    limits = []
    nu.prepare_code(rel, lambda cmd, timeout, **k: limits.append(timeout) or (0, ""), limit=60)
    assert limits == [60]


def test_the_version_to_go_back_to_is_prepared_too(tmp_path, monkeypatch):
    """`kiboto revert` runs that version's own code: one from before this cannot prepare itself."""
    from backend.services import host_door

    prefix = str(tmp_path)
    before = tmp_path / "releases" / "1.0.0-a"
    before.mkdir(parents=True)
    seen = []

    def run(cmd, **k):
        seen.append(cmd[-1])
        return 0, ""

    assert nu.prepare_kept(prefix, run) is False and seen == []  # a first install has none
    (tmp_path / "previous").write_text(f"{before}\n")
    assert nu.prepare_kept(prefix, run) is True and seen == [str(before)]
    (tmp_path / "previous").write_text("/etc\n")  # never a folder outside the releases
    assert nu.prepare_kept(prefix, run) is False and len(seen) == 1

    # once, a minute after the root service started, not at every round
    rounds = []
    monkeypatch.setattr(host_door.time, "sleep", lambda s: None)
    monkeypatch.setattr(nu, "after_cut_off", lambda: rounds.append("cut off"))
    monkeypatch.setattr(nu, "prepare_kept", lambda: rounds.append("kept"))
    host_door.watch_unfinished_updates(rounds=3)
    assert rounds == ["cut off", "kept", "cut off", "cut off"]
