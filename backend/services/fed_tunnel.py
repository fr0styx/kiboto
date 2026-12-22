"""Friends' Kiboto across two owners' Headscale servers: the guest's side, the federation tunnel
(ADR 0028 batch F3).

A friend's box on another network is reached through a small Tailscale of its own: a container from
the official tailscale/tailscale image, pinned by digest in this release and made only when an invite
of that kind is taken (the container approved for federation, ADR 0028). One per friend's box (at most
8), named kiboto-fed-<8 hex>. It signs in to the friend's Headscale as the one tagged node the invite's
key allows, and it changes nothing else here: this box's own Tailscale, phones and remote access stay
as they are.

- Userspace networking (TS_USERSPACE): no /dev/net/tun, no capability, no route on this box. Every
  capability dropped, a read-only root, no new privileges, 96 MiB, its state in a volume of its own.
- Its own Docker network, kiboto-fed-<8 hex>, whose bridge is kbfed<8 hex>: the firewall lets that
  bridge reach port 8095 here and nothing else (firewall.fed_tunnel_rules).
- In: `serve` forwards TCP 8095 of its tailnet address to this box's federation listener, and nothing
  else has a program behind it in the container.
- Out: its HTTP proxy, which listens only on its address on its own Docker network (never on its
  tailnet address, so the friend's network cannot use it to reach this home). The link's calls to
  that friend go through it (peer_link.SENDERS), and nothing else of this box does.
- The invite's key and the serve settings are files in a folder of the tunnel's own in Kiboto's data
  (`federation/tunnel-files/<8 hex>`), written by Kiboto itself (never through a link, readable by
  Kiboto's group alone) and mounted read only; never in a command line, an environment, a log or an
  answer. containerboot signs in with `--authkey=file:...` only while signed out (TS_AUTH_ONCE), and
  Kiboto removes the key file as soon as the tunnel is up. The tunnel runs as root without any
  capability, in Kiboto's group, so it reads them on Kiboto OS too, where Kiboto runs without root.
  Its Docker proxy lets that one mount of Kiboto's data through for exactly this tunnel
  (docker_proxy._kiboto_fed_tunnel); writing files into a container stays refused there (SEC-25).

A tunnel goes when the friend is unpaired or blocked, and any tunnel nothing holds goes at the hourly
tidy. Turning Friends' Kiboto off stops the tunnels; turning it on starts them again."""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import secrets
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

from backend import docker_proxy, product, runtime
from backend.config import DATA_DIR, logger
from backend.services import dir_fds, docker_range, fed_pairing, peer_link
from backend.services.peer_link import LinkError

VERSION = "1.106.6"
# The v1.106.6 image index (amd64, arm64, arm/v7, 386) as Docker Hub serves it: the registry's
# Docker-Content-Digest of the tag v1.106.6, checked on 21 Dec 2026 against the sha256 of the index
# itself (amd64 manifest sha256:320b8f8a9adcec597b44350b2e7eac78a7d0736b58853c49b9ec1d0da2c4a68b, arm64
# sha256:2f408510995a9f71d7ba98bd30411a9b2969d8d7126c8d5a7d90821114ab65ab). This pin is the trust.
# The Docker proxy holds the pin (docker_proxy.FED_TUNNEL_IMAGE): it lets this image alone mount a tunnel's folder.
IMAGE = docker_proxy.FED_TUNNEL_IMAGE
DIGEST = IMAGE.partition("@")[2]
PREFIX = "kiboto-fed-"  # the container, its network and its volume
BRIDGE = "kbfed"  # the network's bridge, kbfed<8 hex> (15 signs at most, as Linux allows)
PART = "fed-tunnel"
LABEL = "Kiboto friend tunnel"
STATE = "/var/lib/tailscale"
SOCKET = "/tmp/tailscaled.sock"
FILES = docker_proxy.FED_TUNNEL_MOUNT  # the tunnel's own folder of files, read only, in the container
KEY_FILE = ".kiboto-key"
SERVE_FILE = "kiboto-serve.json"
# one folder per tunnel, <8 hex>
FILES_DIR = os.path.join(DATA_DIR, docker_proxy.FED_TUNNEL_FILES)
ELEVATED = {"X-Kiboto-Elevated": "1"}  # its folder is in Kiboto's data: the proxy judges the whole body
PROXY_PORT = 1055
MEMORY = 96 * 1024 * 1024
GRACE_SECS = 900  # a tunnel nothing holds yet (an invite being taken) is kept this long
UP_SECS = 30
ADDRESS_KEEP_SECS = 30.0
_SHORT = re.compile(r"^[a-f0-9]{8}$")
# the proxy listens on the container's own address on its Docker network, never on all of them: in
# userspace networking a connection to the tailnet address reaches whatever listens on any address
BOOT = (
    'a="$(hostname -i 2>/dev/null | tr " " "\\n" | grep -m1 -E "^[0-9]+([.][0-9]+){3}$")"; '
    '[ -n "$a" ] || { echo "kiboto: the tunnel has no address on its own network" >&2; exit 1; }; '
    f'export TS_OUTBOUND_HTTP_PROXY_LISTEN="$a:{PROXY_PORT}"; exec /usr/local/bin/containerboot'
)
_addresses: dict[str, Any] = {"at": 0.0, "ips": frozenset()}


