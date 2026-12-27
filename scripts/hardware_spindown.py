"""Does Kiboto keep spinning disks awake? A read-only measurement for the self-hosted runner (PERF-2).

Nothing here talks to a drive: no hdparm, no smartctl, no reads of the disks themselves. It
samples what the kernel already counts, every --interval seconds for --minutes:

- /proc/diskstats: sectors read and written per disk; a disk with no I/O is idle.
- /sys/block/<disk>/queue/rotational: which disks spin (SSDs and NVMe are left out).
- io.stat of the backend's cgroup (its whole container): bytes Kiboto read from and wrote to
  storage. The host's cgroup folder is mounted read-only at HW_HOST_CGROUP (default /host/cgroup,
  then /sys/fs/cgroup). /proc/<backend pid>/io is the fallback; the kernel lets only the
  process's own user (with at least its capabilities) read that, so an unprivileged runner can't.

A disk that has been idle for --sleep-after minutes would be asleep with a typical spin-down
timer. Its spin state can't be read without asking the drive, so "no I/O" stands in for it.
The budget, wakes: how often such a disk saw I/O in an interval in which the backend did
storage I/O too (the backend may have woken it). 0 passes. Other programs' I/O is not counted.

The public log says only PASS, FAIL or SKIP; the per-disk numbers go to --results/spindown/.
"""

import argparse
import json
import os
import sys
import time

HOST_PROC = os.environ.get("HOST_PROC", "/host/proc")
HOST_SYS = os.environ.get("HW_HOST_SYS", "/sys")
HOST_CGROUP = os.environ.get("HW_HOST_CGROUP", "")
CGROUP_ROOTS = (HOST_CGROUP,) if HOST_CGROUP else ("/host/cgroup", "/sys/fs/cgroup")


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def rotational_disks(sys_root=HOST_SYS):
    """Whole disks that spin (sda, sdb, ...), not partitions, SSDs, NVMe, loop or md devices."""
    out = []
    try:
        names = sorted(os.listdir(os.path.join(sys_root, "block")))
    except OSError:
        return out
    for name in names:
        if name.startswith(("loop", "ram", "zram", "md", "dm-", "nvme", "sr")):
            continue
        if _read(os.path.join(sys_root, "block", name, "queue", "rotational")).strip() == "1":
            out.append(name)
    return out


def disk_sectors(proc=HOST_PROC):
    """{disk: sectors read + written} from /proc/diskstats."""
    out = {}
    for line in _read(os.path.join(proc, "diskstats")).splitlines():
        parts = line.split()
        if len(parts) >= 10:
            out[parts[2]] = int(parts[5]) + int(parts[9])
    return out


def backend_pid(proc=HOST_PROC):
    try:
        names = os.listdir(proc)
    except OSError:
        return None
    found = []
    for name in names:
        if name.isdigit():
            cmd = _read(os.path.join(proc, name, "cmdline")).replace("\0", " ")
            if "backend.main" in cmd and "fan_watchdog" not in cmd:
                found.append(name)

    def rss_kb(pid):  # helpers run backend.main too: the backend is the largest
        for line in _read(os.path.join(proc, pid, "status")).splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
        return 0

    return max(found, key=rss_kb, default=None)


def backend_io(pid, proc=HOST_PROC):
    """Bytes the backend read from and wrote to storage (not the page cache), or None."""
    if not pid:
        return None
    vals = {}
    for line in _read(os.path.join(proc, pid, "io")).splitlines():
        key, _, val = line.partition(":")
        if key in ("read_bytes", "write_bytes"):
            vals[key] = int(val)
    return vals.get("read_bytes", 0) + vals.get("write_bytes", 0) if vals else None


def cgroup_dir(pid, proc=HOST_PROC, roots=CGROUP_ROOTS):
    """The backend's cgroup folder in a mounted copy of the host's cgroup tree, or None. Seen
    from a runner with its own cgroup namespace, /proc/<pid>/cgroup names it relative to the
    runner's own cgroup ("/../<container>"), so it is looked up by its last parts."""
    path = ""
    for line in _read(os.path.join(proc, str(pid), "cgroup")).splitlines():
        if line.startswith("0::"):
            path = line[3:].strip()
    if not path or path == "/":
        return None
    tail = [p for p in path.split("/") if p not in ("", "..")]
    if not tail:
        return None
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        if ".." not in path.split("/"):
            direct = os.path.join(root, *tail)
            if os.path.isfile(os.path.join(direct, "io.stat")):
                return direct
            continue
        found = []
        for here, dirs, _files in os.walk(root):
            depth = here[len(root) :].count(os.sep)
            if depth >= 6:
                dirs[:] = []
            parts = here[len(root) :].strip(os.sep).split(os.sep)
            if parts[-len(tail) :] == tail and os.path.isfile(os.path.join(here, "io.stat")):
                found.append(here)
        if len(found) == 1:
            return found[0]
    return None


