#!/usr/bin/env python3
"""Run one part of the browser tests in lanes: several test servers side by side on one CI runner.

    python scripts/e2e_lanes.py 3/6 --lanes 2      # part 3 of 6, in two lanes

A browser test mostly waits (for a page, an animation, a poll), so one at a time left a four-core
runner nearly idle. Each lane has a test server of its own, with its own port, data folder and
browsable folder, because the tests sign in, change the account's look and add people: two lanes
never see each other's changes.

Which lane runs which test follows from the tests pytest finds and their recorded times
(tests/e2e_timings.json): the longest first, each to the lane with the least so far. Every lane works
out the same plan, so every test runs in exactly one lane of one part, a new test included (it counts
as a middling one until its time is recorded). Each lane's log ends with its tests' times, to record.

The lane's pytest loads this file as a plugin (``-p scripts.e2e_lanes``) with KIBOTO_E2E_LANE=9/12.

Two lanes side by side make a page slower now and then, and a wait in a test runs out. Such a test runs
once more by itself when both lanes have ended, and the run's page says so. Only a wait that ran out is
tried again: a test that found something wrong fails the run at once, also when it happens rarely.

Two lanes, not more: with three on a four-core runner the pages slowed each other until waits ran
out, and the part took no less time (27 Dec 2026).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMINGS = ROOT / "tests" / "e2e_timings.json"
FIRST_PORT = 8082
TESTS_MIN = 8  # they take 2 to 3; a lane that hangs still shows its log, well inside the job's own limit
ALONE_MIN = 3
ALONE_MOST = 2  # more tests of one lane out of time are no accident


def parse_part(spec: str) -> tuple[int, int]:
    """``"3/6"`` -> ``(3, 6)``."""
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", spec or "")
    part, parts = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    if not 1 <= part <= parts:
        raise ValueError(f"must look like 3/6 (part/parts), got {spec!r}")
    return part, parts


def plan(tests: list[str], lanes: int, times: dict[str, float]) -> list[list[str]]:
    """Shares the tests out over the lanes: longest first, each to the lane with the least so far."""
    usual = statistics.median(times.values()) if times else 1.0
    todo = sorted(tests, key=lambda t: (-times.get(t, usual), t))
    out: list[list[str]] = [[] for _ in range(lanes)]
    load = [0.0] * lanes
    for t in todo:
        i = min(range(lanes), key=lambda n: (load[n], n))
        out[i].append(t)
        load[i] += times.get(t, usual)
    return out


def lanes_of(part: int, parts: int, lanes: int) -> list[int]:
    """The lanes (from 1, of parts * lanes) this part's runner takes: one from each round, so the
    runners are as evenly loaded as the lanes."""
    return [part + n * parts for n in range(lanes)]


def pytest_collection_modifyitems(config, items):
    spec = os.environ.get("KIBOTO_E2E_LANE")
    if not spec:
        return
    lane, lanes = parse_part(spec)
    times = json.loads(TIMINGS.read_text(encoding="utf-8"))
    mine = set(plan([i.nodeid for i in items], lanes, times)[lane - 1])
    config.hook.pytest_deselected(items=[i for i in items if i.nodeid not in mine])
    items[:] = [i for i in items if i.nodeid in mine]


def _healthy(base: str, server: subprocess.Popen) -> bool:
    """Waits for the server: a minute, as a shared runner can be slow to start it."""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and server.poll() is None:
        try:
            with urllib.request.urlopen(base + "/api/health", timeout=2) as r:  # noqa: S310
                if r.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(0.25)
    return False


def ended(proc: subprocess.Popen, deadline: float) -> int | None:
    """The process's exit code; None when it still ran at the deadline, and it is stopped then."""
    try:
        return proc.wait(max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        stop(proc)
        return None


def stop(proc: subprocess.Popen | None) -> None:
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()


def _annotate(title: str, text: str) -> None:
    """A GitHub error annotation (the run's page shows it)."""
    print(f"::error title={title}::" + text.replace("%", "%25").replace("\r", "").replace("\n", "%0A"))


def out_of_time(log: str) -> list[str]:
    """The failed tests of a lane's log when a wait ran out in every one of them and they are few;
    [] when any found something wrong, or one broke in its set-up."""
    failed = re.findall(r"^(FAILED|ERROR) (tests/\S+)(?: - (.*))?$", log, flags=re.M)
    waits = [t for kind, t, why in failed if kind == "FAILED" and re.match(r"(\w+\.)*TimeoutError\b", why)]
    return waits if len(waits) == len(failed) <= ALONE_MOST else []


def _tail(path: Path, pattern: str, n: int) -> str:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []
    return "\n".join([ln for ln in lines if re.search(pattern, ln)][-n:])


class Lane:
    def __init__(self, number: int, of: int, port: int, work: Path):
        self.name, self.dir = f"{number}/{of}", work / f"lane-{number}"
        pool = self.dir / "pool"
        pool.mkdir(parents=True)
        self.base = f"http://127.0.0.1:{port}"
        self.env = {
            **os.environ,
            "PORT": str(port),
            "DATA_DIR": str(self.dir / "data"),
            "POOL_PATH": str(pool),
            "BROWSE_ROOTS": str(pool),
            "KIBOTO_E2E_MEDIA_DIR": str(pool),
            "KIBOTO_E2E_BASE": self.base,
            "KIBOTO_E2E_REQUIRED": "1",  # a skip counts as a failure
            "KIBOTO_E2E_LANE": self.name,
        }
        self.server_log, self.log = self.dir / "server.log", self.dir / "tests.log"
        self.server = self._start([sys.executable, "-m", "backend.main"], self.server_log)
        self.tests: subprocess.Popen | None = None

    def _start(self, cmd: list[str], log: Path) -> subprocess.Popen:
        with open(log, "wb") as f:
            return subprocess.Popen(cmd, cwd=ROOT, env=self.env, stdout=f, stderr=subprocess.STDOUT)  # noqa: S603

    def run_tests(self) -> None:
        files = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").glob("test_e2e_*.py"))
        cmd = [sys.executable, "-m", "pytest", "-p", "scripts.e2e_lanes", *files, "-v", "-rfE", "--durations=0"]
        self.tests = self._start([*cmd, "--durations-min=0", "-p", "no:cacheprovider"], self.log)

    def alone(self) -> bool:
        """The tests that only ran out of time once more, with nothing beside them; True when they pass."""
        tests = out_of_time(self.log.read_text(encoding="utf-8", errors="replace"))
        if not tests or self.server.poll() is not None:
            return False
        self.env.pop("KIBOTO_E2E_LANE")  # these tests, not the lane's
        self.log = self.dir / "alone.log"
        cmd = [sys.executable, "-m", "pytest", *tests, "-v", "-rfE", "-p", "no:cacheprovider"]
        self.tests = self._start(cmd, self.log)
        passed = ended(self.tests, time.monotonic() + ALONE_MIN * 60) == 0
        print(f"::group::Lane {self.name}, by themselves ({'passed' if passed else 'failed'})", flush=True)
        print(self.log.read_text(encoding="utf-8", errors="replace"))
        print("::endgroup::", flush=True)
        if passed:
            names = " ".join(tests)
            print(f"::warning title=Slow browser test::ran out of time beside the other lane, passed alone: {names}")
        return passed

    def problem(self, what: str) -> None:
        said = _tail(self.log, r"^(FAILED|ERROR|E  )|Error|assert", 25)
        warned = _tail(self.server_log, r"WARNING|ERROR|CRITICAL|Traceback|Error", 25)
        last = _tail(self.server_log, "", 15)
        _annotate(
            f"E2E lane {self.name}", f"{what}\n{said}\n--- server warnings ---\n{warned}\n--- server log ---\n{last}"
        )

    def stop(self) -> None:
        stop(self.tests)
        stop(self.server)


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("part", type=parse_part, help="which part of how many, e.g. 3/6")
    ap.add_argument("--lanes", type=int, default=2, help="test servers side by side (default 2)")
    args = ap.parse_args()
    (part, parts), total = args.part, args.part[1] * args.lanes
    work = Path(tempfile.mkdtemp(prefix="kb-e2e-", dir=os.environ.get("RUNNER_TEMP")))
    lanes = [Lane(n, total, FIRST_PORT + i, work) for i, n in enumerate(lanes_of(part, parts, args.lanes))]
    failed = False
    bad: list[tuple[Lane, int | None]] = []
    try:
        for lane in lanes:
            if not _healthy(lane.base, lane.server):
                lane.problem("The test server did not become healthy")
                return 1
        for lane in lanes:
            lane.run_tests()
        deadline = time.monotonic() + TESTS_MIN * 60
        for lane in lanes:
            rc = ended(lane.tests, deadline) if lane.tests else 1
            how = "passed" if rc == 0 else "did not end" if rc is None else f"failed, exit {rc}"
            print(f"::group::Lane {lane.name} ({how})", flush=True)
            print(lane.log.read_text(encoding="utf-8", errors="replace"))
            print("::endgroup::", flush=True)
            if rc != 0:
                bad.append((lane, rc))
        for lane, rc in bad:  # both lanes have ended: the runner is quiet
            if rc != 1 or not lane.alone():
                failed = True
                lane.problem(
                    f"Browser tests did not end in {TESTS_MIN} minutes" if rc is None else "Browser tests failed"
                )
    finally:
        for lane in lanes:
            lane.stop()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
