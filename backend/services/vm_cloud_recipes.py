"""A cloud image's first start for its family of systems, and the ready-made roles (vm_cloudinit
writes the seed disc): a Docker host, a k3s server or agent, a dev box, or none (the default: the
user, SSH keys, password and guest agent only, as before roles existed).

Everything here is plain cloud-init (packages, runcmd, write_files, yum_repos, apk_repos) built from
the FLAVOURS table, one row per family. A person's values (the k3s server's address and join token)
only ever go into the cloud-config document, which vm_cloudinit writes with a YAML dumper; no shell
line is built from them. The join token goes into k3s's own config file (root only, 0600), so it
never shows on a command line, in the install script's output or in a log, and Kiboto keeps it
nowhere but on the seed disc.

Where each role comes from:
- Docker: the family's own packages (docker.io on Debian and Ubuntu, moby-engine on Fedora, docker on
  Alpine, Arch and openSUSE); Rocky Linux and AlmaLinux have none, so Docker's official RHEL
  repository, as Docker's install guide says.
- k3s: the official install script at a pinned release (INSTALL_K3S_VERSION), the script itself
  checked against its SHA-256 before it runs, on every family, so a server and its agents always
  run the same release. It downloads k3s and checks k3s's own checksum.
- Dev box: git, the family's build tools and the runtime chosen (Python, Node.js, Go or Rust), from
  its own packages; it is reached over SSH with a key only.
"""

from __future__ import annotations

import ipaddress
import re
import urllib.parse
from typing import Any

import yaml

SRV = "srv."  # the server texts' key prefix in the locale files

ROLES = ("none", "docker", "k3s_server", "k3s_agent", "devbox")
RUNTIMES = ("none", "python", "node", "go", "rust")

K3S_VERSION = "v1.37.4+k3s1"  # the stable channel on 20 Dec 2026
K3S_SCRIPT_URL = "https://raw.githubusercontent.com/k3s-io/k3s/v1.37.4%2Bk3s1/install.sh"
K3S_SCRIPT_SHA256 = "ed01f89fd977bf20ac1516bbebf8370bf3ddbaa55dac8aba610956a4c78cc00b"
K3S_CONFIG = "/etc/rancher/k3s/config.yaml"
K3S_PORT = 6443
_SCRIPT = "/run/k3s-install.sh"

DOCKER_RHEL_REPO = "https://download.docker.com/linux/rhel"
ALPINE_MIRROR = "https://dl-cdn.alpinelinux.org/alpine"

_APT = {
    "admin": "sudo",
    "shell": "/bin/bash",
    "init": "systemd",
    "base": [],
    "docker": ["docker.io", "docker-compose"],
    "build": ["git", "build-essential"],
    "runtimes": {
        "python": ["python3", "python3-pip", "python3-venv"],
        "node": ["nodejs", "npm"],
        "go": ["golang-go"],
        "rust": ["rustc", "cargo"],
    },
}
_DNF = {
    "admin": "wheel",
    "shell": "/bin/bash",
    "init": "systemd",
    "base": [],
    "docker": ["moby-engine", "docker-compose"],
    "build": ["git", "gcc", "gcc-c++", "make"],
    "runtimes": {
        "python": ["python3", "python3-pip"],
        "node": ["nodejs", "nodejs-npm"],
        "go": ["golang"],
        "rust": ["rust", "cargo"],
    },
}
# family (or a system that differs from its family) -> what its first start installs and runs
FLAVOURS: dict[str, dict[str, Any]] = {
    "apt": _APT,  # Debian
    "ubuntu": {**_APT, "docker": ["docker.io", "docker-compose-v2"]},
    "dnf": _DNF,  # Fedora
    "el": {  # Rocky Linux, AlmaLinux: Docker from Docker's own repository
        **_DNF,
        "docker": ["docker-ce", "docker-ce-cli", "containerd.io", "docker-buildx-plugin", "docker-compose-plugin"],
    },
    "apk": {  # Alpine: OpenRC, no bash or sudo until asked for; the agent and sudo are in community
        "admin": "wheel",
        "shell": "/bin/sh",
        "init": "openrc",
        "base": ["sudo"],
        "docker": ["docker", "docker-cli-compose"],
        "build": ["git", "build-base"],
        "runtimes": {
            "python": ["python3", "py3-pip"],
            "node": ["nodejs", "npm"],
            "go": ["go"],
            "rust": ["rust", "cargo"],
        },
    },
    "pacman": {
        "admin": "wheel",
        "shell": "/bin/bash",
        "init": "systemd",
        "base": [],
        "docker": ["docker", "docker-compose"],
        "build": ["git", "base-devel"],
        "runtimes": {"python": ["python", "python-pip"], "node": ["nodejs", "npm"], "go": ["go"], "rust": ["rust"]},
    },
    "zypper": {
        "admin": "wheel",
        "shell": "/bin/bash",
        "init": "systemd",
        "base": [],
        "docker": ["docker", "docker-compose"],
        "build": ["git", "gcc", "gcc-c++", "make"],
        "runtimes": {
            "python": ["python313", "python313-pip"],
            "node": ["nodejs-default", "npm-default"],
            "go": ["go"],
            "rust": ["rust", "cargo"],
        },
    },
}
_EL = ("rocky linux", "almalinux")


