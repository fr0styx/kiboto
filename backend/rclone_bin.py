"""Kiboto's own rclone (SFTP-1).

Kiboto ships one rclone version from rclone's own releases, pinned and checked against the makers'
signed checksums when the image is built (packaging/rclone/fetch.sh), and kept beside its code in
packaging/bin. Every rclone Kiboto starts is that one: the container's, a machine of its own's
(an update and the install script copy packaging/ with the code), the host door's and the SFTP
helper's. Debian's /usr/bin/rclone is not used; a checkout without the program (a developer's)
uses the rclone on PATH.

SFTP needs rclone 1.75.0 or newer. Before it, rclone's auth proxy cached the backend for a user
name only: after one good sign-in it answered every later password for that name from its cache
for 5 minutes, refusing wrong ones itself, so the guesses never reached Kiboto's lockout. rclone
1.75.0's changelog: "serve: Fix auth proxy using stale config parameters when making a backend" (the
cache key is the user plus a hash of the password or public key, so a different password misses the
cache and is asked of the proxy); 1.75.1 adds the client address to the key and 1.76.0 the kind of
credential, and asks the proxy again after 5 minutes ("serve: Make auth proxy revocation take effect
within 5 minutes")."""

import os
import re
import shutil
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OWN = os.path.join(ROOT, "packaging", "bin", "rclone")
SFTP_MINIMUM = (1, 75, 0)
_VERSION = re.compile(r"^rclone v(\d+)\.(\d+)\.(\d+)")


def path() -> str:
    """The rclone Kiboto starts: its own, else the one on PATH (a checkout without it)."""
    if os.path.isfile(OWN) and os.access(OWN, os.X_OK):
        return OWN
    return shutil.which("rclone") or "rclone"


def version(binary: str = "") -> tuple[int, int, int] | None:
    """What the program says it is (`rclone version`), or None when it can't be run or read."""
    try:
        res = subprocess.run([binary or path(), "version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    m = _VERSION.match((res.stdout or "").strip())
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m and res.returncode == 0 else None


def why_not_for_sftp(binary: str = "") -> str:
    """Why SFTP must not start with this rclone, or "" when it may: an older one answers wrong
    passwords from its cache without asking Kiboto, so they would not count towards the lockout."""
    found = version(binary)
    if found is None:
        return "rclone could not be run, so SFTP stays off"
    if found < SFTP_MINIMUM:
        have = ".".join(map(str, found))
        need = ".".join(map(str, SFTP_MINIMUM))
        return f"rclone {have} is too old for SFTP (it needs {need} or newer, which Kiboto's image brings), so SFTP stays off"
    return ""