def name(short: str) -> str:
    if not _SHORT.match(str(short or "")):
        raise ValueError("Not a friend's tunnel.")
    return PREFIX + short


def _docker(method: str, path: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
    from backend.docker_client import DockerError, docker_request

    try:
        return docker_request(method, path, body=body, headers=headers)
    except (DockerError, RuntimeError):  # RuntimeError: the socket is not there
        raise LinkError("no_docker", "Docker can't be reached on this box.") from None


def _inspect(path: str) -> dict[str, Any]:
    st, info = _docker("GET", path)
    return info if st == 200 and isinstance(info, dict) else {}


def create_body(short: str, login_url: str) -> dict[str, Any]:
    """The tunnel's container, exactly as it is asked of Docker: no key in it, only the key file's path.
    Root without capabilities in Kiboto's group: it writes its state volume and reads its own folder."""
    net = name(short)
    return {
        "Image": IMAGE,
        "Cmd": ["/bin/sh", "-c", BOOT],
        "User": f"0:{os.getegid()}",
        "Env": [
            "TS_USERSPACE=true",
            f"TS_STATE_DIR={STATE}",
            f"TS_SOCKET={SOCKET}",
            "TS_AUTH_ONCE=true",
            f"TS_AUTHKEY=file:{FILES}/{KEY_FILE}",
            f"TS_HOSTNAME=kb-friend-{short}",
            "TS_ACCEPT_DNS=false",
            f"TS_EXTRA_ARGS=--login-server={login_url} --accept-routes=false",
            f"TS_SERVE_CONFIG={FILES}/{SERVE_FILE}",
        ],
        "Labels": {**product.managed_labels(), "app.name": LABEL, "kiboto.part": PART, "kiboto.fed.tunnel": short},
        "HostConfig": {
            "NetworkMode": net,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges:true"],
            "ReadonlyRootfs": True,
            "Tmpfs": {"/tmp": "rw,nosuid,nodev,size=16m"},
            "Mounts": [
                {"Type": "volume", "Source": net, "Target": STATE},
                {"Type": "bind", "Source": files_on_host(short), "Target": FILES, "ReadOnly": True},
            ],
            "RestartPolicy": {"Name": "unless-stopped"},
            "Memory": MEMORY,
            "PidsLimit": 128,
        },
    }


def serve_config(target: str) -> bytes:
    """Tailscale's serve settings: TCP 8095 of the tunnel's tailnet address to this box's listener."""
    port = peer_link.PORT
    return json.dumps({"TCP": {str(port): {"TCPForward": f"{target}:{port}"}}}).encode()


# --- the tunnel's network ----------------------------------------------------------------------------
def _me() -> dict[str, Any]:
    for ref in runtime.own_container_refs():
        found = _inspect(f"/containers/{urllib.parse.quote(ref)}/json")
        if found:
            return found
    return {}


def _network(short: str) -> str:
    """The tunnel's own network, made when missing, with Kiboto on it when Kiboto runs in a container."""
    from backend import docker_client

    net = name(short)
    st, _ = _docker("GET", f"/networks/{net}")
    if st == 404:
        labels = {**product.managed_labels(), "kiboto.part": PART}
        body = {
            "Name": net,
            "Driver": "bridge",
            "Labels": labels,
            "Options": {"com.docker.network.bridge.name": BRIDGE + short},
        }
        st, _ = _docker("POST", "/networks/create", docker_range.with_range(body, docker_client.request))
        if st not in (200, 201, 409):
            raise LinkError("tunnel", "The tunnel's own network could not be made.")
    if runtime.in_container():
        me = _me()
        if not me:
            raise LinkError("tunnel", "Kiboto can't find its own container to reach the tunnel.")
        if net not in ((me.get("NetworkSettings") or {}).get("Networks") or {}):
            st, _ = _docker("POST", f"/networks/{net}/connect", {"Container": me.get("Id")})
            if st != 200:
                raise LinkError("tunnel", "Kiboto could not join the tunnel's network.")
    return net


def target(short: str) -> str:
    """Where the tunnel reaches this box's listener: the network's gateway when Kiboto is the machine's
    own program, Kiboto's own address on that network when it runs in a container."""
    net = name(short)
    if runtime.in_container():
        nets = (_me().get("NetworkSettings") or {}).get("Networks") or {}
        found = str((nets.get(net) or {}).get("IPAddress") or "")
    else:
        conf = (_inspect(f"/networks/{net}").get("IPAM") or {}).get("Config") or []
        found = next((str(c.get("Gateway") or "") for c in conf if "." in str(c.get("Gateway") or "")), "")
    if not found:
        raise LinkError("tunnel", "The tunnel's network has no address for this box.")
    return found


def files_folder(short: str) -> str:
    """The tunnel's own folder of files in Kiboto's data, as Kiboto sees it."""
    return os.path.join(FILES_DIR, name(short)[len(PREFIX) :])


def files_on_host(short: str) -> str:
    """The same folder as Docker sees it: the same path where Kiboto is the machine's own program;
    through Kiboto's own mounts where it runs in a container (the Companion app)."""
    folder = files_folder(short)
    if not runtime.in_container():
        return folder
    from backend.services.iscsi_target import host_path

    found = host_path(_me(), folder)
    if not found:
        raise LinkError("tunnel", "Kiboto can't tell where its data folder is on this machine.")
    return found


def _files_fd(short: str) -> int:
    """The tunnel's folder, opened without following a link on the way (made when missing: the folder
    of them all for Kiboto alone, the tunnel's own for Kiboto's group to read)."""
    own = files_folder(short)
    os.makedirs(os.path.dirname(FILES_DIR), mode=0o700, exist_ok=True)  # data/federation
    every = dir_fds.open_dir_nofollow(os.path.dirname(FILES_DIR), os.path.basename(FILES_DIR), create=True)
    try:
        os.fchmod(every, 0o700)
        fd = dir_fds.open_dir_nofollow(every, os.path.basename(own), create=True)
    finally:
        os.close(every)
    os.fchmod(fd, 0o750)
    return fd


def _same_at(dfd: int, fname: str, data: bytes) -> bool:
    try:
        fd = os.open(fname, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dfd)
    except OSError:
        return False
    try:
        return os.read(fd, len(data) + 1) == data
    finally:
        os.close(fd)


def _put(short: str, files: dict[str, bytes]) -> None:
    """Files into the tunnel's own folder: each written to a new file that is then put in place,
    never through a link, readable by Kiboto's group alone (0640). A file that is the same stays."""
    try:
        dfd = _files_fd(short)
    except OSError as e:
        raise LinkError("tunnel", "The tunnel's settings could not be written.") from e
    try:
        for fname, data in files.items():
            if not _same_at(dfd, fname, data):
                _write_at(dfd, fname, data)
    finally:
        os.close(dfd)


def _write_at(dfd: int, fname: str, data: bytes) -> None:
    part = f".{fname.lstrip('.')}.{secrets.token_hex(6)}"
    try:
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o640, dir_fd=dfd)
        try:
            os.fchmod(fd, 0o640)
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(part, fname, src_dir_fd=dfd, dst_dir_fd=dfd)
    except OSError as e:
        with contextlib.suppress(OSError):
            os.unlink(part, dir_fd=dfd)
        raise LinkError("tunnel", "The tunnel's settings could not be written.") from e


