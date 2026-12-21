"""Install on a PC over the network (ADR 0032), batch N1: Kiboto OS installs a PC on the home network.

Off by default, administrators only, Kiboto OS only (the Companion says "not available yet").
Nothing is installed, downloaded, started or opened until an administrator turns it on.

The safety core (no family PC is ever reinstalled by accident):

- PCs are named by an administrator: "Look for PCs" lists the network card addresses of PCs that
  asked to start from the network while the box answered none, or the address is typed.
- A job ("what this PC gets next") is readied for one PC with the administrator's password and a
  confirmation; a job that erases a disk also asks for the PC's name typed in (none in N1: Kiboto
  OS's own installer asks which disk at the PC and asks again before writing).
- The network starter (dnsmasq, proxy mode: it never hands out addresses) answers only readied PCs.
- One start: the job stops answering the moment the PC fetches its menu, whose first entry, "Start
  from this PC's own disk", starts by itself after 30 seconds. A job nobody started ends after 30
  minutes; the service itself ends after 2 hours whatever happens.

State is DATA_DIR/netboot.json; the root side is netboot_host (host door ops netboot.apply,
netboot.status, packages.netboot)."""

from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import os
import re
import secrets
import shutil
import threading
import time
import unicodedata
from typing import Any

from backend import door, runtime
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import netboot_rules as rules

ARM_SECS = 30 * 60  # a readied PC that never asked stops being answered after this
TOKEN_SECS = 6 * 3600  # a started PC fetches its files with its token for this long
LOOK_SECS = 5 * 60  # "Look for PCs"
KEEP_ENDED = 50  # finished jobs kept, for 30 days
KEEP_SECS = 30 * 86400
MAX_MACHINES = 32
KINDS = {"kiboto_os": "Install Kiboto OS", "catalog": "Install a system"}  # N1, and N2's catalog systems
ERASING: frozenset[str] = frozenset()  # kinds that erase a disk without asking at the PC (later batches)
FIRMWARE = ("uefi", "bios", "unknown")
LIVE = ("armed", "started")  # jobs that still do something
REFETCH_SECS = 120  # the same menu again to the same PC and loader (a loader that reads it twice)
_given: dict[str, dict[str, Any]] = {}  # each PC's menu as given, in memory only (it holds the token)
_ID = re.compile(r"^[mj]_[0-9a-f]{12}$")
_watching = threading.Event()


class NetbootError(ValueError):
    """A refusal in plain words, with a short code for the page."""

    def __init__(self, message: str, code: str = "netboot_refused"):
        super().__init__(message)
        self.code = code


def _path() -> str:
    return os.path.join(DATA_DIR, "netboot.json")


def _defaults() -> dict[str, Any]:
    return {"enabled": False, "interface": "", "machines": [], "jobs": [], "look_until": 0.0, "prepare": {}}


def state() -> dict[str, Any]:
    got = read_json(_path(), {})
    out = _defaults()
    if isinstance(got, dict):
        for k, default in list(out.items()):
            v = got.get(k)
            kinds = (int, float) if k == "look_until" else (type(default),)
            if type(v) in kinds:
                out[k] = v
    return out


def _save(st: dict[str, Any]) -> None:
    atomic_write_json(_path(), st)


# ---- where it runs -----------------------------------------------------------------------------


def edition_ok() -> bool:
    """Kiboto OS only in N1: the Companion gets it later as a helper container."""
    return runtime.managed_host()


def _need_edition() -> None:
    if not edition_ok():
        raise NetbootError(
            "Installing on a PC over the network is not available in Kiboto Companion yet.", "netboot_edition"
        )


def _need_on(st: dict[str, Any]) -> None:
    _need_edition()
    if not st["enabled"] or (st["prepare"].get("state") != "ready"):
        raise NetbootError("Turn on Install on a PC first.", "netboot_off")


def ports() -> list[dict[str, Any]]:
    from backend.services import netboot_host

    return netboot_host.home_ports()


def _port(st: dict[str, Any]) -> dict[str, Any]:
    """The chosen home port, as it is now (its address may have changed since it was chosen)."""
    found = next((p for p in ports() if p["interface"] == st["interface"]), None)
    if found is None:
        raise NetbootError("The network port chosen for this is not connected now.", "netboot_port")
    return found


