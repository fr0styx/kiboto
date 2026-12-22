"""Friends' Kiboto F4 (ADR 0028): the restic REST servers that keep friends' backups on this box.

One server per friend's box that may keep its backups here, a container from the official
restic/rest-server image pinned by digest in this release (the image the ADR names; the catalog's
Backup target app runs the same program), made only when this box gives that friend space:

- `--append-only --private-repos`: the friend's box adds versions and never deletes any; only its own
  account, whose password Kiboto made, opens. `--max-size` is the space given, so a full account
  refuses more even where the pool keeps no folder limits.
- Its data is the friend's own folder on a pool, `<pool>/kiboto-friend-<8 hex>` (a dataset or
  subvolume where the pool makes them, so it has its own limit and snapshots); the password file is
  in a folder of its own in Kiboto's data (`federation/backup-keys/<8 hex>`), never in that folder,
  written by Kiboto itself (never through a link, readable by Kiboto's group alone) and mounted read
  only. The server runs as root without any capability, in Kiboto's group, so it reads that file on
  Kiboto OS too, where Kiboto runs without root. Its Docker proxy lets that one mount of Kiboto's
  data through for exactly this server (docker_proxy._kiboto_fed_backup); writing files into a
  container stays refused there (SEC-25).
- No published port and no route out: it is on Kiboto's own network kiboto-fedbk, and only the
  federation listener reaches it (fed_backup_proxy forwards /fed/v1/backup/<account>/...). Every
  capability dropped, read-only root, no new privileges, 128 MiB.
- The tidy window (decision 4) is a second server for the same account, without `--append-only`,
  that runs at most two hours.

Copying a first backup in from a disk (seeding) and out to a disk after unpairing is one short-lived
container of the same image with the two folders mounted, no network."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import secrets
import time
import urllib.parse
from typing import Any

from backend import docker_proxy, product, runtime
from backend.config import DATA_DIR, logger
from backend.services import dir_fds, docker_range
from backend.services.peer_link import LinkError

VERSION = "0.15.0"
# The 0.15.0 image index (amd64, arm64, arm/v6, arm/v7, 386, ppc64le) as Docker Hub serves it: the
# registry's Docker-Content-Digest of the tag 0.15.0, checked on 21 Dec 2026 against the sha256 of the
# index itself (amd64 manifest sha256:cc52902e6d55bbb01eeb8f56b5e7f6993c474db825187c85c4e44b6a00ad4beb,
# arm64 sha256:57ae11e3047eaa5192fffc6bda8f80a43549005af170446293d6d209cdc25fc5). This pin is the trust.
# The Docker proxy holds the pin (docker_proxy.FED_BACKUP_IMAGE): it lets this image alone mount a password folder.
IMAGE = docker_proxy.FED_BACKUP_IMAGE
DIGEST = IMAGE.partition("@")[2]
PREFIX = "kiboto-fedbk-"  # each server (and the password volume earlier versions made): kiboto-fedbk-<8 hex>[-tidy]
NETWORK = docker_proxy.FED_BACKUP_NETWORK
BRIDGE = "kbfbk0"
PART = "fed-backup"
LABEL = "Kiboto friend backup space"
PORT = 8000
SECRETS = docker_proxy.FED_BACKUP_SECRETS  # gitleaks:allow (a folder path in the container)
PASSWORD_FILE = "htpasswd"
# one folder per account, <8 hex>
KEYS_DIR = os.path.join(DATA_DIR, docker_proxy.FED_BACKUP_KEYS)  # gitleaks:allow (a folder path)
ELEVATED = {"X-Kiboto-Elevated": "1"}  # the password folder is in Kiboto's data: the proxy judges the whole body
MEMORY = 128 * 1024 * 1024
COPY_MEMORY = 256 * 1024 * 1024
_SHORT = re.compile(r"^[a-f0-9]{8}$")
_USER = re.compile(r"^kbf[a-f0-9]{8}$")
_ips: dict[str, Any] = {"at": 0.0, "by": {}}
IP_KEEP_SECS = 20.0


def name(short: str, tidy: bool = False) -> str:
    if not _SHORT.match(str(short or "")):
        raise ValueError("Not a friend's backup space.")
    return PREFIX + short + ("-tidy" if tidy else "")


def user_of(short: str) -> str:
    """The REST account of one friend's box: kbf and the 8 hex signs."""
    name(short)
    return "kbf" + short


