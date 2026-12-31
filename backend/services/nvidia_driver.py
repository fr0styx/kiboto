"""Settings › Hardware & power › Graphics: NVIDIA's own (closed-source) driver, on Kiboto OS only.

Debian starts an NVIDIA card on its built-in open driver, which cannot convert videos or run CUDA.
NVIDIA's own driver comes from Debian's non-free component, and Docker GPU pass-through uses the
NVIDIA Container Toolkit from NVIDIA's signed apt repository (key pinned by OpenPGP v4 fingerprint).
The switch (off by default, admins only) goes through one narrow host-door operation,
`packages.nvidia` (ADR 0006): its only argument is on/off, and it installs or removes only Kiboto's
fixed package list, never a package or path named by the caller. The door starts a unit of its own
(apt takes minutes) that runs this module's `main`. The page also shows the same commands to run by
hand, and links the docs. Kiboto never restarts the machine by itself; the driver loads after the
next start. With Secure Boot on, Kiboto generates and queues this machine's DKMS signing key for
firmware enrollment automatically even when ZFS is not installed (secure_boot.py). On Kiboto
Companion the host's own system owns its drivers.

Programs are started only through host_set.run (the runner the host packages already use).
"""

import base64
import contextlib
import hashlib
import os
import re
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable
from typing import Any

from backend import runtime
from backend.config import DATA_DIR, HOST_SYS, logger
from backend.fsutil import atomic_write_json, atomic_write_text, read_json

NVIDIA = "10de"
DOOR_OP = "packages.nvidia"
UNIT = "kiboto-nvidia"
DOCS = "https://github.com/fr0styx/kiboto/blob/main/docs/HARDWARE.md#nvidia-graphics-cards"
HEADERS = "linux-headers-amd64"
PACKAGES = ("nvidia-kernel-dkms", "nvidia-driver", "firmware-misc-nonfree")
TOOLKIT_PACKAGE = "nvidia-container-toolkit"
# any of these installed means NVIDIA's kernel module is there (the open-module packages too)
KERNEL_PACKAGES = ("nvidia-kernel-dkms", "nvidia-open-kernel-dkms", "nvidia-kernel-open-dkms")
DPKG_INFO = "/var/lib/dpkg/info"
OS_RELEASE = "/etc/os-release"
DEBIAN_KEYRING = "/usr/share/keyrings/debian-archive-keyring.gpg"
SOURCES = "/etc/apt/sources.list.d/kiboto-nvidia.sources"
TOOLKIT_SOURCES = "/etc/apt/sources.list.d/kiboto-nvidia-container-toolkit.sources"
TOOLKIT_KEYRING = "/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg"
TOOLKIT_KEY_URL = "https://nvidia.github.io/libnvidia-container/gpgkey"
TOOLKIT_REPO_URI = "https://nvidia.github.io/libnvidia-container/stable/deb/amd64"
TOOLKIT_KEY_FPR = "C95B321B61E88C1809C4F759DDCAE044F796ECB0"  # gitleaks:allow
TOOLKIT_KEY_MAX_BYTES = 64 * 1024
# removing takes back what turning on added; the firmware stays (other cards' firmware is in it too)
REMOVE = ("nvidia-kernel-dkms", "nvidia-driver")
APT_WAIT = ("-o", "DPkg::Lock::Timeout=600")  # Debian's daily security fixes may be installing just then
_KERNEL = re.compile(r"^[0-9][0-9A-Za-z.+~-]{0,63}$")
_ARMOR_BEGIN = "-----BEGIN PGP PUBLIC KEY BLOCK-----"
_ARMOR_END = "-----END PGP PUBLIC KEY BLOCK-----"
Run = Callable[..., tuple[int, str]]
FetchKey = Callable[[str], bytes]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Rejects HTTP redirects so key fetches never follow cross-host or downgrade redirects."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise ValueError(f"Unexpected redirect ({code}) while fetching NVIDIA signing key.")


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(4096).strip()
    except OSError:
        return ""


