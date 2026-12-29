"""B6a/b: on Kiboto OS a failed daily install of Debian's security fixes, and fixes that wait for a
restart, are each told once; the Updates card says when the last install failed."""

import pytest

from backend.services import security_updates as su

FAILED = "Result=exit-code\nExecMainStatus=100\nInactiveEnterTimestamp=Mon 2026-11-30 06:12:01 UTC\n"
FINE = "Result=success\nExecMainStatus=0\nInactiveEnterTimestamp=Tue 2026-12-01 06:10:00 UTC\n"


@pytest.fixture
def machine(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    (tmp_path / "run").mkdir()
    sent = []
    return tmp_path, sent, lambda **k: sent.append(k)


def _run(out, code=0):
    return lambda cmd, timeout=0: (code, out)


def test_the_last_run_is_read_from_systemd():
    assert su.last_run(_run(FAILED)) == {"failed": True, "when": "Mon 2026-11-30 06:12:01 UTC"}
    assert su.last_run(_run(FINE))["failed"] is False
    assert su.last_run(_run("", code=1)) == {"failed": False, "when": ""}  # no systemd: nothing to tell
    assert su.last_run(_run("Result=success\nExecMainStatus=1\n"))["failed"] is True


def test_a_failed_install_is_told_once_and_again_after_the_next_failure(machine):
    root, sent, send = machine
    assert su.watch(_run(FAILED), send, root=str(root)) == ["failed"]
    assert sent[0]["event_type"] == "security" and sent[0]["level"] == "warning"
    assert sent[0]["text"]["title_key"] == "alert.security_updates_failed.title"
    assert su.watch(_run(FAILED), send, root=str(root)) == []  # the same failure, an hour later
    assert su.watch(_run(FINE), send, root=str(root)) == []
    assert su.watch(_run(FAILED.replace("11-30", "12-02")), send, root=str(root)) == ["failed"]


def test_fixes_that_wait_for_a_restart_are_told_once_until_the_restart(machine):
    root, sent, send = machine
    (root / "run" / "reboot-required").write_text("*** System restart required ***\n")
    (root / "run" / "reboot-required.pkgs").write_text("linux-image-6.12.9-amd64\nlibc6\nlibc6\n")
    assert su.restart_needs(str(root)) == ["linux-image-6.12.9-amd64", "libc6"]
    assert su.watch(_run(FINE), send, root=str(root)) == ["restart"]
    said = sent[-1]
    assert said["message"].startswith("A new Linux kernel is waiting.") and "libc6" not in str(said)
    assert said["text"]["msg_key"] == "alert.security_updates_restart.kernel" and said["text"]["params"] == {}
    assert "tonight at 03:00" in sent[-1]["message"]
    assert su.watch(_run(FINE), send, root=str(root)) == []
    (root / "run" / "reboot-required").unlink()  # restarted
    assert su.restart_needs(str(root)) is None
    su.watch(_run(FINE), send, root=str(root))
    (root / "run" / "reboot-required").write_text("")
    assert su.watch(_run(FINE), send, root=str(root)) == ["restart"]  # a new restart is needed


def test_the_updates_card_hears_of_a_failed_install(machine):
    root, _, _ = machine
    assert su.status(str(root), run=_run(FAILED))["failed"] is True
    assert su.status(str(root), run=_run(FINE))["failed"] is False


def test_the_scheduler_looks_every_hour_and_only_on_a_machine_set_up_for_kiboto(monkeypatch):
    from backend import runtime
    from backend.services import scheduler

    calls = []
    monkeypatch.setattr(su, "watch", lambda: calls.append(1))
    monkeypatch.setattr(scheduler, "_SECURITY_WATCH", {"at": 0.0})
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    scheduler._maybe_watch_security(10000.0)
    assert calls == []  # in a container the NAS updates itself
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    scheduler._maybe_watch_security(10000.0 + 3601)
    scheduler._maybe_watch_security(10000.0 + 3700)
    assert calls == [1]
