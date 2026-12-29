"""Install on a PC (ADR 0032, batch N2): the catalog systems a PC can install over the network.

Each system has a recipe: where its kernel and initrd come from and the words its installer needs
to find the rest of itself over HTTP. A system without a recipe is not offered over the network
(the owner's answer 6a: "use a USB stick").

- Debian 13: Debian's own netboot kernel and installer, the set N1 keeps after Debian's chain of
  checks (netboot_debian). Debian's signed shim and GRUB start it, so Secure Boot may stay on.
- Ubuntu, Fedora, Alpine and Arch: the kernel and initrd inside the catalog's disc in the ISO
  folder (read with disc_image, no mount, no copy), started by iPXE; the installer fetches the rest
  from the same disc (the whole disc for Ubuntu, its files for the others). Secure Boot must be off
  on the PC for these (Debian's iPXE is not signed).

Before a PC is readied for one of these, its disc is checked along the distribution's own signed
chain, the way netboot_debian checks Debian's files; nothing that did not pass is ever served:

    Ubuntu: SHA256SUMS, signed (SHA256SUMS.gpg) by Ubuntu's CD image key
    Fedora: the release's CHECKSUM file, clear-signed by Fedora 45's key
    Alpine: the disc's own signature (.asc) by Alpine's release key
    Arch:   the disc's own signature (.sig) by Arch's release key

gpgv checks each signature with a keyring that holds only that distribution's key, fetched once from
keyserver.ubuntu.com and kept only when its fingerprint is the pinned one (as lxc_images does); the
signature must be that key's. The disc's SHA-256 must then be the one the signed list names (Ubuntu,
Fedora) and always the one Kiboto's catalog pins. A passed check is kept with the file's identity
(device, inode, size, change times): a file that changed since is not served until it is checked
again."""

from __future__ import annotations

import hashlib
import http.client
import os
import re
import shutil
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json

UBUNTU_SIGNER = "843938DF228D22F7B3742BC0D94AA3F0EFE21092"  # Ubuntu CD Image Automatic Signing Key (2012)
FEDORA_45_SIGNER = "4F50A6114CD5C6976A7F1179655A4B02F577861E"  # Fedora (45)
ALPINE_SIGNER = "0482D84022F52DF1C4E7CD43293ACD0907D9495A"  # Natanael Copa, Alpine's releases
ARCH_SIGNER = "3E80CA1A8B89F69CBA57D98A76A5EF9054449A5C"  # Pierre Schmitz, Arch's releases
KEY_URL = "https://keyserver.ubuntu.com/pks/lookup?op=get&options=mr&search=0x"
HOSTS = (
    "keyserver.ubuntu.com",
    "releases.ubuntu.com",
    "download.fedoraproject.org",
    "dl.fedoraproject.org",
    "dl-cdn.alpinelinux.org",
    "geo.mirror.pkgbuild.com",
)
SMALL_MAX = 256 * 1024  # a key, a signature, a checksum list
GPGV_SECS = 900  # gpgv reads a whole disc for Alpine's and Arch's signatures