def _atomic_write_bytes(path: str, data: bytes, mode: int = 0o644) -> None:
    """Atomically write binary content to `path` with explicit mode via temp file + fsync + replace."""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
        replaced = True
    finally:
        if not replaced:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)


def cards(sys_roots: tuple[str, ...] | None = None) -> list[dict[str, str]]:
    """NVIDIA graphics cards (PCI class 03, vendor 10de) with the kernel driver bound to each, from
    the same sysfs data the hardware inventory reads. The first root that lists PCI devices wins."""
    for base in sys_roots or (HOST_SYS, "/sys"):
        root = os.path.join(base, "bus", "pci", "devices")
        try:
            slots = sorted(os.listdir(root))
        except OSError:
            continue
        found = []
        for slot in slots:
            dev = os.path.join(root, slot)
            if _read(os.path.join(dev, "vendor")).removeprefix("0x").lower() != NVIDIA:
                continue
            if not _read(os.path.join(dev, "class")).removeprefix("0x").startswith("03"):
                continue  # the card's sound part (HDMI audio) and USB-C parts are not graphics
            link = os.path.join(dev, "driver")
            driver = os.path.basename(os.readlink(link)) if os.path.islink(link) else ""
            device = _read(os.path.join(dev, "device")).removeprefix("0x").lower()
            found.append({"slot": slot, "pci_id": f"{NVIDIA}:{device}", "driver": driver})
        return found
    return []


def installed(info: str = DPKG_INFO) -> bool:
    """NVIDIA's kernel module package is installed (dpkg keeps a file list for each package)."""
    return any(os.path.exists(os.path.join(info, f"{p}.list")) for p in KERNEL_PACKAGES)


def toolkit_installed(info: str = DPKG_INFO) -> bool:
    """NVIDIA Container Toolkit package is installed."""
    return os.path.exists(os.path.join(info, f"{TOOLKIT_PACKAGE}.list"))


def codename(path: str = OS_RELEASE) -> str:
    """Debian's release name (trixie on Kiboto OS), for the package source line."""
    for line in _read(path).splitlines():
        key, _, value = line.partition("=")
        if key == "VERSION_CODENAME":
            name = value.strip().strip('"')
            if name.isalnum() and name.islower():
                return name
    return "trixie"


def sources(release: str) -> str:
    """Debian's non-free component only, in a file of its own (the main sources stay as they are)."""
    return (
        f"Types: deb\nURIs: http://deb.debian.org/debian\nSuites: {release} {release}-updates\n"
        f"Components: non-free\nSigned-By: {DEBIAN_KEYRING}\n\n"
        f"Types: deb\nURIs: http://security.debian.org/debian-security\n"
        f"Suites: {release}-security\nComponents: non-free\nSigned-By: {DEBIAN_KEYRING}\n"
    )


def toolkit_sources(keyring_path: str = TOOLKIT_KEYRING) -> str:
    """NVIDIA's signed Debian repository for the NVIDIA Container Toolkit."""
    return f"Types: deb\nURIs: {TOOLKIT_REPO_URI}\nSuites: /\nSigned-By: {keyring_path}\n"