def password_line(user: str, password: str) -> bytes:
    """The password file's line: {SHA} of a random password (rest-server reads SHA1 and bcrypt; the
    password is 32 random bytes, so no list of guesses can reach it)."""
    if not _USER.match(user):
        raise ValueError("Not a friend's backup account.")
    digest = base64.b64encode(hashlib.sha1(password.encode(), usedforsecurity=False).digest()).decode()
    return f"{user}:{{SHA}}{digest}\n".encode()


def _docker(method: str, path: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
    from backend.docker_client import DockerError, docker_request

    try:
        return docker_request(method, path, body=body, headers=headers)
    except (DockerError, RuntimeError):  # RuntimeError: the socket is not there
        raise LinkError("no_docker", "Docker can't be reached on this box.") from None


def _inspect(path: str) -> dict[str, Any]:
    st, info = _docker("GET", path)
    return info if st == 200 and isinstance(info, dict) else {}


def command(quota: int, tidy: bool = False) -> list[str]:
    """The server's command: append-only (not the tidy one), private accounts, the space given."""
    cmd = ["rest-server", "--path", "/data", "--htpasswd-file", f"{SECRETS}/{PASSWORD_FILE}", "--listen", f":{PORT}"]
    cmd += ["--private-repos"] if tidy else ["--append-only", "--private-repos"]
    return cmd + ["--max-size", str(max(int(quota), 1))]


def create_body(short: str, folder: str, quota: int, tidy: bool = False) -> dict[str, Any]:
    """One server, exactly as it is asked of Docker: no password in it, only its file's place. Root
    without capabilities in Kiboto's group: it writes the friend's folder and reads the password file."""
    return {
        "Image": IMAGE,
        "Cmd": command(quota, tidy),
        "User": f"0:{os.getegid()}",
        "Labels": {
            **product.managed_labels(),
            "app.name": LABEL,
            "kiboto.part": PART,
            "kiboto.fed.backup": short,
            "kiboto.fed.tidy": "1" if tidy else "0",
        },
        "HostConfig": {
            "NetworkMode": NETWORK,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges:true"],
            "ReadonlyRootfs": True,
            "Tmpfs": {"/tmp": "rw,nosuid,nodev,size=8m"},
            "Mounts": [
                {"Type": "bind", "Source": folder, "Target": "/data"},
                {"Type": "bind", "Source": keys_on_host(short), "Target": SECRETS, "ReadOnly": True},
            ],
            "RestartPolicy": {"Name": "no" if tidy else "unless-stopped"},
            "Memory": MEMORY,
            "PidsLimit": 64,
        },
    }


def _me() -> dict[str, Any]:
    for ref in runtime.own_container_refs():
        found = _inspect(f"/containers/{urllib.parse.quote(ref)}/json")
        if found:
            return found
    return {}


def join_network() -> None:
    """Kiboto's own network for the servers, made when missing, with Kiboto on it when Kiboto runs in
    a container (the Companion app); on Kiboto OS this machine reaches the bridge itself."""
    from backend import docker_client

    st, _ = _docker("GET", f"/networks/{NETWORK}")
    if st == 404:
        body = {
            "Name": NETWORK,
            "Driver": "bridge",
            "Labels": {**product.managed_labels(), "kiboto.part": PART},
            "Options": {"com.docker.network.bridge.name": BRIDGE},
        }
        st, _ = _docker("POST", "/networks/create", docker_range.with_range(body, docker_client.request))
        if st not in (200, 201, 409):
            raise LinkError("backup_server", "The backup space's own network could not be made.")
    if runtime.in_container():
        me = _me()
        if not me:
            raise LinkError("backup_server", "Kiboto can't find its own container to reach the backup space.")
        if NETWORK not in ((me.get("NetworkSettings") or {}).get("Networks") or {}):
            st, _ = _docker("POST", f"/networks/{NETWORK}/connect", {"Container": me.get("Id")})
            if st != 200:
                raise LinkError("backup_server", "Kiboto could not join the backup space's network.")


def _pull() -> None:
    from backend.services.container_mutator import pull_container_image

    st, _ = _docker("GET", f"/images/{IMAGE}/json")
    if st == 200:
        return
    try:
        pull_container_image(IMAGE, timeout=300.0)
    except RuntimeError as e:
        logger.warning("[Federation] backup server image pull: %s", e)
    st, _ = _docker("GET", f"/images/{IMAGE}/json")
    if st != 200:
        raise LinkError("backup_server", "The backup server's image could not be downloaded from Docker Hub.")


def keys_folder(short: str) -> str:
    """The account's password folder in Kiboto's data, as Kiboto sees it."""
    name(short)
    return os.path.join(KEYS_DIR, short)


def keys_on_host(short: str) -> str:
    """The same folder as Docker sees it: the same path where Kiboto is the machine's own program;
    through Kiboto's own mounts where it runs in a container (the Companion app)."""
    folder = keys_folder(short)
    if not runtime.in_container():
        return folder
    from backend.services.iscsi_target import host_path

    found = host_path(_me(), folder)
    if not found:
        raise LinkError("backup_server", "Kiboto can't tell where its data folder is on this machine.")
    return found


def _keys_fd(short: str) -> int:
    """The account's password folder, opened without following a link on the way (made when missing:
    the folder of them all for Kiboto alone, the account's for Kiboto's group to read)."""
    keys = keys_folder(short)
    os.makedirs(os.path.dirname(KEYS_DIR), mode=0o700, exist_ok=True)  # data/federation, as fed_backup makes it
    every = dir_fds.open_dir_nofollow(os.path.dirname(KEYS_DIR), os.path.basename(KEYS_DIR), create=True)
    try:
        os.fchmod(every, 0o700)
        fd = dir_fds.open_dir_nofollow(every, os.path.basename(keys), create=True)
    finally:
        os.close(every)
    os.fchmod(fd, 0o750)
    return fd


def _read_at(dfd: int, fname: str) -> bytes | None:
    try:
        fd = os.open(fname, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dfd)
    except OSError:
        return None
    try:
        return os.read(fd, 4096)
    finally:
        os.close(fd)


def write_password(short: str, user: str, password: str) -> None:
    """The password file (a hash of the password) into the account's folder: written to a new file
    that is then put in place, never through a link, readable by Kiboto's group alone (0640)."""
    data = password_line(user, password)
    try:
        dfd = _keys_fd(short)
    except OSError as e:
        raise LinkError("backup_server", "The backup space's password could not be written.") from e
    part = f".{PASSWORD_FILE}.{secrets.token_hex(6)}"
    try:
        if _read_at(dfd, PASSWORD_FILE) == data:
            return
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o640, dir_fd=dfd)
        try:
            os.fchmod(fd, 0o640)
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(part, PASSWORD_FILE, src_dir_fd=dfd, dst_dir_fd=dfd)
    except OSError as e:
        with contextlib.suppress(OSError):
            os.unlink(part, dir_fd=dfd)
        raise LinkError("backup_server", "The backup space's password could not be written.") from e
    finally:
        os.close(dfd)