def web_port() -> int:
    """Kiboto's web port, where the PCs fetch their menus and files (plain HTTP there)."""
    from backend.config import SETTINGS

    return int(getattr(SETTINGS, "port", 8082) or 8082)


def http_address(port: dict[str, Any]) -> str:
    return f"{port['address']}:{web_port()}"


# ---- the root side (the host door on Kiboto OS) ------------------------------------------------


def _apply(port: dict[str, Any], machines: list[dict[str, Any]], look: bool) -> dict[str, Any]:
    from backend.services import netboot_host

    return door.via(
        "netboot.apply",
        netboot_host.apply_here,
        interface=port["interface"],
        network=port["network"],
        http=http_address(port),
        machines=machines,
        look=bool(look),
    )


def _service_status() -> dict[str, Any]:
    from backend.services import netboot_host

    return door.via("netboot.status", netboot_host.status_here)


def _install_packages() -> dict[str, Any]:
    from backend.services import netboot_host

    return door.via("packages.netboot", netboot_host.packages_here)


# ---- the state ----------------------------------------------------------------------------------


def _tidy(st: dict[str, Any], now: float) -> bool:
    """Jobs past their time end; old finished ones go. True when something changed."""
    changed = False
    for job in st["jobs"]:
        if job.get("state") == "armed" and now >= float(job.get("expires_at") or 0):
            job.update(state="expired", ended_at=now)
            changed = True
        elif job.get("state") == "started" and now >= float(job.get("started_at") or 0) + TOKEN_SECS:
            job.update(state="ended", ended_at=now, token_sha256="")
            changed = True
    live = [j for j in st["jobs"] if j.get("state") in LIVE]
    ended = [j for j in st["jobs"] if j.get("state") not in LIVE and now - float(j.get("ended_at") or 0) < KEEP_SECS]
    kept = live + ended[-KEEP_ENDED:]
    if len(kept) != len(st["jobs"]):
        changed = True
    st["jobs"] = kept
    if st["look_until"] and now >= st["look_until"]:
        st["look_until"] = 0
        changed = True
    return changed


def _armed(st: dict[str, Any]) -> list[dict[str, Any]]:
    by_id = {m["id"]: m for m in st["machines"]}
    out = []
    for job in st["jobs"]:
        m = by_id.get(job.get("machine"))
        if job.get("state") == "armed" and m:
            out.append({"mac": m["mac"], "sb": bool(job.get("sb"))})
    return out


def _reconcile(st: dict[str, Any]) -> dict[str, Any]:
    """The service as the state says: answering the readied PCs, looking, or off."""
    armed = _armed(st)
    look = bool(st["look_until"])
    if not st["enabled"] or not st["interface"]:
        armed, look = [], False
    if not armed and not look:
        if not st["interface"]:
            return {"running": False}
        try:
            port = _port(st)
        except NetbootError:
            return {"running": False}
        return _apply(port, [], False)
    port = _port(st)
    if armed:
        write_grub_stub(port)  # the box's address may have changed since the last job
    done = _apply(port, armed, look)
    _watch()
    return done


def tick(now: float | None = None) -> bool:
    """Ends what is past its time and puts the service right; True while something is live."""
    now = time.time() if now is None else now
    with locked_json(_path()):
        st = state()
        if _tidy(st, now):
            _save(st)
            try:
                _reconcile(st)
            except (NetbootError, OSError, RuntimeError, ValueError) as e:
                logger.warning("[Netboot] The network starter could not be put right: %s", e)
        return bool(_armed(st) or st["look_until"] or any(j.get("state") == "started" for j in st["jobs"]))


def _spawn(target: Any, name: str) -> None:
    threading.Thread(target=target, name=name, daemon=True).start()


def _watch_loop(sleep: Any = time.sleep) -> None:
    try:
        while tick():
            sleep(15)
    finally:
        _watching.clear()


def _watch() -> None:
    """One thread at a time ends jobs and looking on time (the service's own 2-hour end backs it)."""
    if _watching.is_set():
        return
    _watching.set()
    _spawn(_watch_loop, "netboot")


