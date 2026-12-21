"""Where Kiboto keeps its own Headscale server (the remote access server) and whether it
is on. The firewall reads it too (the `headscale` ports are opened only while the server is on), so
this module imports nothing of the server's own code.

DATA_DIR/headscale (system disk, so it comes back with the settings before any pool):
    state.json   what Kiboto recorded (on or off, the name, the certificate's dates)
    etc/         config.yaml, policy.hujson (and derp.yaml on 0.30), mounted read-only
    tls/         the server's own certificate and key (never the web page's), mounted read-only
    lib/         Headscale's database and its noise and relay keys
    run/         its unix socket
    copy.sealed  the last copy of etc, tls and lib, sealed with the install's key (headscale_copy): the
                 only part of this folder a settings backup carries, with state.json"""

from __future__ import annotations

import os
import re
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, locked_json, read_json

HOME = os.path.join(DATA_DIR, "headscale")
STATE_FILE = os.path.join(HOME, "state.json")
# the server's four folders and their modes: its group (Kiboto's) reads etc and tls, writes lib and run
FOLDERS = {"etc": 0o750, "tls": 0o750, "lib": 0o770, "run": 0o770}
COPY_NAME = "copy.sealed"
IN_BACKUP = ("state.json", COPY_NAME)  # what of this folder a settings backup carries (H5)
RESTORED_MARK = ".restored"  # a settings restore brought a copy back: put in place at the next look


def _defaults() -> dict[str, Any]:
    return {
        "enabled": False,  # off until an administrator turns it on
        "hostname": "",  # the Dynamic DNS name it serves (server_url https://<name>)
        "staging": False,  # Let's Encrypt's test service (a trial; phones do not trust it)
        "cert_not_after": 0.0,
        "cert_issued_at": 0.0,
        "cert_last_try": 0.0,
        "cert_error": "",
        "last_error": "",
        "port_test": {},  # the phone test's last result: {https, stun, at}
        "policy_error": "",  # why Headscale refused the last access rules Kiboto wrote ("" when it took them)
        "policy_at": 0.0,  # when Kiboto last wrote them
        "copy_at": 0.0,  # when the last sealed copy was made (H5)
        "copy_error": "",  # why the last copy could not be made ("" when it was)
        "restore_error": "",  # why a copy a settings restore brought back was not put in place
        "restored_at": 0.0,  # when one was
        "upgrade": {},  # the last pinned upgrade: {from, to, at, error, back}
    }


def state() -> dict[str, Any]:
    data = read_json(STATE_FILE, {})
    return {**_defaults(), **(data if isinstance(data, dict) else {})}


def update(**changes: Any) -> dict[str, Any]:
    """Changes these fields (only known ones) and keeps the rest; returns the new state. Nothing is
    written when nothing changes and there is no file yet: turning off a server that never ran left
    an empty folder of its own behind."""
    with locked_json(STATE_FILE):
        data = read_json(STATE_FILE, {})
        st = {**_defaults(), **(data if isinstance(data, dict) else {})}
        before = dict(st)
        st.update({k: v for k, v in changes.items() if k in st})
        if st == before and not os.path.exists(STATE_FILE):
            return st
        os.makedirs(HOME, mode=0o700, exist_ok=True)  # Kiboto's alone (headscale_server._prepare)
        atomic_write_json(STATE_FILE, {k: st[k] for k in _defaults()})
    return st


def is_on() -> bool:
    """The administrator turned the server on (the firewall opens its ports only then)."""
    return state()["enabled"] is True


def own_url() -> str:
    """https://<name> of the server while it is on ("" when off): the login server the NAS uses on its
    own private network (H3)."""
    st = state()
    name = str(st["hostname"] or "").strip().lower()
    return f"https://{name}" if st["enabled"] is True and name else ""


def is_own(login_server: str) -> bool:
    """The NAS signs in to this server of its own (not Tailscale's, not another Headscale)."""
    own = own_url()
    return bool(own) and (login_server or "").strip().rstrip("/").lower() == own


def own_domain() -> str:
    """The private network's MagicDNS domain (<nas name>.internal, as headscale_config writes it) while
    the server is on, else ""."""
    if not is_on():
        return ""
    from backend.services import nas_name

    try:
        name = str(nas_name.config().get("name") or "").strip().lower()
    except (OSError, ValueError):
        return ""
    return f"{name}.internal" if re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", name) else ""