def cgroup_io(folder):
    """Bytes read and written by every process in the cgroup (all devices), or None."""
    if not folder:
        return None
    text = _read(os.path.join(folder, "io.stat"))
    if not text and not os.path.isfile(os.path.join(folder, "io.stat")):
        return None
    total = 0
    for line in text.splitlines():
        for field in line.split()[1:]:
            key, _, val = field.partition("=")
            if key in ("rbytes", "wbytes") and val.isdigit():
                total += int(val)
    return total


def started(pid, proc=HOST_PROC):
    """When the process started (clock ticks since boot): a pid with another start is another process."""
    stat = _read(os.path.join(proc, str(pid), "stat"))
    fields = stat[stat.rfind(")") + 2 :].split() if stat else []
    return fields[19] if len(fields) > 19 else ""


def io_counter(pid, proc=HOST_PROC, roots=CGROUP_ROOTS):
    """(how Kiboto's storage I/O is read, a function giving it): the container's cgroup when the
    host's cgroup tree is mounted, else the backend's own counter (None when neither reads)."""
    folder = cgroup_dir(pid, proc, roots) if pid else None
    if folder and cgroup_io(folder) is not None:
        return "cgroup", lambda: cgroup_io(folder)
    if backend_io(pid, proc) is not None:
        return "process", lambda: backend_io(pid, proc)
    return None, lambda: None


def analyse(samples, disks, interval, sleep_after_s):
    """Per disk: longest idle stretch, intervals with I/O, and wakes after a long idle stretch that
    coincided with backend storage I/O. samples: [(t, {disk: sectors}, backend_bytes or None)]."""
    report = {}
    for d in disks:
        idle = 0.0
        longest = 0.0
        busy = 0
        wakes = 0
        for (t0, s0, b0), (t1, s1, b1) in zip(samples, samples[1:], strict=False):  # consecutive pairs
            dt = t1 - t0
            active = s1.get(d, 0) != s0.get(d, 0)
            if not active:
                idle += dt
                longest = max(longest, idle)
                continue
            busy += 1
            backend_busy = b0 is not None and b1 is not None and b1 != b0
            if idle >= sleep_after_s and backend_busy:
                wakes += 1
            idle = 0.0
        report[d] = {"longest_idle_min": round(longest / 60, 1), "busy_intervals": busy, "wakes": wakes}
    return report


def measure(minutes, interval, proc=HOST_PROC, sys_root=HOST_SYS, sleep=time.sleep, clock=time.monotonic, roots=None):
    disks = rotational_disks(sys_root)
    pid = backend_pid(proc)
    source, counter = io_counter(pid, proc, CGROUP_ROOTS if roots is None else roots)
    start = started(pid, proc) if pid else ""
    samples = []
    end = clock() + minutes * 60
    while True:
        samples.append((clock(), disk_sectors(proc), counter()))
        if clock() >= end:
            break
        sleep(interval)
    restarted = bool(pid) and started(pid, proc) != start
    return disks, pid, samples, {"source": source, "restarted": restarted}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--interval", type=float, default=30)
    ap.add_argument(
        "--sleep-after", type=float, default=10, help="minutes of no I/O after which a disk counts as asleep"
    )
    ap.add_argument("--results", default=os.environ.get("HW_RESULTS_DIR", "/results"))
    ap.add_argument("--require-sample", action="store_true", help="report missing measurements to the runner")
    args = ap.parse_args(argv)

    disks, pid, samples, how = measure(args.minutes, args.interval)
    if not disks:
        print("SKIP spindown (no spinning disks visible)")
        return 2 if args.require_sample else 0
    if not pid:
        print("SKIP spindown (the Kiboto backend is not running)")
        return 2 if args.require_sample else 0
    if how.get("restarted"):
        print("SKIP spindown (the backend restarted during the watch)")
        return 2 if args.require_sample else 0
    if not how.get("source"):
        print("SKIP spindown (Kiboto's I/O counters are unreadable: mount the host's cgroup folder)")
        return 2 if args.require_sample else 0
    if len(samples) < 2 or any(b is None or not all(d in sectors for d in disks) for _, sectors, b in samples):
        print("SKIP spindown (incomplete I/O counters)")
        return 2 if args.require_sample else 0
    report = analyse(samples, disks, args.interval, args.sleep_after * 60)
    wakes = sum(r["wakes"] for r in report.values())
    print(f"{'PASS' if wakes == 0 else 'FAIL'} spindown")
    if wakes:
        print(
            "::warning title=Spin-down::a spinning disk saw I/O after a long idle stretch while Kiboto did storage I/O"
        )
    try:
        out = os.path.join(args.results, "spindown")
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, time.strftime("%Y-%m-%d-%H%M") + ".json"), "w", encoding="utf-8") as f:
            json.dump(
                {
                    "minutes": args.minutes,
                    "interval_s": args.interval,
                    "sleep_after_min": args.sleep_after,
                    "kiboto_io": how.get("source"),
                    "disks": report,
                },
                f,
                indent=1,
            )
    except OSError as e:
        print(f"results not saved: {e.strerror}")
        if args.require_sample:
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