class RoleError(ValueError):
    """The role's answers are not usable; text_key and params say why in every language. The
    text never holds what was typed (a join token is a secret)."""

    def __init__(self, text: str, text_key: str, **params: Any):
        super().__init__(text)
        self.text_key = text_key
        self.params = params


# ---- the answers ----


def _server_url(raw: Any) -> str:
    bad = RoleError(
        "The k3s server's address looks like https://192.0.2.10:6443.",
        SRV + "vmci_url_bad",
    )
    text = str(raw or "").strip()
    try:
        url = urllib.parse.urlsplit(text)
        port = url.port or K3S_PORT
    except ValueError as e:
        raise bad from e
    host = url.hostname or ""
    if len(text) > 300 or url.scheme != "https" or url.username or url.password or url.query or url.fragment:
        raise bad
    if url.path not in ("", "/"):
        raise bad
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*", host):
            raise bad from None
        return f"https://{host}:{port}"
    return f"https://[{ip}]:{port}" if ip.version == 6 else f"https://{ip}:{port}"


def _token(raw: Any) -> str:
    token = str(raw or "").strip()
    if not re.fullmatch(r"[\x21-\x7e]{8,512}", token):  # printable, no spaces (K10...::server:...)
        raise RoleError(
            "The join token is in /var/lib/rancher/k3s/server/node-token (on the server).",
            SRV + "vmci_join_bad",
        )
    return token


def checked(raw: Any, has_keys: bool) -> dict[str, Any] | None:
    """The role's answers, checked: None for no role, else {"kind", "runtime"?, "server_url"?,
    "token"?}. has_keys: whether the person gave an SSH key (a dev box needs one)."""
    if raw in (None, "", {}):
        return None
    if not isinstance(raw, dict) or str(raw.get("kind") or "none") not in ROLES:
        raise RoleError("Choose one of the roles and languages offered.", SRV + "vmci_role_bad")
    kind = str(raw.get("kind") or "none")
    if kind == "none":
        return None
    out: dict[str, Any] = {"kind": kind}
    if kind == "devbox":
        runtime = str(raw.get("runtime") or "none")
        if runtime not in RUNTIMES:
            raise RoleError("Choose one of the roles and languages offered.", SRV + "vmci_role_bad")
        if not has_keys:
            raise RoleError("A dev box needs your SSH key (it is reached over SSH only).", SRV + "vmci_devbox_key")
        out["runtime"] = runtime
    if kind == "k3s_agent":
        out["server_url"] = _server_url(raw.get("server_url"))
        out["token"] = _token(raw.get("token"))
    return out


# ---- the system the image is ----