def _drop_key(short: str) -> None:
    """The sign-in key goes from the tunnel's folder (it is up, or it is being removed)."""
    with contextlib.suppress(OSError):
        dfd = dir_fds.open_dir_nofollow(FILES_DIR, os.path.basename(files_folder(short)))
        try:
            dir_fds.unlink_in_dirfd(dfd, KEY_FILE)
        finally:
            os.close(dfd)


def _forget_files(short: str) -> None:
    """The tunnel's folder goes (the tunnel went). Never raises for what is gone."""
    with contextlib.suppress(OSError):
        every = dir_fds.open_dir_nofollow(FILES_DIR, "")
        try:
            dir_fds.unlink_in_dirfd(every, os.path.basename(files_folder(short)))
        finally:
            os.close(every)


def _mounted_files(info: dict[str, Any]) -> str:
    """Where a made tunnel reads its files from ("" for one an earlier version made: in its volume)."""
    for m in info.get("Mounts") or []:
        if isinstance(m, dict) and m.get("Destination") == FILES and m.get("Type") == "bind":
            return str(m.get("Source") or "")
    return ""


def _login_of(info: dict[str, Any]) -> str:
    """The friend's server a made tunnel signs in to, from its own settings ("" when it says none)."""
    extra = [str(e) for e in (info.get("Config") or {}).get("Env") or [] if str(e).startswith("TS_EXTRA_ARGS=")]
    found = re.search(r"--login-server=(https://\S+)", extra[0]) if extra else None
    return found.group(1) if found else ""


