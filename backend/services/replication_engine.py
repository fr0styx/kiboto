"""
Kiboto - Snapshot Replication Engine (REL-5)

Copies a ZFS dataset or a btrfs subvolume to another pool, here or on another machine over SSH,
as snapshots: the first run sends everything, later runs only what changed since the last
snapshot both sides have. It runs where Kiboto manages the pools (ZettOS, plain Linux) with the
tools in the image; TrueNAS and Unraid replicate their own pools.

Safe by design:
- the incremental base is the last snapshot this job sent, checked on both sides;
- a target that exists without that snapshot is never overwritten (no `zfs receive -F`), and a
  ZFS replica is received unmounted and read-only so it can't drift;
- both programs' error output is read while they run, so a chatty sender can't stall the pipe;
- old snapshots of the job are pruned on both sides, always keeping the newest (the next base).
"""

import collections
import contextlib
import errno
import os
import re
import shlex
import subprocess
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from backend import legacy_names
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services.replication_remotes import HOST_KEY_SAID
from backend.services.replication_remotes import HOST_NAME as _HOST
from backend.services.replication_remotes import USER_NAME as _USER

REPLICATION_JOBS_FILE = os.path.join(DATA_DIR, "replication_jobs.json")
REPLICATION_HISTORY_FILE = os.path.join(DATA_DIR, "replication_history.json")
INTERVALS = {"hourly": 3600, "daily": 86400, "weekly": 7 * 86400}
# keep the newest copy of each of the last N days, weeks and months that have one (ADR 0015)
CALENDAR = {"daily": "%Y-%m-%d", "weekly": "%G-%V", "monthly": "%Y-%m"}
OWNED = ("zettos", "generic_linux")  # where Kiboto manages the pools itself
_NAME = re.compile(r"^[A-Za-z0-9_\-./]{1,256}$")
_CHUNK = 1 << 20
# Kiboto OS: the host door signs in to the other machine with a key of its own for replication, never
# root's, and remembers that machine's host key the first time (known_hosts beside it)
KEY_DIR = "/etc/kiboto/replication"
KEY = KEY_DIR + "/id_ed25519"


# ssh could not tell the other machine is the one it was before (its host key changed, or this is the
# first copy where no key is accepted on first contact): said in words, with a key the page acts on
CHANGED_HOST = "host_key_changed"
TEST_SUFFIX = "-kbtest"  # a ZFS replica's copy opened for a test start: a clone beside it (ADR 0015)


class ReplicationError(RuntimeError):
    pass


@dataclass
class ReplicationJob:
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    source_pool: str = ""
    source_dataset: str = ""
    target_type: str = "local"  # "local", "remote_ssh", "remote_wireguard"
    target_host: str | None = None
    target_port: int = 22
    target_user: str = "root"
    target_pool: str = ""
    target_dataset: str = ""
    bandwidth_limit_kbps: int | None = None  # e.g. 10000 = 10 MB/s
    incremental: bool = True
    retention_count: int = 14  # snapshots of this job kept on each side
    schedule: str = "daily"  # "manual", "hourly", "daily", "weekly"
    hour: int = 1  # daily and weekly (Sundays) runs start at this hour
    created_at: float = field(default_factory=time.time)
    last_run: float | None = None
    last_status: str = "idle"  # "idle", "running", "success", "error"
    last_completed_status: str | None = None  # the last success or error, even during a retry
    last_error: str | None = None
    last_error_key: str | None = None  # host_key_changed: the page offers to forget the old key
    last_success: float | None = None
    last_snapshot: str | None = None  # the snapshot both sides have: the next incremental base
    bytes_transferred: int = 0
    copy_encryption: str | None = None  # "encrypted", "plain_of_encrypted" or "plain": the last copy (E2)


def availability(adapter: Any = None) -> tuple[bool, str]:
    """Whether this NAS can replicate its pools, and why not."""
    from backend.hardware.pal import base

    try:
        if adapter is None:
            from backend.hardware.pal_storage import get_storage_platform

            adapter = get_storage_platform()
        platform = str(adapter.get_platform_type().value)
    except Exception:
        platform = ""
    if platform == "truenas":
        return False, "TrueNAS replicates its own pools: use Data Protection > Replication Tasks there."
    if platform == "unraid":
        return False, "Unraid's pools are replicated with an off-site backup to another NAS."
    if platform not in OWNED:
        return False, "Replication runs only where Kiboto manages the pools."
    tools = base.storage_tools()
    if not (tools.get("zfs") or tools.get("btrfs")):
        return False, base.storage_tools_problem() or "This image has neither the ZFS nor the btrfs tools."
    return True, ""


def validate(job: dict[str, Any]) -> None:
    """Refuses names that could reach outside a pool or into a shell."""
    for key in ("source_pool", "source_dataset", "target_pool", "target_dataset"):
        val = str(job.get(key) or "")
        if val and (not _NAME.match(val) or ".." in val.split("/")):
            raise ValueError(f"{key} may only hold letters, digits and _ - . /")
        # a dataset (and a local pool) is named inside its pool: os.path.join would drop the pool
        # for an absolute one, and root would snapshot, receive into and prune any folder
        remote_target = key == "target_pool" and job.get("target_type", "local") != "local"
        if val.startswith("/") and not remote_target:
            raise ValueError(f"{key} is a name inside the pool, not a path")
    if not job.get("source_pool") or not job.get("target_pool"):
        raise ValueError("Pick a source pool and a target.")
    if job.get("target_type", "local") != "local":
        if not _HOST.match(str(job.get("target_host") or "")):
            raise ValueError("A remote target needs a host name or address.")
        if not _USER.match(str(job.get("target_user") or "")):
            raise ValueError("That user name can't be used.")
    if job.get("schedule", "daily") not in ("manual", *INTERVALS):
        raise ValueError("The schedule is manual, hourly, daily or weekly.")
    keep = job.get("keep")
    if keep is not None and not (
        isinstance(keep, dict)
        and set(keep) <= set(CALENDAR)
        and all(type(v) is int and 0 <= v <= 400 for v in keep.values())
        and any(keep.values())
    ):
        raise ValueError("keep holds daily, weekly and monthly counts")
    if job.get("step") not in (None, "snapshot", "send"):
        raise ValueError("A run's step is snapshot or send.")


_ALLOWED_CMDS = frozenset({"zfs", "zpool", "btrfs", "ssh", "ls", "mkdir", "mv", "test"})


# A copy brought back is received from a machine the job names, whose stream carries its own
# properties: it keeps where it is mounted from the pool (never a mount point the stream says, which
# could lay it over a system folder), it can't mount itself or share itself, and nothing in it runs
# as its owner, is a device or runs at all until a person decides otherwise.
SAFE_RECEIVE = (
    *("-x", "mountpoint", "-x", "canmount", "-x", "overlay", "-x", "sharenfs", "-x", "sharesmb"),
    *("-o", "setuid=off", "-o", "devices=off", "-o", "exec=off"),
)


def _inside_folder(path: str, top: str) -> bool:
    """`path` is `top` or a folder in it (by the words: neither need exist yet)."""
    if not (path.startswith("/") and top.startswith("/")) or top == "/":
        return False
    p, t = os.path.normpath(path), os.path.normpath(top)
    return p == t or p.startswith(t + "/")