def at_start() -> None:
    """After a restart: jobs that are still in time are answered again; the others end."""
    if not edition_ok() or not state()["enabled"]:
        return

    def run() -> None:
        try:
            with locked_json(_path()):
                st = state()
                _tidy(st, time.time())
                _save(st)
                _reconcile(st)  # the transient unit did not survive the restart
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[Netboot] Could not bring the network starter back: %s", e)

    _spawn(run, "netboot-start")


# ---- turning it on and off ----------------------------------------------------------------------


def _prepared(**fields: Any) -> None:
    with locked_json(_path()):
        st = state()
        st["prepare"] = {**st["prepare"], **fields, "at": time.time()}
        _save(st)


def prepare(write_tree: Any = None) -> dict[str, Any]:
    """The work after "Turn on", on its own thread: Debian's packages (dnsmasq-base, ipxe), then
    Debian's netboot files checked, then the starters' folder."""
    import httpx

    from backend.services import netboot_debian

    try:
        _prepared(state="packages", error="")
        _install_packages()
        _prepared(state="download", error="")
        got = netboot_debian.refresh(progress=lambda step: _prepared(step=step))
        (write_tree or write_tftp)()
        _prepared(state="ready", version=got.get("version", ""), error="", step="")
        return got
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Netboot] Getting ready failed: %s", e)
        _prepared(state="failed", error=str(e)[:300], step="")
        return {}
    except httpx.HTTPError as e:  # Debian's server could not be reached
        logger.warning("[Netboot] Getting ready failed: %s", e)
        _prepared(state="failed", error="Debian's server could not be reached. Try again later.", step="")
        return {}


def enable(interface: str, start: Any = None) -> dict[str, Any]:
    """Turns it on for this home port and starts getting ready (packages, Debian's files)."""
    _need_edition()
    from backend.services.firewall import NOT_LAN

    name = rules.interface(interface, NOT_LAN)
    if not any(p["interface"] == name for p in ports()):
        raise NetbootError("That port is not connected to a home network now.", "netboot_port")
    with locked_json(_path()):
        st = state()
        busy = (
            st["prepare"].get("state") in ("packages", "download")
            and time.time() - float(st["prepare"].get("at") or 0) < 1800
        )
        st.update(enabled=True, interface=name)
        if not busy:
            st["prepare"] = {"state": "packages", "error": "", "at": time.time()}
        _save(st)
    if not busy:
        (start or (lambda: _spawn(prepare, "netboot-prepare")))()
    return status()


def disable() -> dict[str, Any]:
    """Turns it off: every job stops, the service ends, the firewall closes again. The named PCs and
    Debian's files are kept for next time."""
    _need_edition()
    now = time.time()
    with locked_json(_path()):
        st = state()
        for job in st["jobs"]:
            if job.get("state") in LIVE:
                job.update(state="stopped", ended_at=now, token_sha256="")
        st.update(enabled=False, look_until=0)
        _save(st)
        port = next((p for p in ports() if p["interface"] == st["interface"]), None)
    if port:
        _apply(port, [], False)
    return status()


# ---- PCs ----------------------------------------------------------------------------------------


def clean_name(text: Any) -> str:
    name = unicodedata.normalize("NFC", str(text or "")).strip()
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C")
    if not name or len(name) > 60:
        raise NetbootError("Give the PC a name of 1 to 60 characters.", "netboot_name")
    return name


def _machine(st: dict[str, Any], mid: str) -> dict[str, Any]:
    m = next((m for m in st["machines"] if m["id"] == mid), None) if _ID.match(str(mid)) else None
    if m is None:
        raise LookupError("No such PC.")
    return m


def own_macs() -> set[str]:
    """This box's own network cards: never readied as a PC."""
    out = set()
    with contextlib.suppress(OSError):  # no /sys/class/net (not Linux): nothing to leave out
        for name in os.listdir("/sys/class/net"):
            with open(f"/sys/class/net/{name}/address", encoding="ascii") as f:
                out.add(f.read().strip().lower())
    return out