def _make(short: str, login_url: str) -> None:
    """The tunnel's container as create_body says (its folder must be there). LinkError when Docker says no."""
    st, said = _docker("POST", f"/containers/create?name={name(short)}", create_body(short, login_url), ELEVATED)
    if st != 201:
        why = str(said.get("message") if isinstance(said, dict) else said)[:200]
        raise LinkError("tunnel", f"The tunnel's container could not be made: {why}")


def _made_again(short: str) -> bool:
    """A tunnel an earlier version made (its files in its volume, which Kiboto OS's Docker proxy never
    let Kiboto write) is made again with its own folder; its volume stays, so it stays signed in."""
    info = _inspect(f"/containers/{name(short)}/json")
    if not info or _mounted_files(info):
        return False
    login = _login_of(info)
    if not login:
        return False
    _docker("DELETE", f"/containers/{name(short)}?force=true")
    _make(short, login)
    return True


def _exec(short: str, argv: list[str]) -> tuple[int, str]:
    from backend.docker_client import execute_in_container

    res = execute_in_container(name(short), argv)
    if not res.get("success"):
        return 1, ""
    return int(res.get("exit_code") or 0), str(res.get("output") or "")


def status(short: str) -> dict[str, Any]:
    """The tunnel's own Tailscale: {state, online, peers: [{ips, online, last_seen}]}; {} when it can't say."""
    code, out = _exec(short, ["tailscale", f"--socket={SOCKET}", "status", "--json"])
    if code != 0:
        return {}
    try:
        doc = json.loads(out[out.find("{") :]) if "{" in out else {}
    except ValueError:
        return {}
    if not isinstance(doc, dict):
        return {}
    me = doc.get("Self")
    me = me if isinstance(me, dict) else {}
    peers = (
        [p for p in (doc.get("Peer") or {}).values() if isinstance(p, dict)]
        if isinstance(doc.get("Peer"), dict)
        else []
    )
    return {
        "state": str(doc.get("BackendState") or ""),
        "online": bool(me.get("Online")),
        "peers": [
            {
                "ips": [str(a) for a in p.get("TailscaleIPs") or []],
                "online": bool(p.get("Online")),
                "last_seen": str(p.get("LastSeen") or ""),
            }
            for p in peers
        ],
    }


# --- making, starting, removing ----------------------------------------------------------------------
def _pull() -> None:
    from backend.services.container_mutator import pull_container_image

    st, _ = _docker("GET", f"/images/{IMAGE}/json")
    if st == 200:
        return
    try:
        pull_container_image(IMAGE, timeout=300.0)
    except RuntimeError as e:
        logger.warning("[Federation] tunnel image pull: %s", e)
    st, _ = _docker("GET", f"/images/{IMAGE}/json")
    if st != 200:
        raise LinkError("tunnel", "The tunnel's image could not be downloaded from Docker Hub.")


def tunnels() -> list[dict[str, Any]]:
    """The tunnels on this box: {short, running, ip, made}."""
    query = urllib.parse.quote(json.dumps({"label": [f"kiboto.part={PART}"]}))
    st, rows = _docker("GET", f"/containers/json?all=1&filters={query}")
    out = []
    for row in rows if st == 200 and isinstance(rows, list) else []:
        short = str((row.get("Labels") or {}).get("kiboto.fed.tunnel") or "")
        if not _SHORT.match(short):
            continue
        nets = (row.get("NetworkSettings") or {}).get("Networks") or {}
        out.append(
            {
                "short": short,
                "running": row.get("State") == "running",
                "ip": str((nets.get(name(short)) or {}).get("IPAddress") or ""),
                "made": float(row.get("Created") or 0),
            }
        )
    return out