def _run(cmd: list[str], timeout: int = 600, feed: str | None = None) -> str:
    if not cmd or cmd[0] not in _ALLOWED_CMDS:
        raise ReplicationError("Disallowed replication command.")
    try:
        res = subprocess.run(cmd, input=feed, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ReplicationError(f"{cmd[0]} took too long") from None
    except OSError as err:
        raise ReplicationError(f"{cmd[0]} could not run: {err}") from None
    if res.returncode != 0:
        lines = (res.stderr or res.stdout or f"exit {res.returncode}").strip().splitlines()
        raise ReplicationError(lines[-1][:300] if lines else f"exit {res.returncode}")
    return res.stdout


def run_tool(cmd: list[str], timeout: int = 600) -> str:
    """One of the storage tools this engine may run (zfs, btrfs, …), for the other root operations
    on copies and machines' datasets (vm_places); ReplicationError with its last words."""
    return _run(cmd, timeout)


def _ok(argv: list[str]) -> bool:
    try:
        _run(argv, timeout=60)
        return True
    except ReplicationError:
        return False


class _Side:
    """Where commands for the target run: here, or on the other machine over SSH."""

    def __init__(self, job: dict[str, Any], key: str = "", known_hosts: str = ""):
        self.remote = job.get("target_type", "local") != "local"
        own_key = ["-i", key, "-o", "IdentitiesOnly=yes"] if key else []
        if known_hosts:  # the root service's record of the machine (OS10-DOOR-5): its pinned key, and no other
            own_key += ["-o", f"UserKnownHostsFile={known_hosts}", "-o", "GlobalKnownHostsFile=/dev/null"]
            own_key += ["-o", "StrictHostKeyChecking=yes"]
        else:
            own_key += ["-o", f"UserKnownHostsFile={os.path.dirname(key)}/known_hosts"] if key else []
            own_key += ["-o", "StrictHostKeyChecking=accept-new"]  # a machine met for the first time is remembered
        self.ssh = [
            "ssh",
            *own_key,
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=15",
            "-p",
            str(int(job.get("target_port") or 22)),
            f"{job.get('target_user') or 'root'}@{job.get('target_host')}",
        ]

    def cmd(self, argv: list[str]) -> list[str]:
        return [*self.ssh, shlex.join(argv)] if self.remote else argv

    def run(self, argv: list[str], timeout: int = 600) -> str:
        return _run(self.cmd(argv), timeout)

    def ok(self, argv: list[str]) -> bool:
        try:
            self.run(argv, timeout=60)
            return True
        except ReplicationError:
            return False


def _drain(stream: Any, keep: collections.deque) -> None:
    for raw in iter(stream.readline, b""):
        keep.append(raw.decode("utf-8", errors="replace").rstrip())
    stream.close()


def _pipe(send: list[str], recv: list[str], limit_kbps: int | None = None) -> int:
    """send | recv, counting bytes and keeping to the bandwidth limit. Both error outputs are
    read as they come, so neither program blocks on a full pipe."""
    p1 = subprocess.Popen(send, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    p2 = subprocess.Popen(recv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    err1: collections.deque = collections.deque(maxlen=20)
    err2: collections.deque = collections.deque(maxlen=20)
    drains = [
        threading.Thread(target=_drain, args=(p1.stderr, err1), daemon=True),
        threading.Thread(target=_drain, args=(p2.stderr, err2), daemon=True),
    ]
    for d in drains:
        d.start()
    total, started, killed = 0, time.monotonic(), False
    rate = (limit_kbps or 0) * 1024
    out, into = p1.stdout, p2.stdin
    try:
        if out is None or into is None:
            raise OSError("no pipe")
        for chunk in iter(lambda: out.read(_CHUNK), b""):
            into.write(chunk)
            total += len(chunk)
            if rate:
                ahead = total / rate - (time.monotonic() - started)
                if ahead > 0:
                    time.sleep(ahead)
        into.close()
    except (BrokenPipeError, OSError):
        p1.kill()  # the receiver stopped: its error says why
        killed = True
    p2.wait()
    p1.wait()
    for d in drains:
        d.join(5)
    if p1.returncode != 0 and not killed:
        raise ReplicationError(f"send failed: {(err1[-1] if err1 else f'exit {p1.returncode}')[:300]}")
    if p2.returncode != 0:
        raise ReplicationError(f"receive failed: {(err2[-1] if err2 else f'exit {p2.returncode}')[:300]}")
    return total


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _tag(job: dict[str, Any]) -> str:
    return f"kiboto-repl-{str(job.get('id', ''))[:8]}-"


def _old_tag(job: dict[str, Any]) -> str:
    return f"{legacy_names.OLD_REPL_PREFIX}{str(job.get('id', ''))[:8]}-"


def _renamed(job: dict[str, Any], name: str) -> str:
    """A snapshot name of this job from before the rebrand, in Kiboto's name."""
    return _tag(job) + name[len(_old_tag(job)) :]


def _adopt_base(job: dict[str, Any]) -> None:
    base = str(job.get("last_snapshot") or "")
    if base.startswith(_old_tag(job)):
        job["last_snapshot"] = _renamed(job, base)


def _prune(names: list[str], keep: "int | dict[str, int]", newest: str) -> list[str]:
    """The job's snapshots to delete, oldest first: all but the newest `keep` (at least one), or
    with a calendar keep ({"daily": 7, "weekly": 4, "monthly": 3}) all but the newest of each of
    the last so many days, weeks and months; never `newest`, the snapshot just sent and the next
    run's base, nor the newest one from before a freeze of the ransomware guard (restore_pins; the
    names carry local time)."""
    from backend.services import restore_pins

    pinned = restore_pins.kept_before(names, lambda n: restore_pins.stamp_time(n, utc=False))
    if isinstance(keep, dict):
        kept = calendar_kept(names, keep)
        old = [n for n in sorted(names) if n not in kept]
    else:
        old = sorted(names)[: max(0, len(names) - max(1, keep))]
    return [n for n in old if n != newest and n not in pinned]


def calendar_kept(names: list[str], keep: dict[str, int]) -> set[str]:
    """Of the stamped names, the newest of each of the last keep["daily"] days that have one, of
    the last keep["weekly"] weeks and of the last keep["monthly"] months (one name may count for
    all three). A name without a stamp is kept: it is not known to be old."""
    from backend.services import restore_pins

    dated = sorted(((restore_pins.stamp_time(n, utc=False), n) for n in names), key=lambda x: x[1], reverse=True)
    kept = {n for t, n in dated if t is None}
    for period, fmt in CALENDAR.items():
        seen: set[str] = set()
        for t, n in dated:
            if t is None:
                continue
            key = time.strftime(fmt, time.localtime(t))
            if key not in seen and len(seen) < int(keep.get(period) or 0):
                seen.add(key)
                kept.add(n)
    return kept


class _Zfs:
    raw = False  # the last copy went raw: the replica keeps the source's encryption (E2)
    source_encrypted = False
    base: str | None = None  # the incremental base both sides have (check)
    exists = False  # the target is there already (check)

    def __init__(self, job: dict[str, Any], side: _Side):
        self.job, self.side = job, side
        self.src = "/".join(p for p in (job.get("source_pool"), job.get("source_dataset")) if p)
        self.tgt = "/".join(p for p in (job.get("target_pool"), job.get("target_dataset")) if p)

    def _snaps(self, dataset: str, remote: bool, tag: str = "", strict: bool = False) -> list[str]:
        """This job's snapshots of `dataset`; [] when it can't be listed, unless `strict` (then the
        ReplicationError, so nothing is decided on a list that was never read)."""
        argv = ["zfs", "list", "-H", "-t", "snapshot", "-o", "name", "-d", "1", "--", dataset]
        try:
            out = self.side.run(argv) if remote else _run(argv)
        except ReplicationError:
            if strict:
                raise
            return []
        tag = tag or _tag(self.job)
        return [n.split("@", 1)[1] for n in out.split() if "@" in n and n.split("@", 1)[1].startswith(tag)]

    def _encrypted(self, dataset: str, remote: bool) -> bool:
        argv = ["zfs", "get", "-H", "-o", "value", "encryption", "--", dataset]
        try:
            out = self.side.run(argv) if remote else _run(argv)
        except ReplicationError:
            return False
        return out.strip() not in ("", "off", "-")

    def adopt_old_names(self) -> int:
        """This job's snapshots named before the rebrand take Kiboto's name: the target's first, so
        a refusal there leaves both sides as they were. zfs rename keeps what an incremental send
        needs. Returns how many were renamed."""
        n = 0
        for remote, dataset in ((True, self.tgt), (False, self.src)):
            for name in self._snaps(dataset, remote, _old_tag(self.job)):
                argv = ["zfs", "rename", "--", f"{dataset}@{name}", f"{dataset}@{_renamed(self.job, name)}"]
                self.side.run(argv) if remote else _run(argv)
                n += 1
        _adopt_base(self.job)
        return n

    def replicate(self, snap: str) -> int:
        self.check()
        self.snapshot(snap)
        sent = self.send(snap)
        self.carry_box()
        return sent

    def carry_box(self) -> None:
        """An encrypted shared folder's key box (folder_zfs) goes to its replica too: a raw send
        carries no user properties, and without the box neither its password nor its recovery key
        would open the copy. Never stops a run that sent its data."""
        from backend.services import folder_zfs

        props = (folder_zfs.BOX_PROP, folder_zfs.ID_PROP)
        try:
            got = _run(["zfs", "get", "-H", "-o", "value", ",".join(props), "--", self.src]).splitlines()
            values = [v.strip() for v in got]
            if len(values) != 2 or "-" in values or "" in values:
                return  # not an encrypted shared folder
            self.side.run(["zfs", "set", *(f"{k}={v}" for k, v in zip(props, values, strict=True)), self.tgt])
        except ReplicationError as e:
            logger.warning("[Replication] the key box of %s did not reach its replica: %s", self.src, e)

    def check(self) -> None:
        """What refuses a copy, asked before the snapshot is made: a target that is not this job's
        replica, datasets inside the source. Notes whether the copy goes raw."""
        base = self.job.get("last_snapshot")
        exists = self.side.ok(["zfs", "list", "-H", "-o", "name", "--", self.tgt])
        here, there = set(self._snaps(self.src, False)), set(self._snaps(self.tgt, True))
        has_base = bool(base) and base in here and base in there
        if exists and not has_base:
            raise ReplicationError(
                f"{self.tgt} already exists without this job's last snapshot, so it is not overwritten: "
                "pick a new target dataset, or remove that one"
            )
        if has_base:  # the newest copy both sides have: one sent while its bookkeeping was lost counts
            base = max(here & there)
        listed = _run(["zfs", "list", "-H", "-r", "-d", "1", "-o", "name", "--", self.src]).splitlines()
        kids = [n for n in (line.strip() for line in listed) if n and n != self.src]  # names may hold spaces
        if kids:
            # each shared folder (and each private folder under homes) is a dataset of its own: a
            # copy of this one held empty folders where they were, and every run said it worked (B3-4)
            raise ReplicationError(
                f"{self.src} holds {len(kids)} dataset(s) of its own (shared or private folders), which a copy of it "
                "would leave out: replicate each of them instead"
            )
        # an encrypted pool is sent raw (zfs send -w): the replica stays encrypted, and bringing it
        # back needs the pool's key (E2). A replica that was made plain before keeps going plain:
        # a raw increment can't go onto it (a new target starts an encrypted one).
        self.source_encrypted = self._encrypted(self.src, False)
        self.raw = self.source_encrypted and (not has_base or self._encrypted(self.tgt, True))
        self.base, self.exists = (base if has_base else None), exists

    def snapshot(self, snap: str) -> None:
        _run(["zfs", "snapshot", "--", f"{self.src}@{snap}"])

    def send(self, snap: str) -> int:
        """Sends the snapshot `snap` (made by snapshot, after check), from the last base when both
        sides have it."""
        send = [
            "zfs",
            "send",
            *(["-w"] if self.raw else []),
            *(["-i", f"@{self.base}"] if self.base else []),
            "--",
            f"{self.src}@{snap}",
        ]
        recv = ["zfs", "receive", "-u", *([] if self.exists else ["-o", "readonly=on"]), "--", self.tgt]
        return _pipe(send, self.side.cmd(recv), self.job.get("bandwidth_limit_kbps"))

    def mine(self) -> list[str]:
        """This job's snapshots here."""
        return self._snaps(self.src, False)

    def unsent(self) -> list[str]:
        """This job's snapshots here that never reached the replica (a run whose send failed).
        ReplicationError when the replica's list can't be read: a copy may be there all the same.
        A replica not made yet, on a pool that answers, has none (check() ran first)."""
        try:
            there = set(self._snaps(self.tgt, True, strict=True))
        except ReplicationError:
            pool = str(self.job.get("target_pool") or "")
            if self.exists or not pool or not self.side.ok(["zfs", "list", "-H", "-o", "name", "--", pool]):
                raise
            there = set()
        return [n for n in self.mine() if n not in there]

    def drop(self, snap: str) -> None:
        _run(["zfs", "destroy", "--", f"{self.src}@{snap}"])

    def copies(self) -> list[str]:
        """This job's copies on the replica, newest first. A replica that can't be read says why
        (a changed host key, say) rather than looking empty."""
        return sorted(self._snaps(self.tgt, True, strict=True), reverse=True)

    def bring_back(self, snap: str, name: str) -> str:
        """The replica's copy `snap`, received beside the source as a dataset of its own named
        `name`: never over the source or anything else (no receive -F). Returns its folder."""
        parent = self.src.rsplit("/", 1)[0] if "/" in self.src else self.src
        dest = f"{parent}/{name}"
        if _ok(["zfs", "list", "-H", "-o", "name", "--", dest]):
            raise ReplicationError(f"{dest} already exists, so it is not overwritten")
        raw = self._encrypted(self.tgt, True)  # an encrypted replica comes back raw, still encrypted
        send = self.side.cmd(["zfs", "send", *(["-w"] if raw else []), "--", f"{self.tgt}@{snap}"])
        _pipe(send, ["zfs", "receive", "-u", *SAFE_RECEIVE, "--", dest], self.job.get("bandwidth_limit_kbps"))
        mountpoint = _run(["zfs", "get", "-H", "-o", "value", "mountpoint", "--", dest]).strip()
        top = _run(["zfs", "get", "-H", "-o", "value", "mountpoint", "--", parent.split("/", 1)[0]]).strip()
        if not _inside_folder(mountpoint, top):
            _ok(["zfs", "destroy", "-r", "--", dest])
            raise ReplicationError("The copy would be opened outside its pool, so it was not kept")
        if raw:
            self._unlock(dest)
        _run(["zfs", "mount", "--", dest])
        return mountpoint

    def open_copy(self, snap: str) -> str:
        """A read-only clone of the replica's copy `snap` beside it (on this NAS), mounted; its
        folder. One made before and left behind is this job's only when it is a clone of its copy."""
        name = self.tgt + TEST_SUFFIX
        if _ok(["zfs", "list", "-H", "-o", "name", "--", name]):
            if not self._our_clone(name):
                raise ReplicationError(f"{name} already exists, so it is not used")
            _run(["zfs", "destroy", "--", name])
        _run(["zfs", "clone", "-o", "readonly=on", "--", f"{self.tgt}@{snap}", name])
        _ok(["zfs", "mount", "--", name])  # mounted by itself where the pool mounts its datasets
        mnt = _run(["zfs", "get", "-H", "-o", "value", "mountpoint", "--", name]).strip()
        if not (mnt.startswith("/") and os.path.ismount(mnt)):
            _run(["zfs", "destroy", "--", name])
            raise ReplicationError("The copy could not be opened (an encrypted copy needs its pool's key loaded)")
        return mnt

    def close_copy(self) -> bool:
        name = self.tgt + TEST_SUFFIX
        if _ok(["zfs", "list", "-H", "-o", "name", "--", name]) and self._our_clone(name):
            _run(["zfs", "destroy", "--", name])
            return True
        return False

    def _our_clone(self, name: str) -> bool:
        try:
            origin = _run(["zfs", "get", "-H", "-o", "value", "origin", "--", name]).strip()
        except ReplicationError:
            return False
        return origin.startswith(f"{self.tgt}@{_tag(self.job)}")

    def check_copy(self, snap: str) -> dict[str, Any]:
        """Whether the replica's copy is the snapshot sent from here (the same guid) and its pool
        is healthy. Reads no data: metadata on both sides."""
        here = _run(["zfs", "get", "-H", "-o", "value", "guid", "--", f"{self.src}@{snap}"]).strip()
        there = self.side.run(["zfs", "get", "-H", "-o", "value", "guid", "--", f"{self.tgt}@{snap}"]).strip()
        try:
            health = self.side.run(["zpool", "list", "-H", "-o", "health", "--", self.tgt.split("/")[0]]).strip()
        except ReplicationError as e:
            health = str(e)
        same = bool(here) and here == there
        return {"ok": same and health == "ONLINE", "same": same, "health": health}

    def _unlock(self, dest: str) -> None:
        """A copy brought back raw keeps the key the pool had: opened with the pool's own key when
        it unlocks by itself here; otherwise it stays locked, and the pool's recovery key opens it."""
        from backend.hardware.pal import pool_encryption

        pool = str(self.job.get("source_pool") or "")
        if pool and pool_encryption.has_saved_key(pool):
            try:
                key = pool_encryption.unseal_key(pool)
                _run(["zfs", "load-key", "-L", "prompt", "--", dest], feed=key + "\n")
                return
            except (ReplicationError, RuntimeError, ValueError, OSError) as e:
                logger.warning("[Replication] the copy %s could not be opened with %s's key: %s", dest, pool, e)
        raise ReplicationError(
            f"The copy came back as {dest}, still encrypted: open it with {pool}'s recovery key "
            f"(zfs load-key {dest}, then zfs mount {dest})"
        )

    def prune(self, keep: "int | dict[str, int]", newest: str) -> int:
        n = 0
        for name in _prune(self._snaps(self.src, False), keep, newest):
            _run(["zfs", "destroy", "--", f"{self.src}@{name}"])
            n += 1
        for name in _prune(self._snaps(self.tgt, True), keep, newest):
            self.side.run(["zfs", "destroy", "--", f"{self.tgt}@{name}"])
            n += 1
        return n


def _field(text: str, key: str) -> str:
    """A "Key: value" line's value from btrfs's output ("" when it has none)."""
    for line in text.splitlines():
        name, _, value = line.strip().partition(":")
        if name.strip() == key:
            return value.strip()
    return ""


def _within(path: str, root: str) -> None:
    """`path` stays inside `root` once links are followed (the door runs this as root)."""
    real, top = os.path.realpath(path), os.path.realpath(root)
    if not top or top == "/" or (real != top and not real.startswith(top.rstrip("/") + "/")):
        raise ValueError(f"{path} is outside its pool")


_DIR_NOFOLLOW = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)


def _private_dir(parent_fd: int, name: str, create: bool) -> int | None:
    """A folder of root's own (0700) in the folder held by `parent_fd`, held open: made when `create`,
    taken over when someone else made it; None when it is not there. A link in its place is refused."""
    if create:
        with contextlib.suppress(FileExistsError):
            os.mkdir(name, 0o700, dir_fd=parent_fd)
    try:
        fd = os.open(name, _DIR_NOFOLLOW, dir_fd=parent_fd)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ReplicationError(f"{name} is not a folder, so nothing is done in it") from e
    if os.geteuid() == 0:
        st = os.fstat(fd)
        if st.st_uid != 0 or st.st_mode & 0o077:
            os.fchown(fd, 0, 0)
            os.fchmod(fd, 0o700)
    return fd


class _Btrfs:
    raw = False  # btrfs sends are never raw: a copy of a pool on LUKS lands unencrypted unless its target is
    has_base = False  # both sides have the last copy's snapshot (check)

    def __init__(self, job: dict[str, Any], side: _Side, adapter: Any):
        self.job, self.side = job, side
        pool = adapter.get_pool_path(job["source_pool"])
        self.src = os.path.join(pool, job.get("source_dataset") or "")
        self.snapdir = os.path.join(pool, ".kiboto-repl", str(job.get("id", ""))[:8])
        self.old_snapdir = os.path.join(pool, legacy_names.OLD_REPL_DIR, str(job.get("id", ""))[:8])
        target = job.get("target_pool") or ""
        if not side.remote:
            target = adapter.get_pool_path(target)
        self.tgt = os.path.join(target, job.get("target_dataset") or "")
        _within(self.src, pool)
        if not side.remote:
            _within(self.tgt, target)

    # This job's snapshots here live in <pool>/.kiboto-repl/<id8>. The pool's top folder is one the
    # web process may write in, so a link put in place of either folder, or of a snapshot in it, would
    # have had root snapshot into, send or delete whatever it pointed at (another pool's share, a
    # share's read-only snapshot, Docker's subvolumes). Both folders are root's own (0700) and are
    # held open without following a link; snapshots are made into, sent and deleted (by their id)
    # from the folder held, never by a path looked up again.
    def _held(self, create: bool = False) -> int | None:
        """This job's folder of snapshots held open (made when `create`); None when it is not there."""
        top = os.path.dirname(self.snapdir)
        try:
            pfd = os.open(os.path.dirname(top), _DIR_NOFOLLOW)
        except FileNotFoundError:
            return None
        try:
            rfd = _private_dir(pfd, os.path.basename(top), create)
        finally:
            os.close(pfd)
        if rfd is None:
            return None
        try:
            return _private_dir(rfd, os.path.basename(self.snapdir), create)
        finally:
            os.close(rfd)

    def _snapshot_name(self, name: str) -> bool:
        """Only this job's stamped names, including older stamps without seconds."""
        tag = _tag(self.job)
        return name.startswith(tag) and re.fullmatch(r"[0-9]{8}-[0-9]{4}(?:[0-9]{2})?", name[len(tag) :]) is not None

    def _local(self, strict: bool = False) -> list[str]:
        try:
            fd = self._held()
            if fd is None:
                return []
            try:
                return [n for n in os.listdir(fd) if self._snapshot_name(n)]
            finally:
                os.close(fd)
        except (OSError, ReplicationError) as e:
            if strict:
                raise ReplicationError("Could not inspect local snapshots") from e
            return []

    def _delete_local(self, name: str) -> None:
        """This job's snapshot `name` here deleted by its id; ReplicationError when it is not one."""
        from backend import held_subvolume

        fd = self._held()
        if fd is None:
            return
        try:
            if not held_subvolume.delete_at(fd, name, self.snapdir):
                raise ReplicationError(f"{os.path.join(self.snapdir, name)} could not be deleted")
            if self._pending_uuid(fd, name):
                os.removexattr(fd, "user.kiboto.pending." + name)
        except OSError as e:  # a link or no folder in its place
            raise ReplicationError(f"{os.path.join(self.snapdir, name)} is not a snapshot of this job") from e
        finally:
            os.close(fd)

    @contextlib.contextmanager
    def _snap_paths(self, *names: str):
        """Paths to this job's snapshots here that no rename moves (each held open; links refused)."""
        with self._held_snaps(*names) as (_, _, paths):
            yield paths

    @contextlib.contextmanager
    def _held_snaps(self, *names: str):
        from backend.services import dir_fds

        fd = self._held()
        if fd is None:
            raise ReplicationError(f"{self.snapdir} is not there")
        held: list[int] = []
        try:
            for name in names:
                try:
                    held.append(os.open(name, _DIR_NOFOLLOW, dir_fd=fd))
                except OSError as e:
                    raise ReplicationError(f"{os.path.join(self.snapdir, name)} is not a snapshot of this job") from e
            paths = [dir_fds.child_path(h, os.path.join(self.snapdir, n)) for h, n in zip(held, names, strict=True)]
            yield fd, held, paths
        finally:
            for h in held:
                os.close(h)
            os.close(fd)

    def _remote(self, tag: str = "", strict: bool = False) -> list[str]:
        try:
            out = self.side.run(["ls", "-1", "--", self.tgt])
        except ReplicationError:
            if strict:  # nothing is decided on a list that was never read
                raise
            return []
        if tag:  # migration lists the old prefix before renaming
            return [n for n in out.splitlines() if n.startswith(tag) and "/" not in n]
        return [n for n in out.splitlines() if self._snapshot_name(n)]

    def _receive_info(self, name: str, directory: str | None = None) -> tuple[str, bool]:
        """A receive is a copy only after btrfs sets its received UUID and makes it read-only.
        Missing metadata is not evidence that a snapshot is safe to remove."""
        path = os.path.join(directory or self.tgt, name)
        info = self.side.run(["btrfs", "subvolume", "show", "--", path])
        received, flags = _field(info, "Received UUID"), _field(info, "Flags")
        if not received or not flags:
            raise ReplicationError(f"Could not inspect the received copy {path}")
        readonly = "readonly" in flags.replace(",", " ").split()
        return (received if received != "-" else ""), readonly

    def _received_uuid(self, name: str) -> str:
        received, readonly = self._receive_info(name)
        return received if readonly else ""

    @staticmethod
    def _source_uuid(held: str) -> str:
        source = _field(_run(["btrfs", "subvolume", "show", "--", held]), "UUID")
        if not source or source == "-":
            raise ReplicationError("Could not inspect the snapshot to send")
        return source

    def _matches(self, name: str, received: str) -> bool:
        with self._snap_paths(name) as held:
            return self._source_uuid(held[0]) == received

    @staticmethod
    def _pending_uuid(fd: int, name: str) -> str:
        try:
            return os.getxattr(fd, "user.kiboto.pending." + name).decode("ascii", "replace")
        except OSError as e:
            if e.errno in (errno.ENODATA, errno.ENOTSUP):
                return ""
            raise ReplicationError("Could not inspect pending snapshots") from e

    def _begin_send(self, fd: int, name: str, source: str) -> bool:
        """Consume proof of a never-started send before the receiver could get any bytes.
        A lost acknowledgement, or a retry of an older snapshot, must not recreate it."""
        try:
            pending = self._pending_uuid(fd, name)
            if pending:
                os.removexattr(fd, "user.kiboto.pending." + name)
                os.fsync(fd)
            return pending == source
        except OSError as e:
            raise ReplicationError("Could not clear the pending snapshot") from e

    def _inventory(self, local: set[str], remote: list[str]) -> tuple[list[str], set[str], set[str]]:
        """Return usable copies, interrupted receives and ambiguous names to leave alone."""
        copies, partial, uncertain = [], set(), set()
        for name in remote:
            received, readonly = self._receive_info(name)
            if received and readonly and (name not in local or self._matches(name, received)):
                copies.append(name)
            elif name in local:
                if not received and not readonly:
                    partial.add(name)
                else:
                    uncertain.add(name)
        return copies, partial, uncertain

    def _pending(self, candidates: set[str]) -> set[str]:
        """A replaced target can be empty even after many successful copies. Only a
        pending marker for this exact source UUID proves that a send never started."""
        fd = self._held()
        if fd is None:
            return set()
        try:
            return {n for n in candidates if (uid := self._pending_uuid(fd, n)) and self._matches(n, uid)}
        finally:
            os.close(fd)

    def adopt_old_names(self) -> int:
        """This job's snapshots named before the rebrand take Kiboto's name: the received ones on
        the target first, then the local folder and the snapshots in it. btrfs finds an incremental
        send's parent by its id, not its name. Returns how many were renamed."""
        n = 0
        for name in self._remote(_old_tag(self.job)):
            self.side.run(
                ["mv", "-T", "--", os.path.join(self.tgt, name), os.path.join(self.tgt, _renamed(self.job, name))]
            )
            n += 1
        if os.path.isdir(self.old_snapdir) and not os.path.exists(self.snapdir):
            os.makedirs(os.path.dirname(self.snapdir), exist_ok=True)
            os.rename(self.old_snapdir, self.snapdir)
        for name in self._local_tagged(_old_tag(self.job)):
            os.rename(os.path.join(self.snapdir, name), os.path.join(self.snapdir, _renamed(self.job, name)))
            n += 1
        _adopt_base(self.job)
        return n

    def _local_tagged(self, tag: str) -> list[str]:
        try:
            return [n for n in os.listdir(self.snapdir) if n.startswith(tag)]
        except OSError:
            return []

    def replicate(self, snap: str) -> int:
        self.check(snap)
        self.snapshot(snap)
        return self.send(snap)

    def check(self, snap: str = "") -> None:
        """What refuses a copy, asked before the snapshot is made: a copy of that name on the
        target already, subvolumes inside the source. Makes the target's folder."""
        base = str(self.job.get("last_snapshot") or "")
        self.has_base = (
            bool(base)
            and base in self._local()
            and base in self._remote()
            and self._matches(base, self._received_uuid(base))
        )
        if snap and self.side.ok(["test", "-e", os.path.join(self.tgt, snap)]):
            raise ReplicationError(f"{os.path.join(self.tgt, snap)} already exists, so it is not overwritten")
        self._check_coverage(self.src)
        self.side.run(["mkdir", "-p", "--", self.tgt])

    def _check_coverage(self, root: str) -> None:
        nested = self._nested(root)
        if nested:
            # a snapshot leaves out the subvolumes inside it (each shared folder on Kiboto OS): the
            # replica held empty folders where they were (B3-4)
            raise ReplicationError(
                f"{self.src} holds {len(nested)} subvolume(s) of its own (shared folders), which a copy of it "
                "would leave out: replicate each of them instead"
            )

    def snapshot(self, snap: str) -> None:
        from backend.services import dir_fds

        fd = self._held(create=True)
        if fd is None:
            raise ReplicationError(f"{self.snapdir} could not be made")
        try:
            _run(
                [
                    "btrfs",
                    "subvolume",
                    "snapshot",
                    "-r",
                    "--",
                    self.src,
                    f"{dir_fds.child_path(fd, self.snapdir)}/{snap}",
                ]
            )
            # The snapshot itself is read-only. Keep its identity on the private job
            # directory, so a later worker can clean up even after a failed listing.
            try:
                with self._snap_paths(snap) as held:
                    source = self._source_uuid(held[0])
                os.setxattr(fd, "user.kiboto.pending." + snap, source.encode())
            except (OSError, ReplicationError) as e:
                logger.warning("[Replication] Could not mark %s pending: %s", snap, e)
        finally:
            os.close(fd)
        if self.job.get("step") == "snapshot":
            with self._snap_paths(snap) as held:
                self._check_coverage(os.path.join(held[0], "."))

    def mine(self) -> list[str]:
        """This job's snapshots here."""
        return self._local()

    def unsent(self) -> list[str]:
        """This job's snapshots here that never reached the replica (a run whose send failed).
        ReplicationError when the replica's folder can't be listed (check() made it)."""
        local = set(self._local(strict=True))
        received, _, uncertain = self._inventory(local, self._remote(strict=True))
        return sorted(self._pending(local.difference(received, uncertain)))

    def drop(self, snap: str) -> None:
        self._delete_local(snap)

    def send(self, snap: str) -> int:
        """Both one-step runs and a retried send must leave an existing copy alone."""
        if snap in self._remote(strict=True):
            raise ReplicationError(f"{os.path.join(self.tgt, snap)} already exists, so it is not overwritten")
        base = self.job.get("last_snapshot")
        with self._held_snaps(snap, *([str(base)] if self.has_base else [])) as (job_fd, fds, held):
            # The source could change between the live scan and snapshot creation. Inspect
            # the immutable tree actually sent, including when sending a previously made snapshot.
            self._check_coverage(os.path.join(held[0], "."))
            source = self._source_uuid(held[0])
            fresh = self._begin_send(job_fd, snap, source)
            send = ["btrfs", "send", *(["-p", held[1]] if self.has_base else []), "--", held[0]]
            # Incrementals need the parent in the receive directory. Only a fresh
            # local full send can safely clean up in its own private staging folder.
            if fresh and not self.has_base and not self.side.remote:
                try:
                    return self._full_local(send, snap, source, job_fd, fds[0])
                except OSError as e:
                    raise ReplicationError(f"Could not receive the new copy: {e}") from e
            # After the transfer starts, even a failed pipe may have delivered a
            # complete copy. A same-name writable entry on a replacement target
            # is not proof of ownership. Leave both sides intact on uncertainty.
            sent = _pipe(
                send, self.side.cmd(["btrfs", "receive", "--", self.tgt]), self.job.get("bandwidth_limit_kbps")
            )
            if self._received_uuid(snap) != source:
                raise ReplicationError("The received copy could not be confirmed as the snapshot sent")
            return sent

    def _full_local(self, send: list[str], snap: str, source: str, job_fd: int, source_fd: int) -> int:
        """Keep a new receive private until confirmed, even if the target is replaced."""
        from backend import held_subvolume
        from backend.services import dir_fds

        stage = ".receive-" + uuid.uuid4().hex
        with contextlib.ExitStack() as stack:
            target = dir_fds.open_dir_nofollow("/", self.tgt)
            stack.callback(os.close, target)
            os.mkdir(stage, 0o700, dir_fd=target)
            fd = os.open(stage, _DIR_NOFOLLOW, dir_fd=target)
            stack.callback(os.close, fd)
            st = os.fstat(fd)
            if st.st_uid != os.geteuid() or st.st_mode & 0o077 or os.listdir(fd):
                raise ReplicationError("Could not secure the receive folder")
            published = False
            try:
                path = dir_fds.child_path(fd, "")
                if not path or not dir_fds.child_path(source_fd, ""):
                    raise ReplicationError("Could not hold the receive and source folders")
                try:
                    sent = _pipe(send, ["btrfs", "receive", "--", path], self.job.get("bandwidth_limit_kbps"))
                finally:
                    # Even a failed pipe can leave a completed receive. Only delete
                    # a proven partial inside the empty folder we held throughout.
                    if dir_fds.lstat_at(fd, snap) is not None:
                        received, readonly = self._receive_info(snap, path)
                        if received == source and readonly:
                            dir_fds._rename_noreplace(snap, fd, target)
                            published = True
                        elif not received and not readonly and dir_fds.child_path(fd, ""):
                            # Never fall back to a mutable path if procfs becomes unavailable.
                            # Either folder may have moved while the pipe was running.
                            source_path = dir_fds.child_path(source_fd, "")
                            if source_path and held_subvolume.delete_at(fd, snap, path):
                                sid = held_subvolume.subvolume_id(source_fd, source_path)
                                if sid and not held_subvolume.delete_by_id(job_fd, sid, self.snapdir):
                                    logger.warning("[Replication] Partial source %s was left in place", snap)
                if not os.path.samestat(os.fstat(target), os.stat(self.tgt, follow_symlinks=False)):
                    raise ReplicationError("The replica folder changed during the copy")
                if not published or self._received_uuid(snap) != source:
                    raise ReplicationError("The received copy could not be confirmed as the snapshot sent")
                return sent
            finally:
                with contextlib.suppress(OSError):
                    if os.path.samestat(st, os.lstat(stage, dir_fd=target)):
                        os.rmdir(stage, dir_fd=target)

    def _nested(self, root: str) -> list[str]:
        """Scan the live source or a held snapshot, skipping the pool's own replication directory."""
        pool = os.path.dirname(os.path.dirname(self.snapdir))
        whole_pool = os.path.normpath(self.src) == os.path.normpath(pool)
        pending = [root]
        found: list[str] = []
        while pending:
            folder = pending.pop()
            try:
                fd = os.open(folder, _DIR_NOFOLLOW)
                try:
                    # Check the opened directory too: a directory entry can report the id of
                    # the subvolume instead of the inode at its root.
                    if folder != root and os.fstat(fd).st_ino in (2, 256):
                        found.append(folder)
                        continue
                    for entry in os.scandir(fd):
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        path = os.path.join(folder, entry.name)
                        if whole_pool and folder == root and entry.name == ".kiboto-repl":
                            continue
                        if entry.inode() in (2, 256):  # omitted snapshot placeholder or subvolume root
                            found.append(path)
                        else:
                            pending.append(path)
                finally:
                    os.close(fd)
            except OSError as e:
                raise ReplicationError(f"Could not inspect {folder} for nested subvolumes: {e}") from e
        return found

    def copies(self) -> list[str]:
        """This job's copies on the replica, newest first. A replica that can't be read says why
        (a changed host key, say) rather than looking empty."""
        copies, _, _ = self._inventory(set(self._local(strict=True)), self._remote(strict=True))
        return sorted(copies, reverse=True)

    def bring_back(self, snap: str, name: str) -> str:
        """The replica's copy `snap`, received into a folder of the pool's own, then made a
        writable subvolume beside the source (inside the pool) named `name`. Returns its folder."""
        pool = os.path.dirname(os.path.dirname(self.snapdir))  # <pool>/.kiboto-repl/<id>
        parent = os.path.dirname(self.src.rstrip("/")) if self.job.get("source_dataset") else pool
        dest = os.path.join(parent, name)
        _within(dest, pool)
        if os.path.lexists(dest):
            raise ReplicationError(f"{dest} already exists, so it is not overwritten")
        from backend import held_subvolume
        from backend.services import dir_fds

        top = os.path.dirname(self.snapdir)
        pfd = os.open(pool, _DIR_NOFOLLOW)
        try:
            rfd = _private_dir(pfd, os.path.basename(top), True)
        finally:
            os.close(pfd)
        if rfd is None:
            raise ReplicationError(f"{top} could not be made")
        name_ = "restore-" + _stamp()
        stage = os.path.join(top, name_)
        try:
            os.mkdir(name_, 0o700, dir_fd=rfd)
            sfd = os.open(name_, _DIR_NOFOLLOW, dir_fd=rfd)
        except OSError:
            os.close(rfd)
            raise
        try:
            send = self.side.cmd(["btrfs", "send", "--", os.path.join(self.tgt, snap)])
            # -C: the receiving side is shut in the stage folder, whatever paths the stream names
            _pipe(
                send,
                ["btrfs", "receive", "-C", "--", dir_fds.child_path(sfd, stage)],
                self.job.get("bandwidth_limit_kbps"),
            )
            gfd = os.open(snap, _DIR_NOFOLLOW, dir_fd=sfd)  # what was received, never a link it left
            try:
                _run(["btrfs", "subvolume", "snapshot", "--", dir_fds.child_path(gfd, os.path.join(stage, snap)), dest])
            finally:
                os.close(gfd)
        finally:
            if dir_fds.lstat_at(sfd, snap) is not None:  # the received copy goes, made writable or not
                with contextlib.suppress(OSError):
                    held_subvolume.delete_at(sfd, snap, stage)
            os.close(sfd)
            with contextlib.suppress(OSError):
                os.rmdir(name_, dir_fd=rfd)  # only when empty
            os.close(rfd)
        return dest

    def open_copy(self, snap: str) -> str:
        """The replica's copy `snap` (on this NAS): a read-only subvolume, read where it is."""
        path = os.path.join(self.tgt, snap)
        _within(path, self.tgt)
        if not os.path.isdir(path):
            raise ReplicationError("That copy is not on the replica.")
        return path

    def close_copy(self) -> bool:
        return False  # nothing was made to open it

    def check_copy(self, snap: str) -> dict[str, Any]:
        """Whether the replica's copy was received from the snapshot here (its received UUID) and
        the other filesystem counts no device errors. Reads no data."""
        here = _field(_run(["btrfs", "subvolume", "show", "--", os.path.join(self.snapdir, snap)]), "UUID")
        there = _field(
            self.side.run(["btrfs", "subvolume", "show", "--", os.path.join(self.tgt, snap)]), "Received UUID"
        )
        try:
            self.side.run(["btrfs", "device", "stats", "-c", "--", self.tgt])
            health = "ONLINE"
        except ReplicationError as e:
            health = str(e) or "device errors"
        same = bool(here) and here not in ("-",) and here == there
        return {"ok": same and health == "ONLINE", "same": same, "health": health}

    def confirm(self, newest: str) -> list[str]:
        """Verify the new receipt before optional cleanup. Return the other names from the same listing."""
        try:
            remote = self._remote(strict=True)
            confirmed = newest in remote and self._matches(newest, self._received_uuid(newest))
        except ReplicationError as err:
            raise ReplicationError("The newest copy could not be confirmed on the replica") from err
        if not confirmed:
            raise ReplicationError("The newest copy is missing from the replica")
        return [name for name in remote if name != newest]

    def prune(self, keep: "int | dict[str, int]", newest: str, older: list[str]) -> int:
        n = 0
        local = set(self._local(strict=True))
        received, partial, uncertain = self._inventory(local, older)
        received.append(newest)
        # A writable entry with no received UUID could be unrelated. Its name alone
        # proves neither a failed send nor a usable copy for retention.
        unsent = self._pending(local.difference(received, uncertain))
        history = local - uncertain - partial - unsent
        unsent.discard(str(self.job.get("last_snapshot") or ""))
        for name in _prune([*unsent, newest], 1, newest):
            self._delete_local(name)
            n += 1
        for name in _prune(list(history), keep, newest):
            self._delete_local(name)
            n += 1
        for name in _prune(received, keep, newest):
            self.side.run(["btrfs", "subvolume", "delete", "--", os.path.join(self.tgt, name)])
            n += 1
        return n


def _fs_type(adapter: Any, pool_id: str) -> str:
    for p in adapter.list_pools():
        if p.id == pool_id or p.name == pool_id:
            if p.fs_type in ("zfs", "btrfs"):
                return str(p.fs_type)
            raise ReplicationError(f"{pool_id} is {p.fs_type}: only ZFS and btrfs pools can be replicated")
    raise ReplicationError(f"There is no pool {pool_id}")


def replicate(job: dict[str, Any], adapter: Any = None, key: str = "") -> dict[str, Any]:
    """One run of a job: snapshot, send what changed, prune. Returns the snapshot and bytes."""
    validate(job)
    if adapter is None:
        from backend.hardware.pal_storage import get_storage_platform

        adapter = get_storage_platform()
    side = _Side(job, key)
    kind = _fs_type(adapter, str(job["source_pool"]))
    engine = _Zfs(job, side) if kind == "zfs" else _Btrfs(job, side, adapter)
    step = job.get("step")
    if step == "snapshot":
        return _snapshot_step(job, engine, kind)
    if step == "send":
        snap = _made_snapshot(job, engine)
        engine.check()
        sent = engine.send(snap)
    else:
        snap = _tag(job) + _stamp()
        engine.adopt_old_names()
        sent = engine.replicate(snap)
    older = engine.confirm(snap) if isinstance(engine, _Btrfs) else []
    pruned = 0
    try:
        from backend.services.ransomware_guard import frozen_on_disk

        # during an attack the copies made before it are the good ones: none is pruned away (B3-3);
        # read from the guard's file each run, as this runs in the root service on Kiboto OS
        keep = job["keep"] if isinstance(job.get("keep"), dict) else int(job.get("retention_count") or 14)
        if not frozen_on_disk():
            pruned = engine.prune(keep, snap, older) if isinstance(engine, _Btrfs) else engine.prune(keep, snap)
    except ReplicationError as err:  # the copy is made; old snapshots go next time
        logger.warning(f"[Replication] Pruning {job.get('name')} failed: {err}")
    # whether the replica keeps the pool's encryption: raw ZFS sends do; btrfs (on LUKS or not) and a
    # replica made plain before do not, and the job says so (E2)
    from backend.hardware.pal import pool_registry

    encrypted_source = bool(getattr(engine, "source_encrypted", False)) or pool_registry.on_luks(
        str(job["source_pool"])
    )
    return {
        "snapshot": snap,
        "bytes": sent,
        "pruned": pruned,
        "fs": kind,
        "encrypted_copy": bool(engine.raw),
        "plain_copy_of_encrypted": encrypted_source and not engine.raw,
    }


def _snapshot_step(job: dict[str, Any], engine: Any, kind: str) -> dict[str, Any]:
    """A run in two steps (ADR 0015): the snapshot alone, so the caller can hold a machine's files
    still for that moment only, then the send (step "send"). Snapshots an earlier run made and never
    sent go first: they would count as copies here that the replica does not have. Only those newer
    than the last copy sent: a replica that can't be reached lists nothing, and the older ones are
    copies it holds. None goes when the replica's list could not be read: a send that arrived
    while its bookkeeping was lost is a copy there, and the next one builds on it."""
    engine.adopt_old_names()
    engine.check()
    base = str(job.get("last_snapshot") or "")
    try:
        unsent = engine.unsent()
    except ReplicationError as e:
        logger.warning(
            "[Replication] %s: the replica's copies could not be listed, none dropped: %s", job.get("name"), e
        )
        unsent = []
    for name in unsent:
        if name > base:
            engine.drop(name)
    snap = _tag(job) + _stamp()
    engine.snapshot(snap)
    return {"snapshot": snap, "bytes": 0, "pruned": 0, "fs": kind}


def _made_snapshot(job: dict[str, Any], engine: Any) -> str:
    """The snapshot a send step names: one plain name of this job's that is here."""
    snap = str(job.get("snapshot") or "")
    if not re.fullmatch(re.escape(_tag(job)) + r"\d{8}-\d{4,6}", snap) or snap not in engine.mine():
        raise ReplicationError("That snapshot is not one of this copy's here, so it is not sent.")
    return snap


def _engine(job: dict[str, Any], adapter: Any, key: str, known_hosts: str = "") -> Any:
    validate(job)
    side = _Side(job, key, known_hosts)
    kind = _fs_type(adapter, str(job["source_pool"]))
    return _Zfs(job, side) if kind == "zfs" else _Btrfs(job, side, adapter)


def restored_name(job: dict[str, Any], now: float | None = None) -> str:
    """The new folder a copy comes back as: beside the source, never over it."""
    base = os.path.basename(str(job.get("source_dataset") or job.get("source_pool") or "copy").rstrip("/")) or "copy"
    return f"{base}.restored-{time.strftime('%Y%m%d-%H%M%S', time.localtime(time.time() if now is None else now))}"


def copies(job: dict[str, Any], adapter: Any = None, key: str = "") -> list[str]:
    """This job's copies on the replica, newest first (B11)."""
    if adapter is None:
        from backend.hardware.pal_storage import get_storage_platform

        adapter = get_storage_platform()
    return _engine(job, adapter, key).copies()


def bring_back(
    job: dict[str, Any], snapshot: str, adapter: Any = None, key: str = "", known_hosts: str = ""
) -> dict[str, Any]:
    """One of the replica's copies, back on this machine as a new folder beside the source (B11):
    the source and the replica are left as they are. Returns where it is."""
    if adapter is None:
        from backend.hardware.pal_storage import get_storage_platform

        adapter = get_storage_platform()
    engine = _engine(job, adapter, key, known_hosts)
    if not isinstance(snapshot, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", snapshot) or ".." in snapshot:
        raise ValueError("That copy is not on the replica.")  # one plain name, never a path
    matched = next((c for c in engine.copies() if c == snapshot), None)
    if matched is None:
        raise ValueError("That copy is not on the replica.")
    path = engine.bring_back(matched, restored_name(job))
    return {"snapshot": matched, "path": path}


def _copy_named(engine: Any, snapshot: Any) -> str:
    if not isinstance(snapshot, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", snapshot) or ".." in snapshot:
        raise ValueError("That copy is not on the replica.")  # one plain name, never a path
    if snapshot not in engine.copies():
        raise ValueError("That copy is not on the replica.")
    return snapshot


def open_copy(job: dict[str, Any], snapshot: str, adapter: Any) -> str:
    """One of a local replica's copies, readable for a test start or a restore (ADR 0015): a
    read-only clone on ZFS (close_copy removes it), the received subvolume itself on btrfs."""
    if job.get("target_type", "local") != "local":
        raise ValueError("Only a copy on this NAS can be opened where it is.")
    engine = _engine(job, adapter, "")
    return engine.open_copy(_copy_named(engine, snapshot))


def close_copy(job: dict[str, Any], adapter: Any) -> bool:
    if job.get("target_type", "local") != "local":
        raise ValueError("Only a copy on this NAS is opened where it is.")
    return bool(_engine(job, adapter, "").close_copy())


def check_copy(job: dict[str, Any], snapshot: str, adapter: Any, key: str = "") -> dict[str, Any]:
    """The replica's copy checked without reading its data (ADR 0015, for another NAS): it is the
    snapshot sent from here, and the other pool is healthy."""
    engine = _engine(job, adapter, key)
    snap = _copy_named(engine, snapshot)
    if snap not in engine.mine():
        raise ValueError("That copy's snapshot is no longer here to compare with.")
    return engine.check_copy(snap)


def open_copy_here(job: dict[str, Any], snapshot: str) -> str:
    """The host door's operation: a local replica's copy opened (open_copy)."""
    adapter, _key = _door_checked(job)
    return open_copy(job, snapshot, adapter)


def close_copy_here(job: dict[str, Any]) -> bool:
    """The host door's operation: what open_copy made is removed."""
    adapter, _key = _door_checked(job)
    return close_copy(job, adapter)


def check_copy_here(job: dict[str, Any], snapshot: str) -> dict[str, Any]:
    """The host door's operation: a replica's copy checked (check_copy)."""
    adapter, key = _door_checked(job)
    return check_copy(job, snapshot, adapter, key)


def copy_encryption(res: dict[str, Any]) -> str:
    """What the job row says of a run's copy (E2); an older door's answer has neither key."""
    if res.get("encrypted_copy"):
        return "encrypted"
    return "plain_of_encrypted" if res.get("plain_copy_of_encrypted") else "plain"


def _door_checked(job: Any) -> tuple[Any, str]:
    """The checks of run_here, for the other operations on a job's replica: the adapter, and the
    door's own key for another machine ("" for this one)."""
    if not isinstance(job, dict):
        raise ValueError("That is not a replication job.")
    validate(job)
    from backend.hardware.pal_storage import get_storage_platform

    adapter = get_storage_platform()
    known = {p.id for p in adapter.list_pools()}
    remote = job.get("target_type", "local") != "local"
    if job["source_pool"] not in known or (not remote and job["target_pool"] not in known):
        raise ValueError("The source or the target is not one of this machine's pools.")
    if remote:
        key_here()
        return adapter, KEY
    return adapter, ""


def copies_here(job: dict[str, Any]) -> list[str]:
    """The host door's operation: the job's copies on its replica."""
    adapter, key = _door_checked(job)
    return copies(job, adapter, key)


def bring_back_here(job: dict[str, Any], snapshot: str, remote_id: str = "") -> dict[str, Any]:
    """The host door's operation: one copy back beside the source. From another machine only one the
    door holds a record of (OS10-DOOR-5), named by its id: host, user and port are the record's,
    never the job's, and its host key is the one pinned there."""
    adapter, key = _door_checked(job)
    if not key:
        return bring_back(job, snapshot, adapter, key)
    from backend.services import replication_remotes

    rec = replication_remotes.record_here(remote_id)
    job = {**job, "target_host": rec["host"], "target_user": rec["user"], "target_port": rec["port"]}
    return bring_back(job, snapshot, adapter, key, rec["known_hosts"])


def run_here(job: dict[str, Any]) -> dict[str, Any]:
    """The host door's operation (ADR 0006): one run of a job, as root, from a pool Kiboto knows;
    names are checked as everywhere (validate). To this machine only between its own pools; to
    another machine with the door's own replication key (key_here), never root's."""
    if not isinstance(job, dict):
        raise ValueError("Not copying: that is not a replication job.")
    validate(job)
    from backend.hardware.pal_storage import get_storage_platform

    adapter = get_storage_platform()
    known = {p.id for p in adapter.list_pools()}
    remote = job.get("target_type", "local") != "local"
    if job["source_pool"] not in known or (not remote and job["target_pool"] not in known):
        raise ValueError("Not copying: the source or the target is not one of this machine's pools.")
    if remote:
        key_here()
        return replicate(job, adapter, KEY)
    return replicate(job, adapter)


def key_here() -> str:
    """The host door's operation: the public half of its replication key, made the first time.
    The person adds it to the other machine (the user's authorized_keys there)."""
    import subprocess

    if not os.path.isfile(KEY):
        os.makedirs(KEY_DIR, mode=0o700, exist_ok=True)
        done = subprocess.run(  # noqa: S603
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "kiboto-replication", "-f", KEY],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if done.returncode != 0:
            raise RuntimeError("The replication key could not be made: " + (done.stderr or "").strip()[-200:])
    with open(KEY + ".pub", encoding="utf-8") as f:
        return f.read().strip()


def forget_host_here(host: Any, port: Any) -> bool:
    """The host door's operation: forgets the key it remembered for the other machine, so the next
    run takes the one that machine shows then (it was reinstalled). True when one was forgotten."""
    if not isinstance(host, str) or not _HOST.match(host) or host.startswith("-"):
        raise ValueError("Not forgetting: that is not the name of a machine.")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("Not forgetting: that is not a port.")
    from backend.services import replication_remotes

    dropped = replication_remotes.forget_here(host, port)  # its record goes too: a new one takes the password
    return _forget_in(host, port, os.path.join(KEY_DIR, "known_hosts")) or dropped > 0


def _forget_in(host: str, port: int, known: str) -> bool:
    from backend.services.host_basics import run

    if not os.path.isfile(known):
        return False
    code, said = run(["ssh-keygen", "-R", host if port == 22 else f"[{host}]:{port}", "-f", known], timeout=30)
    return code == 0 and "not found" not in said


def forget_host(host: str, port: int) -> bool:
    """Forgets the other machine's remembered key: the host door's file on Kiboto OS, elsewhere the
    known hosts of the user Kiboto runs as."""
    from backend import runtime

    if runtime.without_root():
        from backend import door

        return bool(door.via("replication.forget_host", forget_host_here, host=host, port=port))
    return _forget_in(host, port, os.path.join(os.path.expanduser("~"), ".ssh", "known_hosts"))


def public_key() -> str:
    """The key the other machine must accept: the host door's own on Kiboto OS, elsewhere the one
    of the user Kiboto runs as (empty when it has none yet)."""
    from backend import runtime

    if runtime.without_root():
        from backend import door

        return str(door.via("replication.key", key_here) or "")
    for name in ("id_ed25519.pub", "id_ecdsa.pub", "id_rsa.pub"):
        path = os.path.join(os.path.expanduser("~"), ".ssh", name)
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
    return ""


class ReplicationEngine:
    """Keeps the replication jobs, runs them in the background and on their schedule."""

    def __init__(self):
        self._lock = threading.RLock()
        self._running_jobs: dict[str, threading.Thread] = {}

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            data = read_json(REPLICATION_JOBS_FILE, [])
            if not isinstance(data, list):
                return []
            return data

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        return next((j for j in self.list_jobs() if j.get("id") == job_id), None)

    def create_job(self, job_data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            jobs = self.list_jobs()
            job = ReplicationJob(
                id=job_data.get("id") or str(uuid.uuid4()),
                name=job_data.get("name", "Replication Job"),
                source_pool=job_data.get("source_pool", ""),
                source_dataset=job_data.get("source_dataset", ""),
                target_type=job_data.get("target_type", "local"),
                target_host=job_data.get("target_host"),
                target_port=int(job_data.get("target_port", 22)),
                target_user=job_data.get("target_user", "root"),
                target_pool=job_data.get("target_pool", ""),
                target_dataset=job_data.get("target_dataset", ""),
                bandwidth_limit_kbps=int(job_data["bandwidth_limit_kbps"])
                if job_data.get("bandwidth_limit_kbps")
                else None,
                incremental=bool(job_data.get("incremental", True)),
                retention_count=int(job_data.get("retention_count", 14)),
                schedule=job_data.get("schedule", "daily"),
                hour=max(0, min(int(job_data.get("hour", 1)), 23)),
            )
            d = asdict(job)
            jobs.append(d)
            atomic_write_json(REPLICATION_JOBS_FILE, jobs)
            logger.info("[Replication] Created job %s ('%s')", job.id, job.name)
            return d

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            jobs = self.list_jobs()
            kept = [j for j in jobs if j.get("id") != job_id]
            if len(kept) == len(jobs):
                return False
            atomic_write_json(REPLICATION_JOBS_FILE, kept)
            logger.info("[Replication] Deleted job %s", job_id)
            return True

    def update_job_status(
        self,
        job_id: str,
        status: str,
        error: str | None = None,
        bytes_transferred: int = 0,
        **fields: Any,
    ) -> None:
        with self._lock:
            jobs = self.list_jobs()
            for j in jobs:
                if j.get("id") == job_id:
                    changed = bool(error) and "Host key verification failed" in str(error)
                    # Keep the outcome on the job. Other jobs can evict its run from history.
                    if status in ("success", "error"):
                        j["last_completed_status"] = status
                    elif status == "running" and j.get("last_status") in ("success", "error"):
                        j["last_completed_status"] = j["last_status"]  # also upgrades older jobs
                    j["last_status"] = status
                    j["last_run"] = time.time()
                    j["last_error"] = HOST_KEY_SAID if changed else error
                    j["last_error_key"] = CHANGED_HOST if changed else None
                    if bytes_transferred > 0:
                        j["bytes_transferred"] = bytes_transferred
                    j.update(fields)
                    break
            atomic_write_json(REPLICATION_JOBS_FILE, jobs)
        if status != "running":
            self._record_history(job_id, status, error, bytes_transferred)

    @json_locked(lambda *a, **k: REPLICATION_HISTORY_FILE)
    def _record_history(self, job_id: str, status: str, error: str | None, bytes_transferred: int) -> None:
        hist = read_json(REPLICATION_HISTORY_FILE, [])
        if not isinstance(hist, list):
            hist = []
        hist.append(
            {
                "job_id": job_id,
                "timestamp": time.time(),
                "status": status,
                "error": error,
                "bytes_transferred": bytes_transferred,
            }
        )
        try:
            atomic_write_json(REPLICATION_HISTORY_FILE, hist[-100:])
        except OSError as e:
            logger.warning(f"[Replication] Could not record the run: {e}")

    def get_history(self, limit: int = 50) -> list[dict[str, Any]]:
        hist = read_json(REPLICATION_HISTORY_FILE, [])
        if not isinstance(hist, list):
            return []
        return hist[-limit:]

    def is_running(self, job_id: str) -> bool:
        t = self._running_jobs.get(job_id)
        return bool(t and t.is_alive())

    def run_job_async(self, job_id: str) -> dict[str, Any]:
        """Starts one run in the background."""
        job = self.get_job(job_id)
        if not job:
            raise ValueError(f"Job {job_id} not found")
        with self._lock:
            if self.is_running(job_id):
                return {"status": "already_running", "job_id": job_id}
            t = threading.Thread(target=self._execute, args=(job,), daemon=True, name=f"Replication-{job_id[:8]}")
            self._running_jobs[job_id] = t
            t.start()
        return {"status": "started", "job_id": job_id}

    def _execute(self, job: dict[str, Any]) -> None:
        job_id = str(job.get("id", ""))
        name = job.get("name") or job_id
        from backend.services.jobs import job_manager

        run = job_manager.register(
            "replication", f"Replicating {name}", title_id="jobs.t.replication", title_params={"name": name}
        )  # NJOB-2
        self.update_job_status(job_id, "running")
        try:
            from backend import runtime

            if runtime.without_root():  # Kiboto OS: snapshots, send and receive are the host door's
                from backend import door

                res = door.via("replication.run", run_here, job=job)
            else:
                res = replicate(job)
        except Exception as e:
            err = str(e)[:300]
            logger.error("[Replication] %s failed: %s", name, err)
            self.update_job_status(job_id, "error", error=err)
            job_manager.finish(run.id, "error", err)
            _notify(f"Replication failed: {name}", err, "warning", job_id, name)
            return
        job_manager.finish(run.id)
        self.update_job_status(
            job_id,
            "success",
            bytes_transferred=res["bytes"],
            last_success=time.time(),
            last_snapshot=res["snapshot"],
            copy_encryption=copy_encryption(res),
        )
        logger.info("[Replication] %s: sent %s bytes as %s", name, res["bytes"], res["snapshot"])
        _finished("replication_ok", f"Replication finished: {name}", f"“{name}” was copied to the other server.", name)

    def list_copies(self, job_id: str) -> list[str]:
        """The job's copies on its replica, newest first (B11)."""
        job = self.get_job(job_id)
        if not job:
            raise KeyError(job_id)
        from backend import door, runtime

        if runtime.without_root():
            return list(door.via("replication.copies", copies_here, job=job) or [])
        return copies(job)

    def bring_back_async(self, job_id: str, snapshot: str) -> dict[str, Any]:
        """Brings one copy back beside the source in the background, followed in the Jobs centre."""
        job = self.get_job(job_id)
        if not job:
            raise KeyError(job_id)
        key = f"back-{job_id}"
        with self._lock:
            if self.is_running(job_id) or self.is_running(key):
                return {"status": "already_running", "job_id": job_id}
            t = threading.Thread(
                target=self._bring_back, args=(job, snapshot), daemon=True, name=f"Repl-back-{job_id[:8]}"
            )
            self._running_jobs[key] = t
            t.start()
        return {"status": "started", "job_id": job_id}

    def _bring_back(self, job: dict[str, Any], snapshot: str) -> None:
        name = job.get("name") or job.get("id")
        from backend.services.jobs import job_manager

        run = job_manager.register(
            "replication", f"Bringing back {name}", title_id="jobs.t.repl_back", title_params={"name": name}
        )
        try:
            from backend import door, runtime

            if runtime.without_root():  # from another machine: the root service's record of it (OS10-DOOR-5)
                from backend.services.replication_remotes import remote_id_for

                rid = remote_id_for(job)
                res = door.via("replication.bring_back", bring_back_here, job=job, snapshot=snapshot, remote_id=rid)
            else:
                res = bring_back(job, snapshot)
        except (ReplicationError, ValueError, RuntimeError, OSError) as e:
            err = str(e)[:300]
            logger.error("[Replication] Bringing back %s failed: %s", name, err)
            job_manager.finish(run.id, "error", err)
            _notify(f"Bringing back failed: {name}", err, "warning", str(job.get("id")), str(name))
            return
        job_manager.finish(run.id)
        logger.info("[Replication] %s: copy %s is back in %s", name, snapshot, res["path"])
        _finished(
            "replication_back",
            f"Copy brought back: {name}",
            f"The copy of “{name}” from the replica is in {res['path']}, beside the original.",
            str(name),
            path=res["path"],
        )

    def due(self, job: dict[str, Any], now: float) -> bool:
        """Whether a scheduled run starts now: at its time, or later when it waited for sleeping
        drives (sleep_wait: never woken for it, unless it has had no good run for too long)."""
        from backend.services import sleep_wait

        interval = INTERVALS.get(str(job.get("schedule") or ""))
        if not interval or self.is_running(str(job.get("id"))):
            return False
        key = f"replication:{job.get('id')}"
        if not (_on_time(job, interval, now) or sleep_wait.waiting(key)):
            return False
        last_success, since = job.get("last_success"), job.get("created_at")
        return not sleep_wait.hold(key, _drive_paths(job), last_success, since, interval, now)

    def run_due(self, now: float | None = None) -> list[str]:
        """Called every minute by the scheduler: starts the jobs whose time has come."""
        now = now or time.time()
        if not any(INTERVALS.get(str(j.get("schedule"))) for j in self.list_jobs()) or not availability()[0]:
            return []
        started = []
        for job in self.list_jobs():
            if self.due(job, now):
                self.run_job_async(str(job["id"]))
                started.append(str(job["id"]))
        return started


def _on_time(job: dict[str, Any], interval: int, now: float) -> bool:
    """A job's own time: hourly ones every hour, daily ones at their hour, weekly ones on Sundays."""
    if now - float(job.get("last_run") or 0) < interval * 0.9:
        return False
    if interval == 3600:
        return True
    t = time.localtime(now)
    weekly_ok = interval != INTERVALS["weekly"] or t.tm_wday == 6
    return t.tm_hour == int(job.get("hour", 1)) and weekly_ok


def _drive_paths(job: dict[str, Any]) -> list[str]:
    """The pools a run reads and writes on this machine: the source, and a local target."""
    from backend.services import sleep_wait

    pools = [str(job.get("source_pool") or "")]
    if job.get("target_type", "local") == "local":
        pools.append(str(job.get("target_pool") or ""))
    return [sleep_wait.pool_path(p) for p in pools if p]


def _finished(alert: str, title: str, message: str, name: str, **params: Any) -> None:
    """A finished run as an entry in the event log; nothing is sent (SET-13)."""
    try:
        from backend.services.notifications import alert_text, send_notification

        send_notification(
            title,
            message,
            level="info",
            event_type="backup",
            text=alert_text(alert, name=name, **params),
            deliver=False,
        )
    except (ImportError, OSError, ValueError, RuntimeError, TypeError):
        logger.debug("[Replication] The finished run was not logged", exc_info=True)


def _notify(title: str, message: str, level: str, job_id: str, name: str = "") -> None:
    try:
        from backend.services.notifications import alert_text, send_notification

        send_notification(
            title,
            message,
            level=level,
            event_type="backup",
            dedup_key=f"replication-{job_id}",
            text=alert_text("replication_failed", name=name or job_id, error=message),
        )
    except Exception as e:
        logger.debug(f"[Replication] Notification failed: {e}")


def overdue(now: float | None = None) -> list[dict[str, Any]]:
    """Scheduled jobs that failed or have no success within twice their interval (backup_watch)."""
    now = now or time.time()
    out = []
    engine = get_replication_engine()
    history = None
    for job in engine.list_jobs():
        interval = INTERVALS.get(str(job.get("schedule") or ""))
        if not interval:
            continue
        base = {"id": job.get("id"), "name": job.get("name"), "kind": "replication"}
        status = job.get("last_status")
        if status == "running":
            status = job.get("last_completed_status")
            if "last_completed_status" not in job:  # already running at upgrade
                if history is None:
                    history = {
                        run.get("job_id"): run
                        for run in engine.get_history(limit=100)
                        if run.get("status") in ("success", "error")
                    }
                previous = history.get(job.get("id"))
                if previous and float(previous.get("timestamp") or 0) >= float(job.get("last_success") or 0):
                    status = previous["status"]
        if status == "error":
            out.append({**base, "why": "its last run failed"})
        elif now - max(float(job.get("last_success") or 0), float(job.get("created_at") or now)) > 2 * interval:
            out.append({**base, "why": "it hasn't run lately"})
    return out


_REPLICATION_ENGINE: ReplicationEngine | None = None


def get_replication_engine() -> ReplicationEngine:
    global _REPLICATION_ENGINE
    if _REPLICATION_ENGINE is None:
        _REPLICATION_ENGINE = ReplicationEngine()
    return _REPLICATION_ENGINE