def add_machine(name: str, mac: str, firmware: str, by: str) -> dict[str, Any]:
    _need_edition()
    item = {
        "id": f"m_{secrets.token_hex(6)}",
        "name": clean_name(name),
        "mac": rules.mac(mac),
        "firmware": firmware if firmware in FIRMWARE else "unknown",
        "added_by": str(by)[:64],
        "added_at": time.time(),
    }
    if item["mac"] in own_macs():
        raise NetbootError("That is this box's own network card.", "netboot_own_mac")
    with locked_json(_path()):
        st = state()
        if any(m["mac"] == item["mac"] for m in st["machines"]):
            raise NetbootError("A PC with that network card address is already listed.", "netboot_known_mac")
        if len(st["machines"]) >= MAX_MACHINES:
            raise NetbootError(f"At most {MAX_MACHINES} PCs can be listed.", "netboot_too_many")
        st["machines"].append(item)
        _save(st)
    return item


def rename_machine(mid: str, name: str) -> dict[str, Any]:
    _need_edition()
    with locked_json(_path()):
        st = state()
        m = _machine(st, mid)
        m["name"] = clean_name(name)
        _save(st)
        return m


def remove_machine(mid: str) -> None:
    _need_edition()
    with locked_json(_path()):
        st = state()
        m = _machine(st, mid)
        if any(j.get("machine") == m["id"] and j.get("state") in LIVE for j in st["jobs"]):
            raise NetbootError("Stop this PC's job first.", "netboot_busy")
        st["machines"] = [x for x in st["machines"] if x["id"] != m["id"]]
        _save(st)


# ---- jobs ---------------------------------------------------------------------------------------


def _catalog_ready(ref: str) -> tuple[bool, str]:
    """(Secure Boot, the disc's path) of a catalog system a PC may be readied for now: Debian's
    checked netboot files, or the system's disc in the ISO folder that passed its distribution's
    signature check and has not changed since."""
    from backend.services import netboot_debian
    from backend.services import netboot_systems as systems

    rec = systems.recipe(ref)
    if rec is None:
        raise NetbootError("Choose what to install.", "netboot_kind")
    if rec["source"] == "debian":
        if not all(netboot_debian.path_of(n) for n in rec["initrds"] + (rec["kernel"],)):
            raise NetbootError("Debian's checked starter files are missing.", "netboot_files")
        return rec["secure_boot"], ""
    path = systems.disc_of(ref)
    if not path:
        raise NetbootError("Download this system in Disc images first.", "netboot_no_disc")
    if not systems.still_checked(ref, path):
        raise NetbootError("Check this system's disc first.", "netboot_unchecked")
    return rec["secure_boot"], path


def arm(
    mid: str,
    kind: str,
    by: str,
    typed_name: str = "",
    now: float | None = None,
    made: Any = None,
    ref: str = "",
) -> dict[str, Any]:
    """Readies one PC for one start (the route has checked the password and the confirmation)."""
    made = made or extra_initrd
    now = time.time() if now is None else now
    if kind not in KINDS:
        raise NetbootError("Choose what to install.", "netboot_kind")
    _need_on(state())
    sb, disc = True, ""
    if kind == "catalog":
        sb, disc = _catalog_ready(ref)
    else:
        try:
            made()  # Kiboto's files for the installer, ready before any PC is answered
        except (OSError, ValueError) as e:
            raise NetbootError(str(e)[:300], "netboot_not_ready") from None
    with locked_json(_path()):
        st = state()
        _need_on(st)
        _tidy(st, now)
        m = _machine(st, mid)
        if kind in ERASING and typed_name.strip() != m["name"]:
            raise NetbootError("Type the PC's name exactly as it is listed.", "netboot_typed_name")
        if any(j.get("machine") == m["id"] and j.get("state") in LIVE for j in st["jobs"]):
            raise NetbootError("This PC already has a job: stop it first.", "netboot_busy")
        if len(_armed(st)) >= rules.MAX_MACHINES:
            raise NetbootError(f"At most {rules.MAX_MACHINES} PCs can be ready at a time.", "netboot_too_many")
        job = {
            "id": f"j_{secrets.token_hex(6)}",
            "machine": m["id"],
            "what": {"kind": kind, "ref": ref} if kind == "catalog" else {"kind": kind},
            # Kiboto OS and Debian: Debian's signed starter on UEFI (Secure Boot on or off); the
            # other systems: iPXE (Secure Boot off); BIOS PCs: iPXE
            "sb": sb,
            "disc": disc,
            "token_sha256": "",
            "bound_ip": "",
            "armed_by": str(by)[:64],
            "armed_at": now,
            "expires_at": now + ARM_SECS,
            "state": "armed",
            "fetched": [],
        }
        st["jobs"].append(job)
        _save(st)
        try:
            _reconcile(st)
        except (OSError, RuntimeError, ValueError):
            st["jobs"] = [j for j in st["jobs"] if j["id"] != job["id"]]
            _save(st)
            raise
    logger.info("[Netboot] %s readied %s for one start from the network", by, m["mac"])
    return _job_view(job)