def _found(short: str) -> dict[str, Any]:
    return next((t for t in tunnels() if t["short"] == short), {})


def _wait_up(short: str, sleep: Callable[[float], None]) -> bool:
    for _ in range(UP_SECS):
        if status(short).get("state") == "Running":
            return True
        sleep(1.0)
    return False


def start(short: str, login_url: str, key: str, sleep: Callable[[float], None] = time.sleep) -> None:
    """The tunnel for that invite, signed in to the friend's Headscale with its key (once: a tunnel that
    is up already is kept, so taking the same invite again works). LinkError when it does not come up."""
    if not peer_link.friends_enabled():
        raise LinkError("off", "Turn on Friends' Kiboto first.")
    found = _found(short)
    if found and found["running"] and status(short).get("state") == "Running":
        return
    if not found and len(tunnels()) >= fed_pairing.MAX_FRIENDS:
        raise LinkError("too_many", "This box keeps as many tunnels to friends' boxes as it may.")
    if found:
        remove(short)
    _pull()
    _network(short)
    try:
        _put(short, {KEY_FILE: key.encode(), SERVE_FILE: serve_config(target(short))})
        _make(short, login_url)
        st, _ = _docker("POST", f"/containers/{name(short)}/start")
        if st not in (204, 304) or not _wait_up(short, sleep):
            raise LinkError("tunnel", "The tunnel did not sign in to the friend's network. Is their server reachable?")
    except LinkError:
        remove(short)  # the key goes with its folder
        raise
    _drop_key(short)
    _addresses["at"] = 0.0
    logger.info("[Federation] a tunnel to a friend's network is up (%s)", name(short))


def remove(short: str) -> None:
    """The tunnel, its volume, its folder and its network (Kiboto leaves it first). Never raises for
    what is gone."""
    net = name(short)
    with contextlib.suppress(LinkError):  # Docker away: the hourly tidy tries again
        _docker("DELETE", f"/containers/{net}?force=true")
        _docker("DELETE", f"/volumes/{net}")
        me = _me() if runtime.in_container() else {}
        if me.get("Id"):
            _docker("POST", f"/networks/{net}/disconnect", {"Container": me["Id"], "Force": True})
        _docker("DELETE", f"/networks/{net}")
    _forget_files(short)
    _addresses["at"] = 0.0


def _ip(short: str) -> str:
    return str(_found(short).get("ip") or "")


def proxy(short: str) -> str:
    ip = _ip(short)
    if not ip:
        raise LinkError("unreachable", "The tunnel to that friend's box is not running.")
    return f"http://{ip}:{PROXY_PORT}"


# --- what fed_pairing and peer_link ask ---------------------------------------------------------------
def _short_of(inv: dict[str, Any]) -> str:
    return fed_pairing.invite_id(inv["secret"])[:8]


def reach(inv: dict[str, Any]) -> str:
    """fed_pairing.TRANSPORTS for a Headscale invite: the tunnel up, then the host's listener's URL."""
    host, key = fed_pairing.unpack_headscale(bytes(inv.get("extra") or b""))
    if not any(ipaddress.ip_address(inv["ip"]) in net for net in fed_pairing.TAILNETS):
        raise LinkError("bad_invite", "That invite does not name a tailnet address.")
    start(_short_of(inv), f"https://{host}", key)
    return f"http://{inv['ip']}:{inv['port']}"


def poster(inv: dict[str, Any]) -> peer_link.Sender:
    """fed_pairing.POSTERS: the pairing request goes out through that invite's tunnel."""
    return peer_link.post_via(proxy(_short_of(inv)))


def sender(_peer: str, rec: dict[str, Any]) -> peer_link.Sender | None:
    """peer_link.SENDERS["headscale"]: a guest's calls go through its tunnel; the host's go direct."""
    short = str(rec.get("fed_tunnel") or "")
    return peer_link.post_via(proxy(short)) if _SHORT.match(short) else None


def is_tunnel_address(host: str) -> bool:
    """A request from one of this box's tunnels (peer_listener lets them in beside the tailnet)."""
    now = time.monotonic()
    if now - float(_addresses["at"]) > ADDRESS_KEEP_SECS:
        try:
            _addresses["ips"] = frozenset(t["ip"] for t in tunnels() if t["ip"] and t["running"])
        except LinkError:
            _addresses["ips"] = frozenset()
        _addresses["at"] = now
    return str(host) in _addresses["ips"]


