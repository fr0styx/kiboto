"""install.sh holds Debian's daily package jobs while it installs (7 Dec 2026). unattended-upgrade
ends with an error when the install holds dpkg's lock, and a stopped timer comes back by itself (apt
restarts both when it is updated; a missed run then starts at once), so a fresh install was left with
a failed apt-daily-upgrade.service. The timers are masked for the install and given back after it."""

import os
import subprocess
from pathlib import Path

INSTALL = Path(__file__).resolve().parents[1] / "packaging" / "install.sh"
TEXT = INSTALL.read_text(encoding="utf-8")
BLOCK = TEXT[TEXT.index('DEBIAN_JOBS="') : TEXT.index("# Secure Boot: the firmware")]

# systemctl as a stand-in: notes every call; the active, failed and busy units and the time a unit
# failed are read from files in its folder
SYSTEMCTL = r"""#!/bin/sh
D=$(dirname "$0")/..
echo "$*" >> "$D/calls"
case "$1" in
  is-active)
    shift 2
    for u in "$@"; do
      grep -qx "$u" "$D/active" 2>/dev/null && exit 0
      if grep -qx "$u" "$D/busy" 2>/dev/null; then
        n=$(cat "$D/busy-count" 2>/dev/null || echo 0)
        echo $((n + 1)) > "$D/busy-count"
        [ "$n" -lt 2 ] && exit 0
      fi
    done
    exit 3 ;;
  is-failed) grep -qx "$3" "$D/failed" 2>/dev/null && exit 0; exit 1 ;;
  show) cat "$D/at-$6" 2>/dev/null; exit 0 ;;
  *) exit 0 ;;
esac
"""


def _run(tmp_path, body: str, *, active=(), failed=(), busy=(), at=None, systemctl=True):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    if systemctl:
        (bin_ / "systemctl").write_text(SYSTEMCTL)
        (bin_ / "journalctl").write_text('#!/bin/sh\necho "unattended-upgrade: Lock could not be acquired"\n')
        for f in ("systemctl", "journalctl"):
            os.chmod(bin_ / f, 0o755)
    (tmp_path / "active").write_text("".join(u + "\n" for u in active))
    (tmp_path / "failed").write_text("".join(u + "\n" for u in failed))
    (tmp_path / "busy").write_text("".join(u + "\n" for u in busy))
    for unit, when in (at or {}).items():
        (tmp_path / f"at-{unit}").write_text(f"@{when}\n")
    # no real waiting: sleep is a no-op
    script = 'say() { echo "$*"; }\ndie() { echo "die: $*"; exit 1; }\nsleep() { :; }\n' + BLOCK + body
    path = f"{bin_}:{os.environ['PATH']}" if systemctl else str(bin_)
    done = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, env={**os.environ, "PATH": path})
    calls = (tmp_path / "calls").read_text().splitlines() if (tmp_path / "calls").exists() else []
    return done, calls


TIMERS = ("apt-daily.timer", "apt-daily-upgrade.timer")


def test_the_timers_are_masked_for_the_install_and_started_again_after(tmp_path):
    done, calls = _run(tmp_path, "hold_debian_jobs\nrelease_debian_jobs\n", active=TIMERS)
    assert done.returncode == 0, done.stderr
    mask = calls.index("mask --runtime -q --now apt-daily.timer apt-daily-upgrade.timer")
    unmask = calls.index("unmask --runtime -q apt-daily.timer apt-daily-upgrade.timer")
    start = calls.index("start apt-daily.timer apt-daily-upgrade.timer")
    assert mask < unmask < start
    assert not [c for c in calls if c.startswith("reset-failed")]


def test_a_timer_that_was_off_before_stays_off(tmp_path):
    done, calls = _run(tmp_path, "hold_debian_jobs\nrelease_debian_jobs\n", active=("apt-daily.timer",))
    assert done.returncode == 0, done.stderr
    assert "start apt-daily.timer" in calls
    assert not [c for c in calls if c.startswith("start") and "apt-daily-upgrade.timer" in c]