def _parse_openpgp_packets(raw: bytes) -> list[tuple[int, bytes]]:
    """Walk every OpenPGP packet to exact EOF, rejecting indeterminate/partial lengths and truncation."""
    packets: list[tuple[int, bytes]] = []
    pos = 0
    total = len(raw)
    while pos < total:
        header = raw[pos]
        if (header & 0x80) == 0:
            raise ValueError("Invalid OpenPGP packet header bit.")
        if (header & 0x40) == 0:  # old-format packet
            tag = (header >> 2) & 0x0F
            len_type = header & 0x03
            if len_type == 0:
                if pos + 2 > total:
                    raise ValueError("Truncated OpenPGP packet length.")
                plen, hlen = raw[pos + 1], 2
            elif len_type == 1:
                if pos + 3 > total:
                    raise ValueError("Truncated OpenPGP packet length.")
                plen, hlen = int.from_bytes(raw[pos + 1 : pos + 3], "big"), 3
            elif len_type == 2:
                if pos + 5 > total:
                    raise ValueError("Truncated OpenPGP packet length.")
                plen, hlen = int.from_bytes(raw[pos + 1 : pos + 5], "big"), 5
            else:
                raise ValueError("Indeterminate OpenPGP packet length is not allowed.")
        else:  # new-format packet
            tag = header & 0x3F
            if pos + 2 > total:
                raise ValueError("Truncated OpenPGP packet length.")
            b1 = raw[pos + 1]
            if b1 < 192:
                plen, hlen = b1, 2
            elif b1 < 224:
                if pos + 3 > total:
                    raise ValueError("Truncated OpenPGP packet length.")
                plen, hlen = ((b1 - 192) << 8) + raw[pos + 2] + 192, 3
            elif b1 == 255:
                if pos + 6 > total:
                    raise ValueError("Truncated OpenPGP packet length.")
                plen, hlen = int.from_bytes(raw[pos + 2 : pos + 6], "big"), 6
            else:
                raise ValueError("Partial OpenPGP packet length is not allowed.")
        end = pos + hlen + plen
        if end > total:
            raise ValueError("Truncated OpenPGP packet body.")
        packets.append((tag, raw[pos + hlen : end]))
        pos = end
    return packets


def _dearmor_and_verify_key(armored: bytes, expected_fpr: str | None = None) -> bytes:
    """Dearmor a single ASCII-armored OpenPGP public key and verify it contains exactly one
    primary public key (Tag 6) matching the pinned OpenPGP v4 fingerprint."""
    text = armored.decode("ascii", errors="strict")
    if text.count(_ARMOR_BEGIN) != 1 or text.count(_ARMOR_END) != 1:
        raise ValueError("NVIDIA signing key must contain exactly one OpenPGP armor block.")
    lines: list[str] = []
    state = "before"
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if state == "before":
            if line == _ARMOR_BEGIN:
                state = "headers"
            elif line:
                raise ValueError("Unexpected text before OpenPGP armor block.")
        elif state == "headers":
            if not line:
                state = "body"
            elif ":" not in line:
                # Some ASCII-armored blocks omit the blank line when no headers exist
                state = "body"
                if not line.startswith("="):
                    lines.append(line)
        elif state == "body":
            if line == _ARMOR_END:
                state = "after"
            elif not line or line.startswith("="):
                continue
            else:
                lines.append(line)
        elif line:
            raise ValueError("Unexpected trailing data after OpenPGP armor block.")
    if state != "after" or not lines:
        raise ValueError("NVIDIA signing key block is empty or malformed.")
    raw = base64.b64decode("".join(lines), validate=True)
    packets = _parse_openpgp_packets(raw)
    if not packets or packets[0][0] != 6:
        raise ValueError("NVIDIA signing key must start with a Tag 6 public-key packet.")
    pub_packets = [body for tag, body in packets if tag == 6]
    if len(pub_packets) != 1:
        raise ValueError("NVIDIA signing keyring must contain exactly one public key.")
    body = pub_packets[0]
    plen = len(body)
    if plen < 6 or plen > 0xFFFF or body[0] != 4:
        raise ValueError("NVIDIA signing key is not a valid OpenPGP v4 primary key.")
    fpr = hashlib.sha1(b"\x99" + plen.to_bytes(2, "big") + body).hexdigest().upper()  # noqa: S324 (OpenPGP v4 spec)
    want = (TOOLKIT_KEY_FPR if expected_fpr is None else expected_fpr).upper()
    if fpr != want:
        raise ValueError(f"NVIDIA signing key fingerprint mismatch: got {fpr}.")
    return raw