def stop(mid: str) -> dict[str, Any]:
    """Stops this PC's job at once: it is no longer answered and its files are no longer served."""
    _need_edition()
    now = time.time()
    with locked_json(_path()):
        st = state()
        m = _machine(st, mid)
        for job in st["jobs"]:
            if job.get("machine") == m["id"] and job.get("state") in LIVE:
                job.update(state="stopped", ended_at=now, token_sha256="")
        _save(st)
        _reconcile(st)
    return status()


def look(on: bool) -> dict[str, Any]:
    """Look for PCs for LOOK_SECS: the service listens and answers none but the readied ones."""
    with locked_json(_path()):
        st = state()
        _need_on(st)
        st["look_until"] = time.time() + LOOK_SECS if on else 0
        _save(st)
        _reconcile(st)
    return status()


# ---- what the PCs ask for (no session: home network, readied MAC, then the token) ---------------


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def neighbour_mac(ip: str, table: str = "/proc/net/arp") -> str:
    """The network card address this box's neighbour table holds for an IPv4 address, or ""."""
    try:
        with open(table, encoding="ascii") as f:
            lines = f.read().splitlines()[1:]
    except OSError:
        return ""  # no neighbour table: no PC is known by its address
    for line in lines:
        cols = line.split()
        if len(cols) >= 4 and cols[0] == ip and cols[2] != "0x0":
            return cols[3].lower()
    return ""


def pc_allowed(ip: str, st: dict[str, Any] | None = None) -> bool:
    """A PC's request: an IPv4 address in the network of the port the service runs on."""
    st = st or state()
    if not st["enabled"] or not st["interface"]:
        return False
    try:
        port = _port(st)
        return ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(port["network"])
    except (NetbootError, ValueError):
        return False


def first_script() -> str:
    """iPXE's first script, the same for every PC; "" when no PC is readied."""
    st = state()
    if not _armed(st):
        return ""
    return rules.ipxe_first(rules.http_address(http_address(_port(st)), rules.network(_port(st)["network"])))


def menu_for(mac: str, ip: str, loader: str, mac_of: Any = None, now: float | None = None) -> str:
    """This PC's menu (loader "ipxe" or "grub"): only for a readied PC asking from its own address.
    Fetching it is the job's one start: the PC is answered no more, and the menu carries the job's
    token for its files. "" for anything else."""
    now = time.time() if now is None else now
    try:
        m_addr = rules.mac(mac)
    except rules.Refused:
        return ""
    if (mac_of or neighbour_mac)(ip) != m_addr:
        return ""
    with locked_json(_path()):
        st = state()
        _tidy(st, now)
        again = _given_again(st, m_addr, ip, loader, now)
        if again:
            return again
        machine = next((m for m in st["machines"] if m["mac"] == m_addr), None)
        job = next(
            (j for j in st["jobs"] if machine and j.get("machine") == machine["id"] and j.get("state") == "armed"),
            None,
        )
        if machine is None or job is None or not _loader_fits(job, loader):
            return ""
        port = _port(st)
        token = secrets.token_urlsafe(32)
        job.update(state="started", started_at=now, token_sha256=_sha(token), bound_ip=ip, loader=loader)
        _save(st)
        _reconcile(st)  # answered no more
    http = rules.http_address(http_address(port), rules.network(port["network"]))
    logger.info("[Netboot] %s started from the network (%s)", m_addr, loader)
    menu = _menu(job, http, token, m_addr, loader)
    _given[m_addr] = {"ip": ip, "loader": loader, "digest": _sha(token), "menu": menu, "until": now + REFETCH_SECS}
    return menu