def system_of(entry: dict[str, Any] | None) -> dict[str, Any]:
    """The image's row of FLAVOURS with "flavour", and "release" (the major version on Rocky and
    AlmaLinux, the branch on Alpine). An image the catalog does not know is treated as Debian's
    family, which is what every cloud image was before more families came."""
    entry = entry or {}
    family = str(entry.get("family") or "apt")
    distribution = str(entry.get("distribution") or "").lower()
    flavour = family
    if family == "apt" and distribution == "ubuntu":
        flavour = "ubuntu"
    elif family == "dnf" and distribution in _EL:
        flavour = "el"
    if flavour not in FLAVOURS:
        flavour = "apt"
    numbers = re.findall(r"\d+", str(entry.get("version") or ""))
    release = ""
    if flavour == "el" and numbers:
        release = numbers[0]
    elif flavour == "apk" and len(numbers) >= 2:
        release = f"v{numbers[0]}.{numbers[1]}"
    return {**FLAVOURS[flavour], "flavour": flavour, "release": release}


def _service_on(system: dict[str, Any], name: str) -> list[list[str]]:
    if system["init"] == "openrc":
        return [["rc-update", "add", name, "default"], ["rc-service", name, "start"]]
    return [["systemctl", "enable", "--now", name]]


def _k3s_install(command: str) -> list[str]:
    """Fetches the pinned install script, checks it and runs it; no value a person typed is in it."""
    line = (
        f"curl -sfL {K3S_SCRIPT_URL} -o {_SCRIPT}"
        f" && echo '{K3S_SCRIPT_SHA256}  {_SCRIPT}' | sha256sum -c -"
        f" && INSTALL_K3S_VERSION='{K3S_VERSION}' INSTALL_K3S_EXEC='{command}' sh {_SCRIPT}"
    )
    return ["sh", "-c", line]


# ---- the first start ----


def first_start(settings: dict[str, Any], system: dict[str, Any]) -> dict[str, Any]:
    """The cloud-config keys after the user: packages and runcmd always (the guest agent), and what
    the role adds. With no role on Debian or Ubuntu this is exactly what it was before roles."""
    role = settings.get("role") or {"kind": "none"}
    kind = role["kind"]
    packages = ["qemu-guest-agent", *system["base"]]
    runcmd = _service_on(system, "qemu-guest-agent")
    doc: dict[str, Any] = {}
    if system["flavour"] == "apk" and system["release"]:
        # the guest agent, sudo and Docker are in Alpine's community repository
        doc["apk_repos"] = {
            "preserve_repositories": False,
            "alpine_repo": {"base_url": ALPINE_MIRROR, "version": system["release"], "community_enabled": True},
        }
    if kind == "docker":
        packages += system["docker"]
        if system["init"] == "openrc":
            # Alpine's cloud image leaves OpenRC's cgroups service out of its runlevels, and dockerd
            # then stops at once: "Devices cgroup isn't mounted"
            runcmd += [["rc-update", "add", "cgroups", "boot"], ["rc-service", "cgroups", "start"]]
        runcmd += _service_on(system, "docker")
        user = settings["user"]
        runcmd.append(
            ["addgroup", user, "docker"] if system["init"] == "openrc" else ["usermod", "-aG", "docker", user]
        )
        if system["flavour"] == "el":
            doc["yum_repos"] = {
                "docker-ce-stable": {
                    "name": "Docker CE Stable",
                    "baseurl": f"{DOCKER_RHEL_REPO}/{system['release'] or '10'}/$basearch/stable",
                    "enabled": True,
                    "gpgcheck": True,
                    "gpgkey": f"{DOCKER_RHEL_REPO}/gpg",
                }
            }
    elif kind in ("k3s_server", "k3s_agent"):
        packages.append("curl")
        if kind == "k3s_agent":
            # every value double-quoted, so k3s's YAML reader never takes a token for a number or a word
            config = yaml.safe_dump({"server": role["server_url"], "token": role["token"]}, default_style='"')
            doc["write_files"] = [{"path": K3S_CONFIG, "owner": "root:root", "permissions": "0600", "content": config}]
        runcmd.append(_k3s_install("server" if kind == "k3s_server" else "agent"))
    elif kind == "devbox":
        packages += system["build"] + system["runtimes"].get(role.get("runtime") or "none", [])
        doc["ssh_pwauth"] = False  # SSH with a key only; a password still works at the console and for sudo
    return {**doc, "packages": packages, "runcmd": runcmd}
