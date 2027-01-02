"""Performance budgets measured on real hardware (PERF-10), for the self-hosted runner.

Reads the host's /proc (mounted read-only at HOST_PROC, default /host/proc) and soaks for
--seconds (default 300) while nobody uses the app. Everything in the backend's container counts
(its cgroup: helper processes, the healthcheck, tools it starts), sampled every --interval:

  idle-cpu        container CPU, % of one core, short tools included <= 1.0
  wakeups         container voluntary context switches per minute    <= 1500
  spawns          processes the backend started per minute           <= 10
  backend-memory  backend resident memory, MB                      <= 300
  ai-memory       chat-model server memory, MB                     <= 1024 (after 15 idle minutes)

CPU counts the measured processes and the children they have reaped (cutime and cstime), so a
smartctl that ran for 50 ms between two samples is in it. Spawns are read from the backend's own
counter (kiboto_process_spawns_total in /api/metrics, NPERF-1) when HW_METRICS_URL and
HW_METRICS_TOKEN (a token with system:view) are set; otherwise processes are listed every
--interval (0.25 s), which misses the shortest ones, and the results say so ("spawns_counted").
"wakeups" are voluntary context switches (timers, but also I/O and locks), not timer wakeups
alone, so they stay a warning.

With --pid and --scope tree it measures one process and its children instead (the PR-time idle
minute in CI, where the job's cgroup holds the runner too). Connections from the machine itself
don't count as someone using the app: loopback (the healthcheck, a local probe) and the machine's
own addresses, which is where a program on the machine comes from through Docker's port proxy or
a bridge (read from the host's network namespace, pid 1). A client from another machine that
Docker's proxy relays is counted where it arrived, on the published port (HW_PUBLISHED_PORT,
default the app's port) in the host's namespace.

ai-memory counts the model servers the app uses (HW_AI_SERVERS, the host names the app reaches
them by: a server process counts when one of its own addresses is what such a name resolves to),
not other programs' model servers on the same machine. When no name resolves, every chat-model
server on the machine counts and the results say so ("ai_scope": "machine").

The public log says only PASS or FAIL per budget (the repository's Actions logs are public and
must not carry numbers from a private server). The numbers go to --results/<date>.json on the
machine itself. Budgets can be tuned with HW_BUDGET_<NAME> (e.g. HW_BUDGET_IDLE_CPU=1.5).
Failed budgets are reported as warnings; with --strict the exit code is 1 (a hard gate).
"""

import argparse
import ipaddress
import json
import os
import re
import socket
import sys
import time

HOST_PROC = os.environ.get("HOST_PROC", "/host/proc")
BUDGETS = {
    "idle-cpu": float(os.environ.get("HW_BUDGET_IDLE_CPU", "1.0")),
    "wakeups": float(os.environ.get("HW_BUDGET_WAKEUPS", "1500")),
    "spawns": float(os.environ.get("HW_BUDGET_SPAWNS", "10")),
    # 200 was a warning that seldom held; as a hard gate it needs headroom for busy days
    "backend-memory": float(os.environ.get("HW_BUDGET_BACKEND_MEMORY", "300")),
    "ai-memory": float(os.environ.get("HW_BUDGET_AI_MEMORY", "1024")),
}
CHAT_SERVERS = ("ovms", "ollama", "llama-server", "vllm")
APP_PORT = int(os.environ.get("HW_APP_PORT", "8082"))
PUBLISHED_PORT = int(os.environ.get("HW_PUBLISHED_PORT", str(APP_PORT)))
AI_SERVERS = tuple(
    n.strip() for n in os.environ.get("HW_AI_SERVERS", "kiboto-ovms,kiboto-ollama").split(",") if n.strip()
)
IDLE_BUDGETS = ("idle-cpu", "wakeups", "spawns")  # only meaningful with nobody using the app
BACKEND_BUDGETS = ("idle-cpu", "wakeups", "spawns", "backend-memory")  # meaningless if the backend restarted


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def pids(proc=HOST_PROC):
    try:
        return [name for name in os.listdir(proc) if name.isdigit()]
    except OSError:
        return []


def processes(proc=HOST_PROC):
    """[(pid, cmdline)] of every process the host shows."""
    out = []
    for name in pids(proc):
        cmd = _read(os.path.join(proc, name, "cmdline")).replace("\0", " ").strip()
        if cmd:
            out.append((name, cmd))
    return out