def _given_again(st: dict[str, Any], m_addr: str, ip: str, loader: str, now: float) -> str:
    """The menu this PC was given, again, for REFETCH_SECS: to the same address and loader, while
    its job is still the started one (GRUB may read a file a second time, with a byte range). It
    starts nothing new: the job's one start was the first fetch."""
    seen = _given.get(m_addr)
    if not seen:
        return ""
    live = any(j.get("state") == "started" and j.get("token_sha256") == seen["digest"] for j in st["jobs"])
    if not live or now >= seen["until"]:
        _given.pop(m_addr, None)
        return ""
    return seen["menu"] if (seen["ip"], seen["loader"]) == (ip, loader) else ""


def _loader_fits(job: dict[str, Any], loader: str | None) -> bool:
    """GRUB (Debian's signed starter) starts only Debian-signed kernels: a system from a disc is
    started by iPXE only."""
    from backend.services import netboot_systems as systems

    if loader not in ("ipxe", "grub", "grub-colon"):
        return False
    what = job.get("what") or {}
    if what.get("kind") != "catalog":
        return True
    rec = systems.recipe(what.get("ref", ""))
    return rec is not None and (loader == "ipxe" or rec["source"] == "debian")


def _menu(job: dict[str, Any], http: tuple[str, int], token: str, mac: str, loader: str) -> str:
    from backend.services import netboot_systems as systems

    what = job["what"]
    grub = loader in ("grub", "grub-colon")
    sep = ":" if loader == "grub-colon" else ","
    if what["kind"] != "catalog":
        path = f"{rules.ROUTE}/t/{token}/f"
        kernel, initrds = rules.KIBOTO_FILES
        files = (kernel, initrds + _firmware(""))
        if grub:
            return rules.grub_menu(http, path, KINDS[what["kind"]], rules.KIBOTO_OS_ARGS, sep, files)
        return rules.ipxe_menu(f"http://{http[0]}:{http[1]}{path}", KINDS[what["kind"]], rules.KIBOTO_OS_ARGS, files)
    from backend.services import vm_catalog

    item = vm_catalog.entry(what["ref"]) or {}
    title = f"Install {item.get('name') or what['ref']}"
    plan = systems.boot_plan(what["ref"], f"http://{http[0]}:{http[1]}{rules.ROUTE}", token, mac)
    rec = systems.recipe(what["ref"]) or {}
    files = (plan["kernel"], plan["initrds"] + (_firmware("f/") if rec.get("source") == "debian" else ()))
    if grub:
        return rules.grub_menu(http, f"{rules.ROUTE}/t/{token}", title, plan["args"], sep, files, plan["tail"])
    return rules.ipxe_menu(
        f"http://{http[0]}:{http[1]}{rules.ROUTE}/t/{token}", title, plan["args"], files, plan["tail"]
    )


def _firmware(prefix: str) -> tuple[str, ...]:
    """Debian's network card firmware as one more initrd after Debian's installer, when the checked
    set has it (a set kept before it was added has none until the feature is turned on again)."""
    from backend.services import netboot_debian

    return (prefix + netboot_debian.FIRMWARE,) if netboot_debian.path_of(netboot_debian.FIRMWARE) else ()


def file_for(token: str, name: str, ip: str, now: float | None = None) -> str:
    """The path of a started job's file for its PC (the address that started it), or ""."""
    from backend.services import netboot_debian

    now = time.time() if now is None else now
    try:
        digest = _sha(rules.token(token))
    except rules.Refused:
        return ""
    if name not in ("linux", "initrd.gz", "kiboto.cpio.gz", netboot_debian.FIRMWARE):
        return ""
    job = _started(digest, ip, now)
    if job is None:
        return ""
    if name == netboot_debian.FIRMWARE:  # with Debian's installer only; not one of the counted files
        return netboot_debian.path_of(name) if "initrd.gz" in _files_of(job) else ""
    if name not in _files_of(job):
        return ""
    _fetched(job["id"], name)
    if name == "kiboto.cpio.gz":
        return extra_initrd()
    return netboot_debian.path_of(name)