# {tree}: the job's disc as a folder; {disc}: the whole disc file; {bootif}: the PC's own network
# card (so an installer with several picks the one that started)
RECIPES: dict[str, dict[str, Any]] = {
    "debian-13": {
        "source": "debian",
        "kernel": "linux",
        "initrds": ("initrd.gz",),
        "args": "vga=788",
        "tail": " --- quiet",
        "secure_boot": True,
        "ram_gb": 1,
        "marks": ("linux", "initrd.gz"),
    },
    "ubuntu-2404": {
        "source": "iso",
        "kernel": "casper/vmlinuz",
        "initrds": ("casper/initrd",),
        "args": "root=/dev/ram0 ramdisk_size=1500000 cloud-config-url=/dev/null ip=dhcp url={disc}",
        "tail": " ---",
        "secure_boot": False,
        "ram_gb": 7,  # casper loads the whole disc (4.1 GB) into memory
        "marks": ("casper/vmlinuz", "casper/initrd", "disc"),
        "check": {
            "how": "sums",
            "list": "https://releases.ubuntu.com/24.04.5/SHA256SUMS",
            "sig": "https://releases.ubuntu.com/24.04.5/SHA256SUMS.gpg",
            "key": UBUNTU_SIGNER,
        },
    },
    "ubuntu-2604": {
        "source": "iso",
        "kernel": "casper/vmlinuz",
        "initrds": ("casper/initrd",),
        "args": "root=/dev/ram0 ramdisk_size=1500000 cloud-config-url=/dev/null ip=dhcp url={disc}",
        "tail": " ---",
        "secure_boot": False,
        "ram_gb": 5,  # the whole disc (2.9 GB) in memory
        "marks": ("casper/vmlinuz", "casper/initrd", "disc"),
        "check": {
            "how": "sums",
            "list": "https://releases.ubuntu.com/26.04.1/SHA256SUMS",
            "sig": "https://releases.ubuntu.com/26.04.1/SHA256SUMS.gpg",
            "key": UBUNTU_SIGNER,
        },
    },
    "ubuntu-2604-desktop": {
        "source": "iso",
        "kernel": "casper/vmlinuz",
        "initrds": ("casper/initrd",),
        "args": "root=/dev/ram0 ramdisk_size=1500000 cloud-config-url=/dev/null ip=dhcp url={disc}",
        "tail": " ---",
        "secure_boot": False,
        "ram_gb": 10,  # the whole disc (6.5 GB) in memory, and a desktop
        "marks": ("casper/vmlinuz", "casper/initrd", "disc"),
        "check": {
            "how": "sums",
            "list": "https://releases.ubuntu.com/26.04.1/SHA256SUMS",
            "sig": "https://releases.ubuntu.com/26.04.1/SHA256SUMS.gpg",
            "key": UBUNTU_SIGNER,
        },
    },
    "fedora-45": {
        "source": "iso",
        "kernel": "images/pxeboot/vmlinuz",
        "initrds": ("images/pxeboot/initrd.img",),
        "args": "inst.repo={tree} ip=dhcp",
        "tail": " quiet",
        "secure_boot": False,
        "ram_gb": 3,  # the installer's own image (0.9 GB) in memory
        "marks": ("images/pxeboot/vmlinuz", "images/pxeboot/initrd.img", "images/install.img"),
        "check": {
            "how": "clearsigned",
            "list": "https://download.fedoraproject.org/pub/fedora/linux/releases/45/Server/x86_64/iso/Fedora-Server-45-1.4-x86_64-CHECKSUM",
            "key": FEDORA_45_SIGNER,
        },
    },
    "fedora-45-workstation": {
        "source": "iso",
        "kernel": "boot/x86_64/loader/linux",
        "initrds": ("boot/x86_64/loader/initrd",),
        "args": "root=live:{tree}/LiveOS/squashfs.img rd.live.image rd.neednet=1 ip=dhcp",
        "tail": " quiet rhgb",
        "secure_boot": False,
        "ram_gb": 6,  # the live system (2.6 GB) in memory
        "marks": ("boot/x86_64/loader/linux", "boot/x86_64/loader/initrd", "LiveOS/squashfs.img"),
        "check": {
            "how": "clearsigned",
            "list": "https://dl.fedoraproject.org/pub/fedora/linux/releases/45/Workstation/x86_64/iso/Fedora-Workstation-45-1.4-x86_64-CHECKSUM",
            "key": FEDORA_45_SIGNER,
        },
    },
    "alpine-324": {
        "source": "iso",
        "kernel": "boot/vmlinuz-lts",
        "initrds": ("boot/initramfs-lts",),
        "args": "modules=loop,squashfs,sd-mod,usb-storage ip=dhcp alpine_repo={tree}/apks modloop={tree}/boot/modloop-lts",
        "tail": " quiet",
        "secure_boot": False,
        "ram_gb": 1,
        "marks": ("boot/vmlinuz-lts", "boot/initramfs-lts", "boot/modloop-lts"),
        "check": {
            "how": "iso-sig",
            "sig": "https://dl-cdn.alpinelinux.org/alpine/v3.24/releases/x86_64/alpine-standard-3.24.4-x86_64.iso.asc",
            "key": ALPINE_SIGNER,
        },
    },
    "arch": {
        "source": "iso",
        "kernel": "arch/boot/x86_64/vmlinuz-linux",
        "initrds": ("arch/boot/x86_64/initramfs-linux.img",),
        "args": "archisobasedir=arch archiso_http_srv={tree}/ cms_verify=y ip=dhcp BOOTIF={bootif}",
        "tail": "",
        "secure_boot": False,
        "ram_gb": 3,  # the live system (1.1 GB) copied into memory
        "marks": ("arch/boot/x86_64/vmlinuz-linux", "arch/boot/x86_64/initramfs-linux.img", "arch/x86_64/airootfs.sfs"),
        "check": {
            "how": "iso-sig",
            "sig": "https://geo.mirror.pkgbuild.com/iso/2026.12.01/archlinux-2026.12.01-x86_64.iso.sig",
            "key": ARCH_SIGNER,
        },
    },
}