def has_password(short: str) -> bool:
    try:
        dfd = dir_fds.open_dir_nofollow(KEYS_DIR, os.path.basename(keys_folder(short)))
    except OSError:
        return False
    try:
        return bool(_read_at(dfd, PASSWORD_FILE))
    finally:
        os.close(dfd)


def forget_password(short: str) -> None:
    """The account's password folder goes (its space was deleted). Never raises for what is gone."""
    keys = keys_folder(short)
    with contextlib.suppress(OSError):
        every = dir_fds.open_dir_nofollow(KEYS_DIR, "")
        try:
            dir_fds.unlink_in_dirfd(every, os.path.basename(keys))
        finally:
            os.close(every)


def _mounted_keys(info: dict[str, Any]) -> str:
    """Where a made server reads its password from ("" for a volume, as earlier versions made them)."""
    for m in info.get("Mounts") or []:
        if isinstance(m, dict) and m.get("Destination") == SECRETS and m.get("Type") == "bind":
            return str(m.get("Source") or "")
    return ""


def servers() -> list[dict[str, Any]]:
    """The servers on this box: {short, tidy, running, ip, cmd}."""
    query = urllib.parse.quote(json.dumps({"label": [f"kiboto.part={PART}"]}))
    st, rows = _docker("GET", f"/containers/json?all=1&filters={query}")
    out = []
    for row in rows if st == 200 and isinstance(rows, list) else []:
        labels = row.get("Labels") or {}
        short = str(labels.get("kiboto.fed.backup") or "")
        if not _SHORT.match(short):
            continue
        nets = (row.get("NetworkSettings") or {}).get("Networks") or {}
        out.append(
            {
                "short": short,
                "tidy": labels.get("kiboto.fed.tidy") == "1",
                "running": row.get("State") == "running",
                "ip": str((nets.get(NETWORK) or {}).get("IPAddress") or ""),
            }
        )
    return out