def _fetch_toolkit_key(url: str = TOOLKIT_KEY_URL) -> bytes:
    """Fetch NVIDIA's Container Toolkit signing key over HTTPS without following redirects."""
    if url != TOOLKIT_KEY_URL:
        raise ValueError("Unexpected NVIDIA signing key URL.")
    req = urllib.request.Request(url, headers={"User-Agent": "Kiboto"})
    opener = urllib.request.build_opener(_NoRedirect())
    with opener.open(req, timeout=30) as resp:  # noqa: S310 (fixed HTTPS URL, redirects disabled)
        if getattr(resp, "status", 200) != 200 or resp.geturl() != TOOLKIT_KEY_URL:
            raise ValueError("Unexpected response while fetching NVIDIA signing key.")
        data = resp.read(TOOLKIT_KEY_MAX_BYTES + 1)
    if len(data) > TOOLKIT_KEY_MAX_BYTES:
        raise ValueError("NVIDIA signing key response exceeded size limit.")
    return data


def _install_toolkit_repo(
    toolkit_sources_path: str,
    keyring_path: str,
    fetch_key: FetchKey | None = None,
) -> str:
    """Download, verify and atomically install NVIDIA's Container Toolkit keyring and source file."""
    try:
        armored = (fetch_key or _fetch_toolkit_key)(TOOLKIT_KEY_URL)
        raw_key = _dearmor_and_verify_key(armored)
    except (OSError, ValueError) as exc:
        return f"NVIDIA Container Toolkit signing key could not be verified: {exc}"
    _atomic_write_bytes(keyring_path, raw_key, mode=0o644)
    atomic_write_text(toolkit_sources_path, toolkit_sources(keyring_path), mode=0o644)
    return ""


def _configure_docker_runtime(do: Run) -> str:
    """Register the NVIDIA container runtime with Docker and reload Docker if running."""
    code, said = do(["nvidia-ctk", "runtime", "configure", "--runtime=docker"], timeout=60)
    if code != 0:
        return said.splitlines()[-1][:300] if said else "nvidia-ctk runtime configure failed"
    if do(["systemctl", "is-active", "--quiet", "docker"], timeout=20)[0] == 0:
        rc, rsaid = do(["systemctl", "restart", "docker"], timeout=120)
        if rc != 0:
            return rsaid.splitlines()[-1][:300] if rsaid else "docker restart failed"
    return ""


def _ensure_secure_boot_mok(do: Run) -> str:
    """Ensure this machine's DKMS MOK signing key exists and is queued for Secure Boot enrollment.

    Works independently of ZFS: if ZFS was never installed (deferred ZFS on fresh Kiboto OS),
    generates `/var/lib/dkms/mok.pub` and queues it with `mokutil` so the signed NVIDIA kernel
    module loads after the user confirms the blue MOK screen at the next restart.
    """
    from backend.services import secure_boot

    if not secure_boot.on():
        return ""
    if not os.path.exists(secure_boot.KEY):
        do(["dkms", "generate_mok"], timeout=120)
    if not os.path.exists(secure_boot.KEY):
        return "Secure Boot is on, and no signing key could be created (dkms generate_mok)."
    _code, said = do(["mokutil", "--test-key", secure_boot.KEY], timeout=30)
    if "already enrolled" in said:
        return ""
    asked = "enrollment request" in said
    if secure_boot.waiting() and (asked or secure_boot.queue_again(do)):
        return ""
    if asked:
        do(["mokutil", "--revoke-import"], timeout=30)
    if not secure_boot.start_enrolling(do):
        return "Secure Boot is on, and the signing key could not be queued for the firmware (mokutil)."
    return ""