Fetch = Callable[[str, str, int], None]  # url, path, most bytes
Run = Callable[..., tuple[int, str]]

_lock = threading.Lock()  # one check at a time: each reads a whole disc
_checking: dict[str, dict[str, Any]] = {}  # catalog id -> {"state", "step", "error", "at"} of this run


class Unverified(ValueError):
    """A disc that did not pass its distribution's chain of checks: it is not served."""


def recipe(cid: str) -> dict[str, Any] | None:
    return RECIPES.get(str(cid or ""))


def _top(data_dir: str = "") -> str:
    return os.path.join(data_dir or DATA_DIR, "netboot")


def _records_path(data_dir: str = "") -> str:
    return os.path.join(_top(data_dir), "checked.json")


def identity(path: str) -> dict[str, int]:
    """What says a file is still the one that was checked: a write or a replacement changes one."""
    st = os.stat(path)
    return {
        "dev": st.st_dev,
        "ino": st.st_ino,
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "ctime_ns": st.st_ctime_ns,
    }


def record(cid: str, data_dir: str = "") -> dict[str, Any]:
    got = read_json(_records_path(data_dir), {})
    rec = got.get(cid) if isinstance(got, dict) else None
    return rec if isinstance(rec, dict) else {}


def still_checked(cid: str, path: str, data_dir: str = "") -> bool:
    """True when `path` is the very file that passed the check for this system."""
    rec = record(cid, data_dir)
    if not rec or not path or rec.get("path") != path or os.path.islink(path):
        return False
    try:
        return identity(path) == rec.get("identity")
    except OSError:
        return False


# ---- the checks ---------------------------------------------------------------------------------


def _fetch(url: str, path: str, most: int) -> None:
    """One small file from a distribution's own server over HTTPS (redirects checked, as every
    outside fetch); a mirror it redirects to is fine, since what it sends is checked by signature."""
    from urllib.parse import urlsplit

    from backend.services import safe_fetch

    if not url.startswith("https://") or urlsplit(url).hostname not in HOSTS:
        raise Unverified("Only the distribution's own server is asked.")
    status, _headers, body = safe_fetch.safe_fetch(url, timeout=60, max_bytes=most)
    if status != 200:
        raise OSError(f"{url.rsplit('/', 1)[-1]}: the server answered {status}")
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb") as f:
        f.write(body)


def _run(cmd: list[str], timeout: float = 60) -> tuple[int, str]:
    from backend.services import host_basics

    return host_basics.run(cmd, timeout=timeout)


def keyring(fpr: str, fetch: Fetch, data_dir: str = "") -> str:
    """A keyring with only this distribution's key, fetched once; another fingerprint is refused."""
    from backend.services import lxc_images

    folder = os.path.join(_top(data_dir), "keys")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{fpr}.gpg")
    if os.path.isfile(path) and lxc_images.key_fingerprint(path) == fpr:
        return path
    armored = path + ".asc"
    fetch(KEY_URL + fpr, armored, 1 << 20)
    try:
        with open(armored, encoding="ascii", errors="replace") as f:
            data = lxc_images.dearmor(f.read())
    except lxc_images.Unverified as e:
        raise Unverified(str(e)) from None
    finally:
        os.unlink(armored)
    tmp = path + ".new"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb") as f:
        f.write(data)
    if lxc_images.key_fingerprint(tmp) != fpr:
        os.unlink(tmp)
        raise Unverified("The key server gave another key than the distribution's.")
    os.replace(tmp, path)
    return path