def _found(short: str, tidy: bool) -> dict[str, Any]:
    return next((s for s in servers() if s["short"] == short and s["tidy"] == tidy), {})


def ensure(short: str, folder: str, quota: int, password: str = "", tidy: bool = False) -> None:
    """That server running with this space (made anew when its command or its password folder changed,
    e.g. a new size, or a server an earlier version made with a password volume). The password file is
    written first when the password is given; without one it must be there already."""
    if password:
        write_password(short, user_of(short), password)
    elif not has_password(short):
        raise LinkError("backup_server", "The backup space's password is missing.")
    wanted = create_body(short, folder, quota, tidy)
    found = _found(short, tidy)
    if found:
        info = _inspect(f"/containers/{name(short, tidy)}/json")
        same_keys = _mounted_keys(info) == wanted["HostConfig"]["Mounts"][1]["Source"]
        if (info.get("Config") or {}).get("Cmd") == wanted["Cmd"] and same_keys:
            if not found["running"]:
                _docker("POST", f"/containers/{name(short, tidy)}/start")
            _ips["at"] = 0.0
            return
        _docker("DELETE", f"/containers/{name(short, tidy)}?force=true")
    _pull()
    join_network()
    st, said = _docker("POST", f"/containers/create?name={name(short, tidy)}", wanted, ELEVATED)
    if st != 201:
        why = str(said.get("message") if isinstance(said, dict) else said)[:200]
        raise LinkError("backup_server", f"The backup server could not be made: {why}")
    st, _ = _docker("POST", f"/containers/{name(short, tidy)}/start")
    if st not in (204, 304):
        raise LinkError("backup_server", "The backup server did not start.")
    _ips["at"] = 0.0
    logger.info("[Federation] a friend's backup space runs (%s)", name(short, tidy))


def stop(short: str, tidy: bool = False) -> None:
    with contextlib.suppress(LinkError):
        _docker("POST", f"/containers/{name(short, tidy)}/stop?t=10")
    _ips["at"] = 0.0


def remove(short: str, tidy: bool = False, volume: bool = False) -> None:
    """A server (and with `volume` its password file). Never raises for what is gone."""
    with contextlib.suppress(LinkError):  # Docker away: the hourly look tries again
        _docker("DELETE", f"/containers/{name(short, tidy)}?force=true")
        if volume:
            _docker("DELETE", f"/volumes/{name(short)}")  # where earlier versions kept it
    if volume:
        forget_password(short)
    _ips["at"] = 0.0