def _started(digest: str, ip: str, now: float) -> dict[str, Any] | None:
    """The started job with this token's hash, asked for from the address that started it."""
    with locked_json(_path()):
        st = state()
        if _tidy(st, now):
            _save(st)
        job = next((j for j in st["jobs"] if j.get("state") == "started" and j.get("token_sha256") == digest), None)
    return job if job is not None and job.get("bound_ip") == ip else None


def _files_of(job: dict[str, Any]) -> tuple[str, ...]:
    """The f/ files a job serves: Kiboto OS's three, Debian's two, none for a system from a disc."""
    from backend.services import netboot_systems as systems

    what = job.get("what") or {}
    if what.get("kind") != "catalog":
        return ("linux", "initrd.gz", "kiboto.cpio.gz")
    rec = systems.recipe(what.get("ref", ""))
    return tuple(rec["marks"]) if rec and rec["source"] == "debian" else ()


def _fetched(jid: str, mark: str) -> None:
    """Notes a file the PC fetched (the page shows how far its start got)."""
    with locked_json(_path()):
        st = state()
        job = next((j for j in st["jobs"] if j.get("id") == jid), None)
        if job is not None and mark not in job["fetched"]:
            job["fetched"].append(mark)
            _save(st)


def disc_job(token: str, ip: str, now: float | None = None) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(job, recipe) of a started job whose system comes from a disc, for its PC: the token's job,
    from the address that started it, its disc still the very file that passed the check."""
    from backend.services import netboot_systems as systems

    now = time.time() if now is None else now
    try:
        digest = _sha(rules.token(token))
    except rules.Refused:
        return None
    job = _started(digest, ip, now)
    what = (job or {}).get("what") or {}
    rec = systems.recipe(what.get("ref", "")) if what.get("kind") == "catalog" else None
    if job is None or rec is None or rec["source"] != "iso":
        return None
    if not systems.still_checked(what["ref"], str(job.get("disc") or "")):
        logger.warning("[Netboot] A readied system's disc changed after its check: not served")
        return None
    return job, rec


def disc_file(
    token: str, inner: str, ip: str, now: float | None = None
) -> tuple[str, dict[str, Any], list[list[int]]] | None:
    """A file inside a started job's disc: (the disc, its row, its extents), or None."""
    from backend.services import disc_image

    found = disc_job(token, ip, now)
    if found is None:
        return None
    job, rec = found
    try:
        where = disc_image.inner_path(inner).lstrip("/")
        row, extents = disc_image.readable_file(job["disc"], where, who="netboot")
    except disc_image.ImageError:
        return None
    if where in rec["marks"]:
        _fetched(job["id"], where)
    return job["disc"], row, extents


def whole_disc(token: str, ip: str, now: float | None = None) -> str:
    """The whole disc of a started job whose installer loads it (Ubuntu), or ""."""
    found = disc_job(token, ip, now)
    if found is None or "disc" not in found[1]["marks"]:
        return ""
    _fetched(found[0]["id"], "disc")
    return found[0]["disc"]


def extra_initrd() -> str:
    from backend import __version__
    from backend.services import netboot_initrd

    return netboot_initrd.build(netboot_initrd.release_installer(__version__))


# ---- the starters' folder -----------------------------------------------------------------------


def write_tftp(data_dir: str = "") -> str:
    """The TFTP folder dnsmasq serves as Kiboto's user: iPXE's two starters (Debian's ipxe package),
    Debian's signed shim and GRUB from the checked set, and GRUB's menu that fetches each PC's own."""
    from backend.services import netboot_debian, netboot_host

    top = netboot_host.tftp_dir(data_dir)
    os.makedirs(os.path.join(top, rules.DEBIAN_DIR, "grub"), exist_ok=True)
    for name in (rules.BIOS_LOADER, rules.EFI_LOADER):
        shutil.copyfile(os.path.join(netboot_host.IPXE_DIR, name), os.path.join(top, name))
    for name, rel in (("bootnetx64.efi", rules.SHIM), ("grubx64.efi", rules.GRUB)):
        src = netboot_debian.path_of(name, data_dir)
        if not src:
            raise NetbootError("Debian's checked starter files are missing.", "netboot_files")
        shutil.copyfile(src, os.path.join(top, rel))
    _own(top)
    return top