def test_a_run_that_failed_during_the_install_is_cleared_and_said(tmp_path):
    unit = "apt-daily-upgrade.service"
    done, calls = _run(
        tmp_path, "hold_debian_jobs\nrelease_debian_jobs\n", active=TIMERS, failed=(unit,), at={unit: 9999999999}
    )
    assert done.returncode == 0, done.stderr
    assert f"reset-failed {unit}" in calls
    assert "failed while Kiboto was being installed" in done.stdout and "Lock could not be acquired" in done.stdout
    assert calls.index(f"reset-failed {unit}") < calls.index("start apt-daily.timer apt-daily-upgrade.timer")


def test_a_failure_from_before_the_install_stays(tmp_path):
    unit = "apt-daily-upgrade.service"
    done, calls = _run(tmp_path, "hold_debian_jobs\nrelease_debian_jobs\n", failed=(unit,), at={unit: 1})
    assert done.returncode == 0, done.stderr
    assert f"show -p InactiveEnterTimestamp --timestamp=unix --value {unit}" in calls
    assert f"reset-failed {unit}" not in calls and "failed while" not in done.stdout


def test_a_failure_without_a_readable_time_stays(tmp_path):
    unit = "apt-daily.service"
    done, calls = _run(tmp_path, "hold_debian_jobs\nrelease_debian_jobs\n", failed=(unit,))
    assert done.returncode == 0, done.stderr
    assert f"reset-failed {unit}" not in calls


def test_a_run_already_going_finishes_before_the_install_goes_on(tmp_path):
    done, calls = _run(tmp_path, "hold_debian_jobs\necho holding-done\n", busy=("apt-daily-upgrade.service",))
    assert done.returncode == 0, done.stderr
    waits = [c for c in calls if c == "is-active -q apt-daily.service apt-daily-upgrade.service"]
    assert len(waits) == 3  # busy twice, then finished
    assert "Waiting for Debian's daily package job to finish" in done.stdout
    assert done.stdout.rstrip().endswith("holding-done")


def test_a_run_that_never_ends_is_waited_for_a_limited_time(tmp_path):
    done, calls = _run(
        tmp_path, "KIBOTO_JOBS_WAIT=4\nhold_debian_jobs\necho holding-done\n", active=("apt-daily-upgrade.service",)
    )
    assert done.returncode == 0, done.stderr
    assert len([c for c in calls if c.startswith("is-active -q apt-daily.service")]) == 5
    assert "holding-done" in done.stdout


def test_the_timers_come_back_when_the_install_stops(tmp_path):
    done, calls = _run(tmp_path, 'hold_debian_jobs\ndie "no network"\n', active=TIMERS)
    assert done.returncode == 1 and "die: no network" in done.stdout
    assert "unmask --runtime -q apt-daily.timer apt-daily-upgrade.timer" in calls
    assert "start apt-daily.timer apt-daily-upgrade.timer" in calls


def test_holding_twice_keeps_the_first_record_and_release_runs_once(tmp_path):
    done, calls = _run(
        tmp_path, "hold_debian_jobs\nhold_debian_jobs\nrelease_debian_jobs\nrelease_debian_jobs\n", active=TIMERS
    )
    assert done.returncode == 0, done.stderr
    assert len([c for c in calls if c.startswith("mask")]) == 1
    assert len([c for c in calls if c.startswith("unmask")]) == 1


def test_without_systemd_nothing_is_held(tmp_path):
    done, _calls = _run(tmp_path, 'hold_debian_jobs\necho "since=[$JOBS_SINCE]"\n', systemctl=False)
    assert done.returncode == 0, done.stderr
    assert "since=[]" in done.stdout


def test_both_installs_hold_the_jobs_from_the_packages_to_the_end():
    for branch in ("--from)", '--image | "")'):
        part = TEXT[TEXT.index("\n  " + branch) :]
        part = part[: part.index(";;")]
        assert part.index("stay_on_debian13") < part.index("hold_debian_jobs;") < part.index(" packages;")
        assert part.index("say_where") < part.index("release_debian_jobs") < part.index('rm -f "$ETC/install-started"')
    # the hand-off to Kiboto's own updater comes first and holds nothing
    assert "hold_debian_jobs" not in TEXT[TEXT.index("hand_off_if_managed() {") : TEXT.index("must_be_fresh() {")]