def address(short: str, tidy: bool = False) -> str:
    """The running server's address on Kiboto's network ("" when it does not run)."""
    now = time.monotonic()
    if now - float(_ips["at"]) > IP_KEEP_SECS:
        try:
            _ips["by"] = {(s["short"], s["tidy"]): s["ip"] for s in servers() if s["running"]}
        except LinkError:
            _ips["by"] = {}
        _ips["at"] = now
    return str(_ips["by"].get((short, tidy)) or "")


def _exec(short: str, argv: list[str]) -> tuple[int, str]:
    """A command in the friend's server: (its exit code, its output); -1 when Docker did not run it."""
    from backend.docker_client import execute_in_container

    res = execute_in_container(name(short), argv)
    if not res.get("success"):
        return -1, ""
    return int(res.get("exit_code") or 0), str(res.get("output") or "")


def used_bytes(short: str) -> int | None:
    """What the friend's account holds here, read inside its server (du); 0 before its first backup,
    None when the server can't say."""
    account = f"/data/{user_of(short)}"
    code, out = _exec(short, ["du", "-sk", account])
    found = re.match(r"\s*(\d+)", out or "")
    if code == 0 and found:
        return int(found.group(1)) * 1024
    return 0 if _exec(short, ["test", "-d", account])[0] == 1 else None


def has_repository(short: str) -> bool | None:
    """Whether the account holds a backup already (its config file); None when the server can't say."""
    code, _ = _exec(short, ["test", "-e", f"/data/{user_of(short)}/config"])
    return code == 0 if code in (0, 1) else None


def wipe(short: str) -> bool:
    """Deletes the friend's backup in its folder (inside its server). True when it is gone."""
    return _exec(short, ["rm", "-rf", f"/data/{user_of(short)}"])[0] == 0


_INTO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")


def copy_body(source: str, target: str, into: str) -> dict[str, Any]:
    """A short-lived copy: the folder `source` (read only) becomes `target`/`into`, with no network."""
    if not _INTO.match(into or ""):
        raise ValueError("A copy goes into a folder of one name.")
    return {
        "Image": IMAGE,
        "Cmd": ["cp", "-a", "/from", f"/to/{into}"],
        "Labels": {**product.managed_labels(), "app.name": LABEL, "kiboto.part": PART + "-copy"},
        "HostConfig": {
            "NetworkMode": "none",
            "SecurityOpt": ["no-new-privileges:true"],
            "Mounts": [
                {"Type": "bind", "Source": source, "Target": "/from", "ReadOnly": True},
                {"Type": "bind", "Source": target, "Target": "/to"},
            ],
            "Memory": COPY_MEMORY,
            "PidsLimit": 32,
        },
    }


def copy_name(short: str) -> str:
    return f"{name(short)}-copy"


def start_copy(short: str, source: str, target: str, into: str) -> str:
    """Starts a copy (copy_body); its container's name, to follow with copy_state."""
    _pull()
    body = copy_body(source, target, into)
    _docker("DELETE", f"/containers/{copy_name(short)}?force=true")
    st, said = _docker("POST", f"/containers/create?name={copy_name(short)}", body)
    if st != 201:
        why = str(said.get("message") if isinstance(said, dict) else said)[:200]
        raise LinkError("backup_copy", f"The copy could not start: {why}")
    st, _ = _docker("POST", f"/containers/{copy_name(short)}/start")
    if st not in (204, 304):
        _docker("DELETE", f"/containers/{copy_name(short)}?force=true")
        raise LinkError("backup_copy", "The copy could not start.")
    return copy_name(short)


def copy_state(copy: str) -> str:
    """The copy's state: "running", "done" or "failed" (the container is removed once it ended)."""
    state = _inspect(f"/containers/{copy}/json").get("State") or {}
    if state.get("Running"):
        return "running"
    _docker("DELETE", f"/containers/{copy}?force=true")
    return "done" if state.get("Status") == "exited" and int(state.get("ExitCode") or 0) == 0 else "failed"
