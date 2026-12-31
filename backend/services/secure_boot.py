"""Secure Boot on Kiboto OS.

ZFS is built on the machine and signed with the machine's own DKMS key. With Secure Boot on, the
installer queues that key for the firmware under a one-time code (packaging/install.sh,
secure_boot_key); at the next start the firmware's key manager asks the person at the screen to
enroll it. Until then ZFS cannot load and the pools wait.

`settle()` runs as root at every start (kiboto-pools.service): once the firmware knows the key it
removes the code and the note on the console, and loads ZFS so the pools come back in the same start.
`status()` tells the page where things stand, without reading the code (root's only).
"""

import glob
import os
import re
from collections.abc import Callable

CODE = "/etc/kiboto/secure-boot-code"
HASH = "/etc/kiboto/secure-boot.hash"
ISSUE = "/etc/issue.d/kiboto-secure-boot.issue"
KEY = "/var/lib/dkms/mok.pub"
EFIVARS = "/sys/firmware/efi/efivars"
Run = Callable[[list[str]], tuple[int, str]]


def on(efivars: str | None = None) -> bool:
    """The firmware's own switch: the SecureBoot variable's last byte is 1 when it is on."""
    for path in glob.glob(os.path.join(efivars or EFIVARS, "SecureBoot-*")):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            continue
        return bool(data) and data[-1] == 1
    return False


def waiting() -> bool:
    """The key is queued and the step at the screen is not done yet."""
    return os.path.exists(CODE)


def status() -> str:
    """'waiting' (one step left at the screen), 'on', or 'off'. A code left from a time Secure Boot
    was on does not make it "waiting" once it was turned off (A12)."""
    sb = on()
    if waiting() and sb:
        return "waiting"
    return "on" if sb else "off"


def settle(run: Run) -> bool:
    """As root at start: once the firmware knows the key, the code and the console note go, and ZFS
    loads for the pools that come back next. True when that happened in this start. `run` is the
    boot unit's own way to run a command (pools_at_boot), so this module starts no program itself."""
    if not waiting():
        if on() and os.path.exists(KEY):
            start_enrolling(run)  # turned on after the install: nothing asked for the key (A6)
        return False
    code, said = run(["mokutil", "--test-key", KEY])
    if "already enrolled" not in said:
        if on():
            queue_again(run)  # a screen that was missed: shown again at the next start
        else:
            # Secure Boot turned off instead: ZFS loads without the key, and the code stays, for the
            # day Secure Boot is turned on again (status() says "off" meanwhile)
            run(["modprobe", "zfs"])
        return False
    for path in (CODE, ISSUE):
        if os.path.lexists(path):
            os.remove(path)
    run(["modprobe", "zfs"])
    print("Secure Boot: the firmware knows this machine's key; ZFS loads", flush=True)
    return True


ISSUE_TEXT = """
  Kiboto: one step left for Secure Boot, at this screen.
  Restart this machine. When a blue screen asks to "Perform MOK management",
  press a key, choose "Enroll MOK", then "Continue", then "Yes", type {code}
  and choose "Reboot". Signed kernel modules (such as ZFS or graphics drivers) are ready after that.

"""


def start_enrolling(run: Run) -> bool:
    """Secure Boot turned on after the install (a firmware reset to its defaults, a new board): ZFS is
    signed with a key the firmware never learned, so every ZFS pool was missing while the page said
    "on" and nothing asked for the key (A6). As the installer does: a new one-time code, the key
    queued under it, the note on the console; the page then says "waiting". True when queued."""
    import secrets

    _code, said = run(["mokutil", "--test-key", KEY])
    if "already enrolled" in said or "not enrolled" not in said:
        return False  # known to the firmware, or mokutil can't say
    code = f"{secrets.randbelow(10**8):08d}"
    os.makedirs(os.path.dirname(CODE), exist_ok=True)
    fd = os.open(CODE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(code + "\n")
    if not queue_again(run):
        os.remove(CODE)
        return False
    os.makedirs(os.path.dirname(ISSUE), exist_ok=True)
    with open(ISSUE, "w", encoding="utf-8") as f:
        f.write(ISSUE_TEXT.format(code=code))
    print("Secure Boot is on and does not know this machine's key yet: it is asked for at the next start", flush=True)
    return True


def queue_again(run: Run) -> bool:
    """The firmware's key manager forgets a request nobody answered at the screen (missed, skipped or
    timed out), and the page said "waiting" for good (A12). Asked again with the same code, so the
    note on the console stays right. True when it was queued again."""
    _code, pending = run(["mokutil", "--list-new"])
    if "fingerprint" in pending.lower() or "[key 1]" in pending.lower():
        return False  # still queued: the screen comes at the next start
    try:
        with open(CODE, encoding="utf-8") as f:
            code = f.read().strip()
    except OSError:
        return False
    if not re.fullmatch(r"\d{8}", code):
        return False
    rc, said = run(["mokutil", f"--generate-hash={code}"])
    # the boot unit's runner gives stdout and stderr together: only the hash line ($6$...) is kept
    hashed = next((line.strip() for line in said.splitlines() if line.strip().startswith("$")), "")
    if rc != 0 or not hashed:
        return False
    fd = os.open(HASH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(hashed.strip() + "\n")
    try:
        rc, _said = run(["mokutil", "--import", KEY, "--hash-file", HASH])
    finally:
        os.remove(HASH)
    if rc == 0:
        print("Secure Boot: the key is asked for again; the blue screen comes at the next start", flush=True)
    return rc == 0