def commands(release: str) -> list[str]:
    """What an administrator runs at the machine's command line (SSH) to install the driver and toolkit."""
    stanza = sources(release).replace("\n", "\\n")
    tk_stanza = toolkit_sources().replace("\n", "\\n")
    install_pkgs = " ".join((HEADERS, *PACKAGES, TOOLKIT_PACKAGE))
    return [
        f"printf '{stanza}' | sudo tee {SOURCES}",
        f"curl -fsSL {TOOLKIT_KEY_URL} | sudo gpg --dearmor -o {TOOLKIT_KEYRING}",
        f"printf '{tk_stanza}' | sudo tee {TOOLKIT_SOURCES}",
        "sudo apt-get update",
        f"sudo apt-get install -y {install_pkgs}",
        "sudo nvidia-ctk runtime configure --runtime=docker",
        "sudo systemctl restart docker",
    ]


def _run(cmd: list[str], timeout: float = 60) -> tuple[int, str]:
    from backend.services import host_set

    return host_set.run(cmd, timeout=timeout)


def _result_file() -> str:
    return os.path.join(DATA_DIR, "nvidia_driver_result.json")


def busy(do: Run | None = None) -> bool:
    return (do or _run)(["systemctl", "is-active", "--quiet", UNIT])[0] == 0


def start(on: bool, do: Run | None = None) -> bool:
    """Installs (on) or removes NVIDIA's driver in a unit of its own. False when one already runs.
    Through the host door where it runs (ADR 0006): the door's `packages.nvidia` takes only on/off."""
    if do is None:
        from backend import door

        return bool(door.via(DOOR_OP, _start_here, on=bool(on)))
    return _start_here(bool(on), do)


def _start_here(on: bool, do: Run | None = None) -> bool:
    do = do or _run
    if not isinstance(on, bool):
        raise ValueError("on must be true or false")
    if not runtime.managed_host():
        raise ValueError("Graphics drivers belong to the system Kiboto runs on.")
    from backend.services import package_work

    package_work.refuse_while_updating()  # one at a time with a Kiboto update (ValueError, said)
    from backend.services.boot_environments import FROM_COPY_SAID, running_from_copy

    if running_from_copy():  # installed into the copy, it is gone at the next start (OS10-OS-4)
        raise ValueError(FROM_COPY_SAID[0])
    if on and not cards():
        raise ValueError("No NVIDIA graphics card was found.")
    if busy(do):
        return False
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    code, said = do(
        [
            *["systemd-run", "--unit", UNIT, "--collect", "--quiet"],
            f"--working-directory={here}",
            f"--setenv=DATA_DIR={DATA_DIR}",
            *[sys.executable, "-m", "backend.services.nvidia_driver", "install" if on else "remove"],
        ],
        timeout=30,
    )
    if code != 0:
        logger.warning("[NVIDIA] The driver's unit could not be started: %s", said)
    return code == 0


def _kernel_headers() -> list[str]:
    """Kernel headers packages needed so DKMS builds the module even when ZFS was never installed."""
    kernel = os.uname().release
    if _KERNEL.match(kernel):
        return [f"linux-headers-{kernel}", HEADERS]
    return [HEADERS]