def _own(top: str) -> None:
    """dnsmasq serves only its own user's files (tftp-secure): where Kiboto itself runs as root (its
    web user turned off), the folder it just wrote is handed to that user."""
    if os.geteuid() != 0:
        return
    import pwd

    try:
        user = pwd.getpwnam(netboot_host_user())
    except KeyError:
        return
    for here, dirs, names in os.walk(top):
        for name in [*dirs, *names]:
            os.lchown(os.path.join(here, name), user.pw_uid, user.pw_gid)
    os.lchown(top, user.pw_uid, user.pw_gid)


def netboot_host_user() -> str:
    from backend.services import netboot_host

    return netboot_host.USER


def write_grub_stub(port: dict[str, Any], data_dir: str = "") -> None:
    from backend.services import netboot_host

    http = rules.http_address(http_address(port), rules.network(port["network"]))
    path = os.path.join(netboot_host.tftp_dir(data_dir), rules.GRUB_CFG)
    tmp = path + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(rules.grub_stub(http))
    os.replace(tmp, path)
    _own(os.path.dirname(path))


# ---- catalog systems (N2) -----------------------------------------------------------------------


def systems() -> dict[str, Any]:
    """The catalog systems a PC can install over the network, as the page shows them."""
    from backend.services import netboot_debian
    from backend.services import netboot_systems as systems_

    _need_edition()
    st = state()
    debian = st["prepare"].get("state") == "ready" and bool(netboot_debian.path_of("linux"))
    return {"systems": systems_.offers(debian), "others": systems_.others()}


def check_system(cid: str) -> dict[str, Any]:
    """Starts checking a system's disc (Install on a PC must be on)."""
    from backend.services import netboot_systems as systems_

    _need_on(state())
    return systems_.start_check(cid)


# ---- what the page shows ------------------------------------------------------------------------


def _job_view(job: dict[str, Any]) -> dict[str, Any]:
    keep = ("id", "machine", "what", "armed_by", "armed_at", "expires_at", "started_at", "ended_at", "state")
    out = {k: job.get(k) for k in keep if k in job}
    out["fetched"] = list(job.get("fetched") or [])
    out["total"] = len(_files_of(job)) or _marks(job)
    return out


def _marks(job: dict[str, Any]) -> int:
    from backend.services import netboot_systems as systems

    rec = systems.recipe(((job.get("what") or {}).get("ref")) or "")
    return len(rec["marks"]) if rec else 0


def status(with_service: bool = False) -> dict[str, Any]:
    """What the page shows. Never a token or its hash."""
    st = state()
    now = time.time()
    if _tidy(st, now):
        tick(now)
        st = state()
    out: dict[str, Any] = {
        "edition_ok": edition_ok(),
        "enabled": st["enabled"],
        "interface": st["interface"],
        "prepare": {k: st["prepare"].get(k) for k in ("state", "step", "error", "version", "at")},
        "machines": st["machines"],
        "jobs": [_job_view(j) for j in st["jobs"]],
        "look_until": st["look_until"],
        "arm_minutes": ARM_SECS // 60,
        "kinds": sorted(KINDS),
    }
    if edition_ok():
        out["ports"] = ports()
    if with_service and edition_ok() and st["enabled"]:
        try:
            svc = _service_status()
        except (OSError, RuntimeError, ValueError) as e:
            svc = {"running": False, "error": str(e)[:200]}
        known = {m["mac"] for m in st["machines"]}
        since = st["look_until"] - LOOK_SECS if st["look_until"] else now
        out["service"] = {"running": bool(svc.get("running")), "interface": svc.get("interface", "")}
        out["seen"] = [
            {**s, "known": s["mac"] in known}
            for s in svc.get("seen") or []
            if not s.get("armed") and float(s.get("at") or 0) >= since - 1
        ]
    return out