def backend_pid(procs, proc=HOST_PROC):
    """The backend: of the processes running backend.main, the largest (helpers match too)."""
    found = [pid for pid, cmd in procs if "backend.main" in cmd and "fan_watchdog" not in cmd]
    return max(found, key=lambda pid: rss_mb(pid, proc), default=None)


def _stat(pid, proc=HOST_PROC):
    """The fields of /proc/<pid>/stat after the command name ([] when it's gone)."""
    stat = _read(os.path.join(proc, pid, "stat"))
    return stat[stat.rfind(")") + 2 :].split() if stat else []


def cpu_ticks(pid, proc=HOST_PROC, *, missing=0):
    """utime + stime, and cutime + cstime: the CPU of the children it has reaped (short tools)."""
    fields = _stat(pid, proc)
    if len(fields) <= 12:
        return missing
    own = int(fields[11]) + int(fields[12])
    return own + (int(fields[13]) + int(fields[14]) if len(fields) > 14 else 0)


def counted_spawns(url=None, token=None, fetch=None):
    """The backend's own count of the processes it started (all callers), or None when it
    can't be asked (no URL or token, or no answer)."""
    url = url or os.environ.get("HW_METRICS_URL", "")
    token = token or os.environ.get("HW_METRICS_TOKEN", "")
    if not url or not token:
        return None
    try:
        if fetch is None:
            import urllib.request

            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 (the operator's own URL)
                text = r.read().decode("utf-8", "replace")
        else:
            text = fetch(url, token)
    except (OSError, ValueError):
        return None
    values = {}
    for line in text.splitlines():
        if line.startswith("kiboto_process_spawns_total"):
            match = re.fullmatch(r'kiboto_process_spawns_total\{caller="([^"]+)"\}\s+([0-9]{1,20})(?:\.0+)?', line)
            if not match or match[1] in values:
                return None
            values[match[1]] = int(match[2])
    return values or None


def _spawn_delta(before, after):
    """A growing series can hide another caller disappearing or resetting."""
    if not isinstance(before, dict) or not isinstance(after, dict) or not before:
        return None
    if any(after.get(caller, -1) < count for caller, count in before.items()):
        return None
    return sum(after.values()) - sum(before.values())


def started(pid, proc=HOST_PROC):
    """When the process started (clock ticks since boot): a pid with another start is another process."""
    fields = _stat(pid, proc)
    return fields[19] if len(fields) > 19 else ""


def parent(pid, proc=HOST_PROC):
    fields = _stat(pid, proc)
    return fields[1] if len(fields) > 1 else ""


def cgroup(pid, proc=HOST_PROC):
    return _read(os.path.join(proc, pid, "cgroup")).strip()


def context_switches(pid, proc=HOST_PROC, kinds=("voluntary_ctxt_switches", "nonvoluntary_ctxt_switches")):
    total = 0
    task_dir = os.path.join(proc, pid, "task")
    try:
        tids = os.listdir(task_dir)
    except OSError:
        return 0
    for tid in tids:
        for line in _read(os.path.join(task_dir, tid, "status")).splitlines():
            if line.startswith(kinds):
                total += int(line.split()[1])
    return total


def wakeups(pid, proc=HOST_PROC):
    """Voluntary switches: a thread went to sleep and something woke it (a timer, I/O, a lock)."""
    return context_switches(pid, proc, ("voluntary_ctxt_switches",))


def rss_mb(pid, proc=HOST_PROC):
    for line in _read(os.path.join(proc, pid, "status")).splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    return 0.0


def _address(hexaddr):
    """An address as /proc/net/tcp writes it (32-bit words in host order); an IPv4 address
    mapped into IPv6 comes back as IPv4. None when it can't be read."""
    try:
        raw = bytes.fromhex(hexaddr)
        if len(raw) == 4:
            return ipaddress.IPv4Address(raw[::-1])
        if len(raw) == 16:
            ip = ipaddress.IPv6Address(b"".join(raw[i : i + 4][::-1] for i in range(0, 16, 4)))
            return ip.ipv4_mapped or ip
    except ValueError:
        pass
    return None


def own_addresses(pid, proc=HOST_PROC):
    """The addresses of a process's network namespace (its interfaces), from fib_trie and
    if_inet6. For pid 1 of the host's /proc: the machine's own addresses."""
    out = set()
    net = os.path.join(proc, str(pid), "net")
    addr = None
    for line in _read(os.path.join(net, "fib_trie")).splitlines():
        text = line.strip()
        if text.startswith(("|--", "+--")):
            addr = text[3:].split()[0] if text.startswith("|--") else None
        elif addr and text.endswith("host LOCAL"):
            try:
                out.add(ipaddress.ip_address(addr))
            except ValueError:
                pass
    for line in _read(os.path.join(net, "if_inet6")).splitlines():
        parts = line.split()
        try:
            out.add(ipaddress.IPv6Address(int(parts[0], 16)))
        except (IndexError, ValueError):
            continue
    return out


def resolved(names, resolve=None):
    """The addresses these host names resolve to (names that don't resolve are left out)."""
    resolve = resolve or (lambda name: {info[4][0] for info in socket.getaddrinfo(name, None)})
    out = set()
    for name in names:
        try:
            out |= {ipaddress.ip_address(a.split("%", 1)[0]) for a in resolve(name)}
        except (OSError, ValueError):
            continue
    return out


def chat_server_mb(procs, proc=HOST_PROC, servers=None):
    """Memory of the chat-model servers: those at `servers` (addresses) when given, else all."""
    total = 0.0
    for pid, cmd in procs:
        exe = cmd.split()[0].rsplit("/", 1)[-1]
        if any(name in exe for name in CHAT_SERVERS):
            if servers is not None and not servers & own_addresses(pid, proc):
                continue  # another program's model server on the same machine
            total += rss_mb(pid, proc)
    return round(total, 1)


_TCP_HEADER = "sl local_address rem_address st tx_queue rx_queue tr tm->when retrnsmt uid timeout inode"


def _endpoint(text, width):
    address, _, port = text.partition(":")
    if len(address) != width or not re.fullmatch("[a-fA-F0-9]{4}", port):
        raise ValueError("invalid TCP endpoint")
    ip = _address(address)
    if ip is None:
        raise ValueError("invalid TCP address")
    return ip, int(port, 16)


def _established(net, port):
    """Validate every row, even listeners and unrelated ports, before trusting a zero count."""
    for name, width in (("tcp", 8), ("tcp6", 32)):
        lines = _read(os.path.join(net, name)).splitlines()
        if not lines or " ".join(lines[0].replace("remote_address", "rem_address").split()) != _TCP_HEADER:
            raise ValueError("unreadable TCP table")
        for line in lines[1:]:
            parts = line.split()
            # Kernel rows combine the two queue fields and the two timer fields.
            if (
                len(parts) < 10
                or not re.fullmatch(r"[0-9]+:", parts[0])
                or not re.fullmatch(r"0[1-9A-Da-d]", parts[3])
                or not re.fullmatch(r"[a-fA-F0-9]{8}:[a-fA-F0-9]{8}", parts[4])
                or not re.fullmatch(r"[a-fA-F0-9]{2}:[a-fA-F0-9]{8}", parts[5])
                or not re.fullmatch(r"[a-fA-F0-9]{8}", parts[6])
                or not all(n.isdecimal() for n in parts[7:10])
            ):
                raise ValueError("invalid TCP row")
            _, local_port = _endpoint(parts[1], width)
            remote, _ = _endpoint(parts[2], width)
            if parts[3] == "01" and local_port == port:
                yield remote, parts[9]


def viewers(pid, proc=HOST_PROC, port=APP_PORT, published=PUBLISHED_PORT):
    """Unknown if either namespace or either address family could not be inspected."""
    try:
        return _viewer_count(pid, proc, port, published)
    except ValueError:
        return None


def _viewer_count(pid, proc, port, published):
    """Open connections to the app's web port from another machine. Seen from the app's own
    network namespace, a connection from loopback or from one of the machine's own addresses
    (Docker's port proxy, a bridge gateway: a program on the machine itself, like a probe or a
    front-panel display) is not someone using the app; a client from another machine that the
    proxy relays is counted where it arrived, in the host's namespace."""
    own = own_addresses(1, proc)
    sockets = set()  # inodes: the app may share the host's namespace, so the same socket shows twice
    n = 0
    for net, listen in ((os.path.join(proc, str(pid), "net"), port), (os.path.join(proc, "1", "net"), published)):
        for remote, inode in _established(net, listen):
            if remote.is_loopback or remote in own or (inode is not None and inode in sockets):
                continue
            if inode is not None:
                sockets.add(inode)
            n += 1
        if str(pid) == "1":
            break
    return n


class Members:
    """The processes being measured: the backend's cgroup (scope "cgroup"), or the backend and
    everything it started (scope "tree"). Each is keyed by (pid, start time)."""

    def __init__(self, root, scope, proc=HOST_PROC):
        self.proc = proc
        self.scope = scope
        self.root = root
        self.cgroup = cgroup(root, proc)
        if scope == "cgroup" and not self.cgroup:
            self.scope = "self"  # no cgroup to go by: the backend alone
        self.known = {}  # pid -> (start, member?)
        self.tree = {root}

    def current(self):
        out = []
        listed = pids(self.proc)
        if self.scope == "tree":  # parents before children
            listed.sort(key=lambda p: int(started(p, self.proc) or 0))
        for pid in listed:
            start = started(pid, self.proc)
            if not start:
                continue
            seen = self.known.get(pid)
            if seen is None or seen[0] != start:
                if self.scope == "cgroup":
                    member = cgroup(pid, self.proc) == self.cgroup
                elif self.scope == "tree":
                    member = pid == self.root or parent(pid, self.proc) in self.tree
                else:
                    member = pid == self.root
                seen = (start, member)
                self.known[pid] = seen
            if seen[1]:
                self.tree.add(pid)
                out.append((pid, start))
        return out


def measure(
    seconds,
    proc=HOST_PROC,
    sleep=time.sleep,
    clock=time.time,
    pid=None,
    scope="cgroup",
    interval=0.25,
    spawn_count=None,
    ai_servers=None,
):
    procs = processes(proc)
    servers = resolved(AI_SERVERS if ai_servers is None else ai_servers) or None
    pid = pid or backend_pid(procs, proc)
    if not pid:
        raise SystemExit("the Kiboto backend is not running on this machine")
    hz = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
    members = Members(pid, scope, proc)
    root_start = started(pid, proc)
    observed = root_start.isdigit()
    first = {}  # (pid, start) -> (ticks, wakeups) at its first sample; zero for one born mid-soak
    last = {}
    born = set()
    seen = viewers(pid, proc)
    spawn_count = spawn_count or counted_spawns
    spawned_before = spawn_count()
    t0 = clock()
    end = t0 + seconds
    sample = 0
    while True:
        current = members.current()
        if (pid, root_start) not in current:
            observed = False
        for key in current:
            if key[0] == pid:
                # A vanished counter is not an idle process. The main thread must
                # still have its own status even when worker threads exit.
                main_status = _read(os.path.join(proc, pid, "task", pid, "status"))
                ticks_now = cpu_ticks(pid, proc, missing=None)
                if ticks_now is None or not any(
                    s.startswith("voluntary_ctxt_switches:") for s in main_status.splitlines()
                ):
                    observed = False
                    continue
                now = (ticks_now, wakeups(pid, proc))
            else:
                now = (cpu_ticks(key[0], proc), wakeups(key[0], proc))
            if key not in first:
                first[key] = now if sample == 0 else (0, 0)
                if sample:
                    born.add(key)
            last[key] = now
        sample += 1
        if seen is not None:
            current_viewers = viewers(pid, proc)
            seen = None if current_viewers is None else max(seen, current_viewers)
        left = end - clock()
        if left <= 0:
            break
        sleep(min(interval, left))
    elapsed = max(1e-6, clock() - t0)
    ticks = sum(max(0, last[k][0] - first[k][0]) for k in last)
    woke = sum(max(0, last[k][1] - first[k][1]) for k in last)
    # a deploy or a crash during the soak: the backend measured at the end isn't the one at the start
    restarted = started(pid, proc) != root_start
    spawned_after = spawn_count() if spawned_before is not None else None
    delta = _spawn_delta(spawned_before, spawned_after)
    spawned = delta if delta is not None else len(born)
    return {
        "duration_seconds": elapsed,
        "restarted": restarted,
        "viewers": seen,
        "viewers_observed": seen is not None,
        "processes": len(last),
        "backend_sampled": observed and sample >= 2 and not restarted,
        "idle-cpu": round(100 * ticks / hz / elapsed, 2),
        "wakeups": round(woke / elapsed * 60),
        "spawns": round(spawned / elapsed * 60, 1),
        "spawns_counted": delta is not None,
        "backend-memory": round(rss_mb(pid, proc), 1),
        "ai-memory": chat_server_mb(processes(proc), proc, servers),
        "ai_scope": "machine" if servers is None else "named",
    }


def skip_reason(values, name, budgets=BUDGETS):
    """Why a budget can't be judged this time, or None."""
    if values.get("restarted") and name in BACKEND_BUDGETS:
        return "the backend restarted during the soak"
    if name in BACKEND_BUDGETS and (values.get("backend_sampled") is False or values.get("processes") == 0):
        return "the backend process counters were unavailable"
    if name == "backend-memory" and not values.get(name):
        return "the backend memory counter was unavailable"
    if name in IDLE_BUDGETS:
        if values.get("viewers"):
            return "someone was using the app"
        if values.get("viewers_observed") is not True or type(values.get("viewers")) is not int:
            return "connection counters were unavailable"
    # Polling undercounts short-lived processes. It can prove an overrun, never a pass.
    if name == "spawns" and values.get("spawns_counted") is not True and values.get(name, 0) <= budgets[name]:
        return "the backend spawn counter was unavailable"
    return None


def verdicts(values, budgets=BUDGETS):
    """True/False per budget; None (skipped) when it can't be judged (skip_reason)."""
    return {
        name: (None if skip_reason(values, name, budgets) else values[name] <= limit)
        for name, limit in budgets.items()
        if name in values
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seconds", type=float, default=300)
    ap.add_argument("--warmup", type=float, default=0, help="wait this long before measuring")
    ap.add_argument("--interval", type=float, default=0.25, help="seconds between samples")
    ap.add_argument("--pid", help="measure this process instead of finding the backend")
    ap.add_argument("--scope", choices=("cgroup", "tree"), default="cgroup")
    ap.add_argument("--only", help="comma-separated budgets to judge (default: all)")
    ap.add_argument("--results", default=os.environ.get("HW_RESULTS_DIR", "/results"))
    ap.add_argument(
        "--strict",
        nargs="?",
        const="all",
        help="exit 1 when a budget fails (a hard gate); optionally only for these comma-separated ones",
    )
    ap.add_argument("--show", action="store_true", help="print the numbers too (never on the private server)")
    ap.add_argument("--require-sample", action="store_true", help="a skipped strict budget is not a measurement")
    args = ap.parse_args(argv)
    budgets = BUDGETS
    if args.only:
        budgets = {n: BUDGETS[n] for n in _names(ap, args.only)}
    strict = set(budgets) if args.strict == "all" else set(_names(ap, args.strict or ""))
    if args.warmup > 0:
        time.sleep(args.warmup)
    values = measure(args.seconds, pid=args.pid, scope=args.scope, interval=args.interval)
    ok = verdicts(values, budgets)
    for name in budgets:
        if ok.get(name) is None:
            print(f"SKIP {name} ({skip_reason(values, name, budgets)})")
            continue
        print(
            f"{'PASS' if ok.get(name) else 'FAIL'} {name}"
            + (f" ({values[name]} / {budgets[name]})" if args.show else "")
        )
        if not ok.get(name):
            print(f"::warning title=Hardware budget::{name} is over its budget")
    try:
        os.makedirs(args.results, exist_ok=True)
        path = os.path.join(args.results, time.strftime("%Y-%m-%d-%H%M") + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"values": values, "budgets": budgets, "pass": ok}, f, indent=1)
    except OSError as e:
        print(f"results not saved: {e.strerror}")
        if args.require_sample:
            return 2
    if args.require_sample and any(ok.get(name) is None for name in strict):
        print("::error title=Hardware budget::Missing required sample. Retry when the server is idle.")
        return 2
    return 1 if any(ok.get(name) is False for name in strict) else 0


def _names(ap, text):
    wanted = [n.strip() for n in text.split(",") if n.strip()]
    unknown = [n for n in wanted if n not in BUDGETS]
    if unknown:
        ap.error(f"unknown budget: {', '.join(unknown)}")
    return wanted


if __name__ == "__main__":
    sys.exit(main())