def apply(
    on: bool,
    do: Run | None = None,
    sources_path: str = SOURCES,
    os_release: str = OS_RELEASE,
    *,
    toolkit_sources_path: str = TOOLKIT_SOURCES,
    keyring_path: str = TOOLKIT_KEYRING,
    dpkg_info: str = DPKG_INFO,
    fetch_key: FetchKey | None = None,
) -> dict[str, Any]:
    """The unit's work, as root: Debian's non-free component + NVIDIA Container Toolkit repo and
    packages + Docker runtime configuration + Secure Boot MOK enrollment (on), or REMOVE and clean
    up the added apt sources (off). The result is kept for the page."""
    do = do or _run
    result: dict[str, Any] = {"at": time.time(), "action": "install" if on else "remove", "result": "done", "error": ""}
    if on:
        # Verify and stage NVIDIA Container Toolkit repo before writing Debian non-free source so a
        # key verification or network failure leaves no orphaned apt source file behind.
        err = _install_toolkit_repo(toolkit_sources_path, keyring_path, fetch_key=fetch_key)
        if err:
            result.update(result="failed", error=err[:300])
        else:
            atomic_write_text(sources_path, sources(codename(os_release)), mode=0o644)
            do(["apt-get", "update", "-qq"], timeout=600)
            headers = _kernel_headers()
            install_list = [*headers, *PACKAGES, TOOLKIT_PACKAGE]
            code, said = do(["apt-get", "install", "-y", "-qq", *APT_WAIT, *install_list], timeout=3600)
            if code != 0 and len(headers) == 2:
                fallback_list = [HEADERS, *PACKAGES, TOOLKIT_PACKAGE]
                code, said = do(["apt-get", "install", "-y", "-qq", *APT_WAIT, *fallback_list], timeout=3600)
            if code != 0:
                result.update(result="failed", error=said.splitlines()[-1][:300] if said else "apt-get failed")
            else:
                cfg_err = _configure_docker_runtime(do)
                if cfg_err:
                    result.update(result="failed", error=cfg_err[:300])
                else:
                    mok_err = _ensure_secure_boot_mok(do)
                    if mok_err:
                        result.update(result="failed", error=mok_err[:300])
    else:
        to_remove: list[str] = list(REMOVE)
        if toolkit_installed(dpkg_info):
            to_remove.append(TOOLKIT_PACKAGE)
        code, said = do(["apt-get", "remove", "-y", "-qq", *APT_WAIT, *to_remove], timeout=1800)
        if code == 0:
            for path in (sources_path, toolkit_sources_path, keyring_path):
                with contextlib.suppress(FileNotFoundError):  # turned off before it was ever on
                    os.remove(path)
            do(["apt-get", "update", "-qq"], timeout=600)
        else:
            result.update(result="failed", error=said.splitlines()[-1][:300] if said else "apt-get failed")
    atomic_write_json(_result_file(), result)
    from backend.services.debian_updates import for_kiboto

    for_kiboto(_result_file())  # written as root in its unit: Kiboto's user reads it for the page
    logger.info("[NVIDIA] %s: %s %s", result["action"], result["result"], result["error"])
    return result


def last() -> dict[str, Any]:
    """What the last install or removal ended with ({} before the first)."""
    got = read_json(_result_file(), {})
    return got if isinstance(got, dict) else {}


def main(argv: list[str]) -> int:
    if argv[1:2] not in (["install"], ["remove"]):
        return 2
    return 0 if apply(argv[1] == "install")["result"] == "done" else 1


def status(
    sys_roots: tuple[str, ...] | None = None,
    info: str = DPKG_INFO,
    os_release: str = OS_RELEASE,
    do: Run | None = None,
) -> dict[str, Any]:
    """What the Graphics page shows. `in_use`: a card runs on NVIDIA's driver now; `restart`:
    installed but the machine has not started on it yet; `busy`: the unit installs or removes it."""
    found = cards(sys_roots)
    managed = runtime.managed_host()
    out: dict[str, Any] = {"managed": managed, "cards": found, "docs": DOCS}
    if not managed:
        return out  # Kiboto Companion: the host installs drivers
    from backend.services import secure_boot

    in_use = any(c["driver"] == "nvidia" for c in found)
    have = installed(info)
    running = bool(found) and busy(do)
    done = last()
    out.update(
        {
            "installed": have,
            "in_use": in_use,
            "restart": have and bool(found) and not in_use,
            "busy": running,
            # the last try's error while it still stands (installed by hand since: no longer)
            "failed": str(done.get("error") or "")
            if done.get("result") == "failed" and (done.get("action") == "install") != have
            else "",
            "secure_boot": secure_boot.status(),
            "can_switch": bool(found) and not running,
            "commands": commands(codename(os_release)),
        }
    )
    return out


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