def _signed_by(fpr: str, ring: str, files: list[str], run: Run) -> None:
    """Raises Unverified unless gpgv says a good signature by exactly this key."""
    from backend.services import lxc_images

    code, said = run(["gpgv", "--status-fd", "1", "--keyring", ring, *files], timeout=GPGV_SECS)
    if code != 0 or not lxc_images.signer_ok(said or "", fpr):
        raise Unverified("The signature is not the distribution's.")


_SUMS = re.compile(r"^([0-9a-f]{64}) [ *](\S+)$")
_FEDORA = re.compile(r"^SHA256 \((\S+)\) = ([0-9a-f]{64})$")


def listed_sha(how: str, text: str, name: str) -> str:
    """The SHA-256 the signed list names for `name`; "" when it names none."""
    for line in text.splitlines():
        line = line.strip()
        if how == "sums" and (m := _SUMS.match(line)) and m.group(2) == name:
            return m.group(1)
        if how == "clearsigned" and (m := _FEDORA.match(line)) and m.group(1) == name:
            return m.group(2)
    return ""


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check(
    cid: str,
    path: str,
    fetch: Fetch | None = None,
    run: Run | None = None,
    data_dir: str = "",
    say: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Checks the disc at `path` for system `cid` along its distribution's chain and keeps the
    result. Unverified (nothing kept) when a check fails; OSError when a server could not be
    reached or the file read."""
    from backend.services import netboot_debian, vm_catalog

    fetch, run, say = fetch or _fetch, run or _run, say or (lambda _s: None)
    rec_in, item = recipe(cid), vm_catalog.entry(cid)
    if not rec_in or rec_in["source"] != "iso" or not item:
        raise Unverified("This system has no disc to check.")
    plan = rec_in["check"]
    if not os.path.isabs(path) or not os.path.isfile(path) or os.path.islink(path):
        raise Unverified("The disc is not in the ISO folder.")
    before = identity(path)
    name = vm_catalog.kept_name(item)
    work = os.path.join(_top(data_dir), "checking")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, mode=0o755)
    try:
        say("key")
        ring = keyring(plan["key"], fetch, data_dir)
        say("signature")
        listed = ""
        if plan["how"] == "sums":
            sums, sig = os.path.join(work, "SHA256SUMS"), os.path.join(work, "SHA256SUMS.gpg")
            fetch(plan["list"], sums, SMALL_MAX)
            fetch(plan["sig"], sig, SMALL_MAX)
            _signed_by(plan["key"], ring, [sig, sums], run)
            with open(sums, encoding="utf-8", errors="replace") as f:
                listed = listed_sha("sums", f.read(), name)
        elif plan["how"] == "clearsigned":
            sums = os.path.join(work, "CHECKSUM")
            fetch(plan["list"], sums, SMALL_MAX)
            _signed_by(plan["key"], ring, [sums], run)
            with open(sums, encoding="utf-8", errors="replace") as f:
                try:
                    signed = netboot_debian.signed_text(f.read())
                except netboot_debian.Unverified as e:
                    raise Unverified(str(e)) from None
            listed = listed_sha("clearsigned", signed, name)
        else:  # the disc's own signature: gpgv reads the whole disc
            sig = os.path.join(work, "disc.sig")
            fetch(plan["sig"], sig, SMALL_MAX)
            _signed_by(plan["key"], ring, [sig, path], run)
            listed = item["sha256"]
        if listed != item["sha256"]:
            raise Unverified("The distribution's signed list does not name the disc Kiboto knows.")
        say("hashing")
        if sha256_of(path) != item["sha256"]:
            raise Unverified("This disc is not the distribution's: its checksum differs.")
        if identity(path) != before:
            raise Unverified("The disc changed while it was checked.")
        done = {"path": path, "identity": before, "sha256": item["sha256"], "key": plan["key"], "at": time.time()}
        _keep(cid, done, data_dir)
        logger.info("[Netboot] %s's disc checked with its distribution's signature", cid)
        return done
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _keep(cid: str, done: dict[str, Any], data_dir: str = "") -> None:
    os.makedirs(_top(data_dir), exist_ok=True)
    with locked_json(_records_path(data_dir)):
        got = read_json(_records_path(data_dir), {})
        got = got if isinstance(got, dict) else {}
        got[cid] = done
        atomic_write_json(_records_path(data_dir), got)


def disc_of(cid: str, files: list[dict[str, Any]] | None = None) -> str:
    """The system's disc in the ISO folder (its catalog file name), or ""."""
    from backend.services import vm_catalog, vm_host

    files = vm_host.scan_isos() if files is None else files
    return vm_catalog.find_local(cid, files) or ""


def _spawn(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="netboot-check", daemon=True).start()


def start_check(cid: str, spawn: Callable[[Callable[[], None]], None] | None = None) -> dict[str, Any]:
    """Starts checking a system's disc on its own thread; one check at a time."""
    rec_in = recipe(cid)
    if not rec_in or rec_in["source"] != "iso":
        raise LookupError("This system has no disc to check.")
    path = disc_of(cid)
    if not path:
        raise FileNotFoundError("Download this system in Disc images first.")
    if not _lock.acquire(blocking=False):
        raise BlockingIOError("Another system is being checked. Try again when it is done.")
    _checking[cid] = {"state": "checking", "step": "key", "error": "", "at": time.time()}

    def work() -> None:
        try:
            check(cid, path, say=lambda step: _checking[cid].update(step=step))
            _checking.pop(cid, None)
        except Unverified as e:
            _checking[cid] = {"state": "failed", "step": "", "error": str(e)[:300], "at": time.time()}
        except (OSError, ValueError, http.client.HTTPException) as e:
            logger.warning("[Netboot] Checking %s's disc stopped: %s", cid, e)
            words = "The distribution's server could not be reached, or the disc could not be read."
            _checking[cid] = {"state": "failed", "step": "", "error": words, "at": time.time()}
        finally:
            _lock.release()

    try:
        (spawn or _spawn)(work)
    except RuntimeError:  # no thread could be started
        _checking.pop(cid, None)
        _lock.release()
        raise
    return _checking.get(cid, {"state": "checked"})


def _state_of(cid: str, path: str) -> dict[str, Any]:
    live = _checking.get(cid)
    if live:
        return dict(live)
    if path and still_checked(cid, path):
        return {"state": "checked", "at": record(cid).get("at")}
    return {"state": "none"}


def offers(debian_ready: bool, files: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The systems with a recipe, as the page shows them: whether the disc is there and checked,
    the memory the PC needs and whether it starts with Secure Boot on. Never a path."""
    from backend.services import vm_catalog, vm_host

    files = vm_host.scan_isos() if files is None else files
    out = []
    for cid, rec_in in RECIPES.items():
        item = vm_catalog.entry(cid)
        if not item:
            continue
        row = {
            "id": cid,
            "name": item["name"],
            "distribution": item["distribution"],
            "secure_boot": rec_in["secure_boot"],
            "ram_gb": rec_in["ram_gb"],
        }
        if rec_in["source"] == "debian":
            row.update(downloaded=True, check={"state": "checked" if debian_ready else "none"}, ready=debian_ready)
        else:
            path = vm_catalog.find_local(cid, files) or ""
            state = _state_of(cid, path)
            row.update(downloaded=bool(path), check=state, ready=bool(path) and state["state"] == "checked")
        out.append(row)
    return out


def others() -> list[str]:
    """Catalog installers with no recipe: offered on a USB stick only."""
    from backend.services import vm_catalog

    return [c["name"] for c in vm_catalog.CATALOG if c["kind"] == "installer" and c["id"] not in RECIPES]


def boot_plan(cid: str, base: str, token: str, mac: str) -> dict[str, Any]:
    """The kernel, initrds and command line of a started job: paths relative to the job's web
    folder `base`/t/<token>, the command line with the job's own addresses filled in."""
    from backend.services import netboot_rules as rules

    rec_in = RECIPES[cid]
    job = f"{base}/t/{rules.token(token)}"
    folder = "f" if rec_in["source"] == "debian" else "iso"
    args = rec_in["args"].format(tree=f"{job}/iso", disc=f"{job}/disc.iso", bootif="01-" + rules.hyphens(mac))
    return {
        "kernel": f"{folder}/{rec_in['kernel']}",
        "initrds": tuple(f"{folder}/{i}" for i in rec_in["initrds"]),
        "args": rules.boot_args(args),
        "tail": rec_in["tail"],
    }
