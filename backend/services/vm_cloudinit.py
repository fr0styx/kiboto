"""A cloud image's first start: cloud-init's NoCloud seed disc (user, SSH keys, an optional password
and fixed address, and an optional ready-made role from vm_cloud_recipes) for the catalog's cloud
images. user-data is written with a YAML dumper, so nothing a person types can add keys or lines.

The seed is a small ISO 9660 disc labelled "cidata" holding user-data, meta-data and, for a fixed
address, network-config. Kiboto's images have no ISO maker (genisoimage, xorriso), so the disc is
written here: a primary volume descriptor and a Joliet one (Linux reads the Joliet names, which
keep "user-data" as it is), one root folder, three files. Where an ISO maker is found it is used.

The password is never kept: it goes onto the disc as a SHA-512 crypt hash ($6$), which is what
/etc/shadow holds, and the disc can be ejected once the machine has started.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import secrets
import struct
import tempfile
import time
from typing import Any

import yaml

from backend.services import vm_catalog, vm_cloud_recipes

SRV = "srv."  # the server texts' key prefix in the locale files

USER_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
KEY_RE = re.compile(
    r"(ssh-(rsa|ed25519|dss)|ecdsa-sha2-nistp(256|384|521)|sk-(ssh-ed25519|ecdsa-sha2-nistp256)@openssh\.com) [A-Za-z0-9+/=]+( [^\r\n]{0,200})?"
)
RESERVED_USERS = frozenset({"root", "daemon", "bin", "sys", "nobody", "ubuntu", "debian"})
SECTOR = 2048


class SeedError(ValueError):
    """The cloud-init settings are not usable; text_key and params say why in every language."""

    def __init__(self, text: str, text_key: str, **params: Any):
        super().__init__(text)
        self.text_key = text_key
        self.params = params


# ---- the settings ----


def _keys(raw: Any) -> list[str]:
    keys = [str(k).strip() for k in (raw or []) if str(k).strip()]
    if len(keys) > 20:
        raise SeedError("Up to 20 SSH keys.", SRV + "vmx_ci_keys_many")
    for k in keys:
        if len(k) > 16384 or not KEY_RE.fullmatch(k):
            raise SeedError(
                "An SSH key is not a public key (ssh-ed25519 AAAA... or ssh-rsa AAAA...).", "srv.vmx_ci_key_bad"
            )
    return keys


def _static_ip(raw: Any) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        address = ipaddress.ip_interface(str(raw.get("address") or ""))
        # left out: the network's first address, the usual router (192.168.1.50/24 -> 192.168.1.1)
        gateway = ipaddress.ip_address(str(raw.get("gateway") or next(address.network.hosts(), "")))
        dns = [str(ipaddress.ip_address(str(d).strip())) for d in raw.get("dns") or [] if str(d).strip()]
    except ValueError as e:
        raise SeedError(
            "A fixed address needs the address with its network size (192.168.1.50/24), the gateway and DNS servers.",
            "srv.vmx_ci_ip_bad",
        ) from e
    if "/" not in str(raw.get("address")):
        raise SeedError(
            "A fixed address needs the address with its network size (192.168.1.50/24), the gateway and DNS servers.",
            "srv.vmx_ci_ip_bad",
        )
    if gateway not in address.network:
        raise SeedError("The gateway must be in the address's own network.", "srv.vmx_ci_gateway")
    return {"address": str(address), "gateway": str(gateway), "dns": dns[:4] or [str(gateway)]}


def checked(raw: dict[str, Any] | None) -> dict[str, Any]:
    """The cloud-init settings, checked: {"user", "ssh_keys", "password"?, "static_ip"?}."""
    raw = raw or {}
    user = str(raw.get("user") or "").strip()
    if not USER_RE.fullmatch(user) or user in RESERVED_USERS:
        raise SeedError(
            "A user name has lowercase letters, digits, - or _ and starts with a letter (not root).",
            "srv.vmx_ci_user_bad",
        )
    keys = _keys(raw.get("ssh_keys"))
    password = raw.get("password")
    if password is not None and password != "":
        password = str(password)
        if not 8 <= len(password) <= 128:
            raise SeedError("A password has 8 to 128 characters.", "srv.vmx_ci_password")
    else:
        password = None
    if not keys and not password:
        raise SeedError("Give an SSH key or a password, or nobody can sign in.", "srv.vmx_ci_no_way_in")
    out: dict[str, Any] = {"user": user, "ssh_keys": keys}
    if password:
        out["password"] = password
    ip = _static_ip(raw.get("static_ip"))
    if ip:
        out["static_ip"] = ip
    try:
        role = vm_cloud_recipes.checked(raw.get("role"), bool(keys))
    except vm_cloud_recipes.RoleError as e:
        raise SeedError(str(e), e.text_key, **e.params) from e
    if role:
        out["role"] = role
    return out


# ---- SHA-512 crypt ($6$), as glibc writes it (Drepper's specification) ----

_B64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
# fmt: off
_ORDER = [
    (0, 21, 42), (22, 43, 1), (44, 2, 23), (3, 24, 45), (25, 46, 4), (47, 5, 26), (6, 27, 48),
    (28, 49, 7), (50, 8, 29), (9, 30, 51), (31, 52, 10), (53, 11, 32), (12, 33, 54), (34, 55, 13),
    (56, 14, 35), (15, 36, 57), (37, 58, 16), (59, 17, 38), (18, 39, 60), (40, 61, 19), (62, 20, 41),
]
# fmt: on


def _b64_from_24bit(b2: int, b1: int, b0: int, n: int) -> str:
    w = (b2 << 16) | (b1 << 8) | b0
    out = ""
    for _ in range(n):
        out += _B64[w & 0x3F]
        w >>= 6
    return out


def _repeat(digest: bytes, length: int) -> bytes:
    return (digest * (length // 64 + 1))[:length]


def sha512_crypt(password: str, salt: str | None = None, rounds: int = 5000) -> str:
    key = password.encode("utf-8")
    salt = (salt if salt is not None else "".join(secrets.choice(_B64) for _ in range(16)))[:16]
    s = salt.encode("ascii")
    b = hashlib.sha512(key + s + key).digest()
    a = hashlib.sha512(key + s + _repeat(b, len(key)))
    n = len(key)
    while n:
        a.update(b if n & 1 else key)
        n >>= 1
    da = a.digest()
    p = _repeat(hashlib.sha512(key * len(key)).digest(), len(key))
    ds = _repeat(hashlib.sha512(s * (16 + da[0])).digest(), len(s))
    c = da
    for i in range(rounds):
        h = hashlib.sha512(p if i & 1 else c)
        if i % 3:
            h.update(ds)
        if i % 7:
            h.update(p)
        h.update(c if i & 1 else p)
        c = h.digest()
    enc = "".join(_b64_from_24bit(c[x], c[y], c[z], 4) for x, y, z in _ORDER) + _b64_from_24bit(0, 0, c[63], 2)
    head = "$6$" if rounds == 5000 else f"$6$rounds={rounds}$"
    return f"{head}{salt}${enc}"


# ---- the files on the disc ----


def user_data(settings: dict[str, Any], hostname: str, entry: dict[str, Any] | None = None) -> str:
    """The cloud-config for the image's family of systems (its catalog entry; Debian's when none)."""
    system = vm_cloud_recipes.system_of(entry)
    user: dict[str, Any] = {
        "name": settings["user"],
        "groups": [system["admin"]],
        "shell": system["shell"],
        "sudo": "ALL=(ALL) NOPASSWD:ALL",
        "lock_passwd": "password" not in settings,
    }
    if settings.get("ssh_keys"):
        user["ssh_authorized_keys"] = settings["ssh_keys"]
    if settings.get("password"):
        user["passwd"] = sha512_crypt(settings["password"])
    doc = {
        "hostname": hostname,
        "users": [user],
        "ssh_pwauth": "password" in settings,
        **vm_cloud_recipes.first_start(settings, system),
    }
    return "#cloud-config\n" + yaml.safe_dump(doc, sort_keys=False, width=1 << 20)


def meta_data(vm_id: str, hostname: str) -> str:
    return f"instance-id: kiboto-{vm_id}-{int(time.time())}\nlocal-hostname: {hostname}\n"


def network_config(ip: dict[str, Any], mac: str) -> str:
    doc = {
        "version": 2,
        "ethernets": {
            "nic0": {
                "match": {"macaddress": mac.lower()},
                "addresses": [ip["address"]],
                "routes": [{"to": "default", "via": ip["gateway"]}],
                "nameservers": {"addresses": ip["dns"]},
            }
        },
    }
    return json.dumps(doc, indent=2) + "\n"


def hostname_for(name: str) -> str:
    host = re.sub(r"[^a-z0-9-]", "-", name.lower()).strip("-")[:63]
    return host or "kiboto-vm"


def seed_files(vm: dict[str, Any], settings: dict[str, Any]) -> dict[str, bytes]:
    host = hostname_for(str(vm.get("name") or ""))
    files = {
        "meta-data": meta_data(str(vm.get("id")), host).encode(),
        "user-data": user_data(settings, host, vm_catalog.entry(str(vm.get("cloud_image_id") or ""))).encode(),
    }
    if settings.get("static_ip"):
        files["network-config"] = network_config(settings["static_ip"], str(vm.get("mac") or "")).encode()
    return files


def fresh_files(vm: dict[str, Any]) -> dict[str, bytes]:
    """The seed of a machine made from a template (vm_templates): a new instance-id and its own host
    name, so cloud-init sets it up as a new machine at its first start (new SSH host keys), and a new
    machine-id from then on. Its people are in the template's disk already: no user is made (an
    empty list keeps cloud-init's default user out too). A fixed address the template had would
    clash, so its adapter takes DHCP, by its own new MAC, with the MAC as its DHCP name."""
    host = hostname_for(str(vm.get("name") or ""))
    doc = {
        "hostname": host,
        "users": [],
        "runcmd": [["sh", "-c", "rm -f /etc/machine-id /var/lib/dbus/machine-id && systemd-machine-id-setup"]],
    }
    net = {
        "version": 2,
        "ethernets": {
            "nic0": {"match": {"macaddress": str(vm.get("mac") or "").lower()}, "dhcp4": True, "dhcp-identifier": "mac"}
        },
    }
    return {
        "meta-data": meta_data(str(vm.get("id")), host).encode(),
        "user-data": ("#cloud-config\n" + json.dumps(doc, indent=2) + "\n").encode(),
        "network-config": (json.dumps(net, indent=2) + "\n").encode(),
    }


# ---- an ISO 9660 disc with Joliet names ----


def _both16(n: int) -> bytes:
    return struct.pack("<H", n) + struct.pack(">H", n)


def _both32(n: int) -> bytes:
    return struct.pack("<I", n) + struct.pack(">I", n)


def _dir_date(t: time.struct_time) -> bytes:
    return bytes([t.tm_year - 1900, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec, 0])


def _vol_date(t: time.struct_time) -> bytes:
    return time.strftime("%Y%m%d%H%M%S00", t).encode() + b"\x00"


def _record(name: bytes, lba: int, size: int, is_dir: bool, t: time.struct_time) -> bytes:
    body = (
        b"\x00"
        + _both32(lba)
        + _both32(size)
        + _dir_date(t)
        + bytes([2 if is_dir else 0, 0, 0])
        + _both16(1)
        + bytes([len(name)])
        + name
    )
    pad = b"\x00" if (len(body) + 1) % 2 else b""  # the length counts the padding byte
    return bytes([len(body) + 1 + len(pad)]) + body + pad


def _pad(data: bytes) -> bytes:
    return data + b"\x00" * (-len(data) % SECTOR)


def _primary_name(name: str) -> bytes:
    stem, _, ext = name.upper().replace("-", "_").partition(".")
    return f"{stem[:8]}.{ext[:3]};1".encode("ascii")


def _text(s: str, size: int, joliet: bool) -> bytes:
    if joliet:
        return (s.encode("utf-16-be") + " ".encode("utf-16-be") * size)[:size]
    return s.encode("ascii")[:size].ljust(size, b" ")


def _descriptor(kind: int, label: str, total: int, path_size: int, l_path: int, m_path: int, root: bytes, t) -> bytes:
    joliet = kind == 2
    d = bytes([kind]) + b"CD001\x01\x00"
    d += _text("LINUX", 32, joliet) + _text(label, 32, joliet) + b"\x00" * 8 + _both32(total)
    d += (b"%/E" + b"\x00" * 29) if joliet else b"\x00" * 32
    d += _both16(1) + _both16(1) + _both16(SECTOR) + _both32(path_size)
    d += struct.pack("<I", l_path) + b"\x00" * 4 + struct.pack(">I", m_path) + b"\x00" * 4 + root
    d += _text("", 128, joliet) * 3 + _text("KIBOTO", 128, joliet) + _text("", 37, joliet) * 3
    d += _vol_date(t) * 2 + b"0000000000000000\x00" * 2 + b"\x01\x00"
    return d.ljust(SECTOR, b"\x00")


def iso_image(files: dict[str, bytes], label: str = "cidata", now: float | None = None) -> bytes:
    """A small ISO 9660 disc: the files in its root, Joliet names for Linux, the volume label given."""
    t = time.gmtime(now if now is not None else time.time())
    names = sorted(files)
    first_data = 25
    lbas, lba = {}, first_data
    for n in names:
        lbas[n] = lba
        lba += max(1, -(-len(files[n]) // SECTOR))
    total = lba

    def root_dir(sector: int, joliet: bool) -> bytes:
        out = _record(b"\x00", sector, SECTOR, True, t) + _record(b"\x01", sector, SECTOR, True, t)
        for n in names:
            ident = n.encode("utf-16-be") if joliet else _primary_name(n)
            out += _record(ident, lbas[n], len(files[n]), False, t)
        return out.ljust(SECTOR, b"\x00")

    def path_table(sector: int, big: bool) -> bytes:
        return (
            bytes([1, 0])
            + struct.pack(">I" if big else "<I", sector)
            + struct.pack(">H" if big else "<H", 1)
            + b"\x00\x00"
        )

    image = b"\x00" * (16 * SECTOR)
    image += _descriptor(1, label, total, 10, 19, 20, _record(b"\x00", 23, SECTOR, True, t), t)
    image += _descriptor(2, label, total, 10, 21, 22, _record(b"\x00", 24, SECTOR, True, t), t)
    image += (b"\xffCD001\x01").ljust(SECTOR, b"\x00")
    for sector, big in ((23, False), (23, True), (24, False), (24, True)):
        image += _pad(path_table(sector, big))
    image += root_dir(23, False) + root_dir(24, True)
    for n in names:
        image += _pad(files[n] or b"\x00")
    return image


# ---- writing the seed ----


def write_seed(path: str, files: dict[str, bytes], run=None, label: str = "cidata") -> str:
    """Writes the seed disc: with the machine's ISO maker when it has one, else iso_image(). The
    file is for Kiboto's user only (it may hold a password hash). Windows' setup disc has its own
    label (vm_unattend). It is on the drive when this returns: the machine is listed after it, and a
    power cut left the machine in the list without its disc."""
    from backend.fsutil import sync_new
    from backend.services import vm_tools

    maker = vm_tools.iso_maker()
    tmp = path + ".writing"
    if maker:
        with tempfile.TemporaryDirectory(prefix="kb-seed-") as src:
            for name, data in files.items():
                with open(os.path.join(src, name), "wb") as f:
                    f.write(data)
            (run or vm_tools.run)([*maker, "-output", tmp, "-volid", label, "-joliet", "-rock", src], timeout=60)
    else:
        with open(tmp, "wb") as f:
            f.write(iso_image(files, label))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    sync_new(path)
    return path