# --- tidying, the switch, the health card -------------------------------------------------------------
def wanted() -> set[str]:
    """The tunnels something holds: a pairing waiting for the check numbers, or a paired friend."""
    recs = list(fed_pairing.pairings()["waiting"].values())
    recs += [peer_link.link(item["id"]) or {} for item in peer_link.status()["links"]]
    return {s for s in (str(r.get("fed_tunnel") or "") for r in recs) if _SHORT.match(s)}


def tidy(now: float | None = None, grace: float = GRACE_SECS) -> int:
    """Tunnels nothing holds go (after `grace`, so an invite being taken keeps its own). How many."""
    now = time.time() if now is None else now
    gone = 0
    try:
        keep = wanted()
        for t in tunnels():
            if t["short"] not in keep and now - t["made"] >= grace:
                remove(t["short"])
                gone += 1
    except LinkError as e:
        logger.warning("[Federation] friends' tunnels were not tidied: %s", e)
    return gone


def on_unpair(_peer: str) -> None:
    tidy(grace=60.0)


def follow_switch(on: bool) -> int:
    """Friends' Kiboto turned on (the tunnels it holds start, on their network with Kiboto's current
    address) or off (they stop). How many changed. Never raises."""
    changed = 0
    try:
        keep = wanted()
        for t in tunnels():
            if on and t["short"] in keep:
                _network(t["short"])  # Kiboto's container was made again by an update: it joins again
                _put(t["short"], {SERVE_FILE: serve_config(target(t["short"]))})
                if _made_again(t["short"]):
                    t["running"] = False
                if not t["running"]:
                    _docker("POST", f"/containers/{name(t['short'])}/start")
                    changed += 1
            elif not on and t["running"]:
                _docker("POST", f"/containers/{name(t['short'])}/stop?t=5")
                changed += 1
    except LinkError as e:
        logger.warning("[Federation] friends' tunnels did not follow the switch: %s", e)
    _addresses["at"] = 0.0
    return changed


def _friend(peer: str) -> dict[str, Any]:
    rec = peer_link.link(peer) or {}
    if rec.get("origin") != "friend" or not _SHORT.match(str(rec.get("fed_tunnel") or "")):
        raise LinkError("not_found", "No friend's box reached through a tunnel has that id.")
    return rec


def restart(peer: str) -> None:
    """Starts that friend's tunnel again (the card's Restart)."""
    if not peer_link.friends_enabled():
        raise LinkError("off", "Turn on Friends' Kiboto first.")
    st, _ = _docker("POST", f"/containers/{name(_friend(peer)['fed_tunnel'])}/restart?t=5")
    if st not in (204, 304):
        raise LinkError("tunnel", "The tunnel could not be started again.")
    _addresses["at"] = 0.0


def health() -> list[dict[str, Any]]:
    """Each friend reached through a tunnel: its tunnel (running, signed in or not) and whether the
    friend's box is online on that network."""
    out = []
    try:
        rows = {t["short"]: t for t in tunnels()}
    except LinkError:
        rows = {}
    for item in peer_link.status()["links"]:
        rec = peer_link.link(item["id"]) or {}
        short = str(rec.get("fed_tunnel") or "")
        if rec.get("origin") != "friend" or not _SHORT.match(short):
            continue
        row = rows.get(short)
        st = status(short) if row and row["running"] else {}
        host = urllib.parse.urlsplit(str(rec.get("url") or "")).hostname or ""
        peer = next((p for p in st.get("peers") or [] if host in p["ips"]), {})
        word = (
            "missing"
            if not row
            else "stopped"
            if not row["running"]
            else {"Running": "up", "NeedsLogin": "signed_out"}.get(st.get("state", ""), "starting")
        )
        out.append(
            {
                "id": item["id"],
                "name": rec.get("name") or "",
                "role": "guest",
                "tunnel": word,
                "online": bool(peer.get("online")),
            }
        )
    return out


fed_pairing.TRANSPORTS[fed_pairing.HEADSCALE] = reach
fed_pairing.POSTERS[fed_pairing.HEADSCALE] = poster
peer_link.SENDERS["headscale"] = sender
if on_unpair not in fed_pairing.ON_UNPAIR:
    fed_pairing.ON_UNPAIR.append(on_unpair)
