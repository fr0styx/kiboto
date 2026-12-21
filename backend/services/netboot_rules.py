"""Install on a PC over the network (ADR 0032): the checked values and the texts made from them.

Nothing here starts anything, and the only file read is root's own mark of the port the service
runs on (for the firewall); the host door (netboot_host) and the web process (netboot) both use it. Every text a boot program reads (dnsmasq's settings, its list of PCs, GRUB's
and iPXE's menus) is written only from values checked here, never from free text:

- a PC's network card address (MAC): six bytes, one PC, never a group or broadcast address;
- the home port: a network port's name, never a container, VM tap or VPN port;
- the home network: IPv4, between /16 and /30;
- this box's address for the PCs: an IPv4 address in that network and a port.

dnsmasq answers only in proxy mode (it never hands out addresses; the router does that) and only
the PCs an administrator readied (dhcp-ignore=tag:!known). Every menu starts with "Start from this
PC's own disk", the entry that starts by itself."""

from __future__ import annotations

import ipaddress
import os
import re

# where things live (the door writes RUN_DIR; the web process writes the TFTP folder in its data)
UNIT = "kiboto-netboot"
RUN_DIR = "/run/kiboto-netboot"
CONF = "dnsmasq.conf"
ARMED = "armed"  # dnsmasq's dhcp-hostsfile: one line per readied PC
MARK = "interface"  # the home port's name while the service runs: the firewall's rule block reads it
MAX_MACHINES = 4  # readied PCs at a time
RUNTIME_MAX_SECS = 2 * 3600  # the service never outlives a forgotten job, a crash or a downgrade
TFTP_MAX = 8  # PCs fetching a starter at once
MENU_SECS = 30  # the menu's countdown to "Start from this PC's own disk"
OWN_DISK = "Start from this PC's own disk"  # every menu's first entry, the one that starts by itself
ROUTE = "/api/netboot/pc"  # the PCs' own addresses on Kiboto's web port (plain HTTP, home network)

# the starters' places in the TFTP folder: iPXE from Debian's ipxe package, and Debian's signed shim
# and GRUB at the place Debian's netboot GRUB looks for its menu (its prefix is built in)
BIOS_LOADER = "undionly.kpxe"
EFI_LOADER = "snponly.efi"
DEBIAN_DIR = "debian-installer/amd64"
SHIM = f"{DEBIAN_DIR}/bootnetx64.efi"
GRUB = f"{DEBIAN_DIR}/grubx64.efi"
GRUB_CFG = f"{DEBIAN_DIR}/grub/grub.cfg"

_MAC = re.compile(r"^[0-9a-f]{2}([:-])[0-9a-f]{2}(\1[0-9a-f]{2}){4}$")
_MAC_BARE = re.compile(r"^[0-9a-f]{12}$")
_IFACE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,14}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")  # secrets.token_urlsafe(32)


class Refused(ValueError):
    """A value that is not one this feature takes."""


def mac(text: object) -> str:
    """A PC's network card address, as aa:bb:cc:dd:ee:ff. Takes colons, hyphens or none; refuses a
    group (multicast) or broadcast address and one of all zeros."""
    raw = str(text or "").strip().lower()
    if _MAC_BARE.fullmatch(raw):
        raw = ":".join(raw[i : i + 2] for i in range(0, 12, 2))
    if not _MAC.fullmatch(raw):
        raise Refused("A network card address has six pairs of 0-9 and a-f, like 3c:7c:3f:12:34:56.")
    raw = raw.replace("-", ":")
    first = int(raw[:2], 16)
    if first & 1 or raw in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
        raise Refused("That is a group address, not one PC's network card.")
    return raw


def hyphens(m: str) -> str:
    """aa-bb-cc-dd-ee-ff: how iPXE writes an address into a web address (${netX/mac:hexhyp})."""
    return mac(m).replace(":", "-")


def interface(name: object, not_lan: tuple[str, ...] = ()) -> str:
    """A home port's name: at most 15 letters, digits, dot, dash or underscore, and not one of the
    ports that are not the box's own way onto the home network (firewall.NOT_LAN)."""
    text = str(name or "")
    if not _IFACE.fullmatch(text) or any(text.startswith(p) for p in not_lan):
        raise Refused("Choose the network port this box uses for the home network.")
    return text


def network(cidr: object) -> ipaddress.IPv4Network:
    """The home network: IPv4, from /16 to /30 (wider is not a home's)."""
    try:
        net = ipaddress.IPv4Network(str(cidr or ""), strict=True)
    except ValueError:
        raise Refused("The home network must be an IPv4 network such as 192.168.1.0/24.") from None
    if not 16 <= net.prefixlen <= 30:
        raise Refused("The home network must be between /16 and /30.")
    return net


def http_address(text: object, net: ipaddress.IPv4Network) -> tuple[str, int]:
    """This box's address and web port for the PCs: "a.b.c.d:port", the address in the home network."""
    raw = str(text or "")
    host, _, port = raw.rpartition(":")
    try:
        ip = ipaddress.IPv4Address(host)
        number = int(port)
    except ValueError:
        raise Refused("This box's address must be like 192.168.1.10:8082.") from None
    if ip not in net or ip in (net.network_address, net.broadcast_address) or not 0 < number < 65536:
        raise Refused("This box's address must be in the home network, with a port from 1 to 65535.")
    if str(number) != port:
        raise Refused("This box's address must be like 192.168.1.10:8082.")
    return str(ip), number


def token(text: object) -> str:
    raw = str(text or "")
    if not _TOKEN.fullmatch(raw):
        raise Refused("not a boot token")
    return raw


def machines(items: object) -> list[tuple[str, bool]]:
    """The readied PCs as (address, secure_boot): at most MAX_MACHINES, each once."""
    if not isinstance(items, list) or len(items) > MAX_MACHINES:
        raise Refused(f"At most {MAX_MACHINES} PCs can be ready at a time.")
    out: list[tuple[str, bool]] = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"mac", "sb"} or type(item["sb"]) is not bool:
            raise Refused("Each PC is its network card address and whether it starts with Secure Boot.")
        m = mac(item["mac"])
        if any(m == seen for seen, _ in out):
            raise Refused("Each PC is listed once.")
        out.append((m, item["sb"]))
    return out


def base_url(http: tuple[str, int]) -> str:
    return f"http://{http[0]}:{http[1]}{ROUTE}"


def dnsmasq_conf(iface: str, net: ipaddress.IPv4Network, http: tuple[str, int], run_dir: str, tftp: str) -> str:
    """dnsmasq's settings: proxy-DHCP only (no addresses), no DNS, one port, an answer only for the
    PCs in the readied list, and its TFTP folder read-only for the starters (tftp-secure: only files
    of the user dnsmasq runs as). Each kind of PC gets one starter:

    - a PC with Secure Boot (Kiboto OS jobs): Debian's signed shim, then Debian's signed GRUB, whose
      menu comes from this box over HTTP;
    - a BIOS PC, or a UEFI PC without Secure Boot: iPXE (undionly.kpxe, snponly.efi), which asks
      again as iPXE and is then given the box's first script over HTTP (no second iPXE: no loop)."""
    first = f"{base_url(http)}/boot.ipxe"
    for value in (iface, run_dir, tftp):
        if not re.match(r"^[A-Za-z0-9_./-]+$", value):
            raise Refused("not a plain name or path")
    lines = [
        "# Written by Kiboto (Install on a PC). Proxy-DHCP only: the router hands out the addresses.",
        "port=0",
        f"interface={iface}",
        "bind-interfaces",
        f"dhcp-range={net.network_address},proxy,{net.netmask}",
        f"dhcp-hostsfile={run_dir}/{ARMED}",
        "dhcp-ignore=tag:!known",
        "dhcp-userclass=set:ipxe,iPXE",
        "dhcp-match=set:bios,option:client-arch,0",
        "dhcp-match=set:efi64,option:client-arch,7",
        "dhcp-match=set:efi64,option:client-arch,9",
        f'pxe-service=tag:bios,tag:!ipxe,x86PC,"Kiboto",{BIOS_LOADER}',
        f'pxe-service=tag:bios,tag:ipxe,x86PC,"Kiboto",{first}',
        f'pxe-service=tag:efi64,tag:sb,X86-64_EFI,"Kiboto",{SHIM}',
        f'pxe-service=tag:efi64,tag:!sb,tag:!ipxe,X86-64_EFI,"Kiboto",{EFI_LOADER}',
        f'pxe-service=tag:efi64,tag:!sb,tag:ipxe,X86-64_EFI,"Kiboto",{first}',
        "enable-tftp",
        f"tftp-root={tftp}",
        "tftp-secure",
        "tftp-no-fail",
        f"tftp-max={TFTP_MAX}",
        "log-dhcp",
        # proxy-DHCP hands out no addresses: no lease file (the unit's file system is read-only there)
        "leasefile-ro",
    ]
    return "\n".join(lines) + "\n"


def hosts_file(items: list[tuple[str, bool]]) -> str:
    """dnsmasq's dhcp-hostsfile: the readied PCs (each "known"), Secure Boot ones tagged sb."""
    return "".join(f"{mac(m)},set:{'sb' if sb else 'nosb'}\n" for m, sb in items)


def grub_stub(http: tuple[str, int]) -> str:
    """The menu Debian's signed GRUB reads from TFTP: it fetches this PC's own menu from the box
    (each PC's by its own network card address)."""
    return (
        "# Written by Kiboto (Install on a PC)\n"
        # (http,host:port): Debian's GRUB 2.12 opens no connection for the (http,host,port) form
        f"configfile {grub_device(http, ':')}{ROUTE}/m/${{net_default_mac}}/grub-colon.cfg\n"
        # nothing came: the PC starts from its own disk
        "exit\n"
    )


def grub_device(http: tuple[str, int], sep: str = ",") -> str:
    """GRUB's name for the box's web port: (http,host,port), or (http,host:port) for older builds."""
    if sep not in (",", ":"):
        raise Refused("A port is named after a comma or a colon.")
    return f"(http,{http[0]}{sep}{http[1]})"


def ipxe_first(http: tuple[str, int]) -> str:
    """iPXE's first script, the same for every PC: it fetches this PC's own menu by its address."""
    return f"#!ipxe\nchain --autofree {base_url(http)}/m/${{netX/mac:hexhyp}}/boot.ipxe || exit 0\n"


def _say(text: str) -> str:
    """Words for a menu line: no quotes, braces, dollars or line breaks reach GRUB or iPXE."""
    return re.sub(r"[^A-Za-z0-9 .,:()'-]", "", str(text))[:70]


def boot_args(text: str) -> str:
    """A kernel command line for a menu: plain words, paths and web addresses only. No quotes,
    semicolons, braces, dollars or line breaks reach GRUB's or iPXE's syntax (iPXE would expand
    ${...}; GRUB would end the line)."""
    if not re.fullmatch(r"[A-Za-z0-9 =/:._,+-]{0,1000}", text):
        raise Refused("not a plain kernel command line")
    return text


def _rel(path: str) -> str:
    """A file's place under a job's web address: plain names and folders, never "..", never "$"."""
    if not re.fullmatch(r"[A-Za-z0-9_.+-]+(/[A-Za-z0-9_.+-]+)*", path) or ".." in path.split("/"):
        raise Refused("not a plain file path")
    return path


# N1's Kiboto OS job: Debian's kernel and installer and Kiboto's extra initrd, all in the f/ folder
KIBOTO_FILES = ("linux", ("initrd.gz", "kiboto.cpio.gz"))
TAIL = " --- quiet"  # Debian's installer: what follows "---" also goes to the installed system


def ipxe_menu(
    base: str,
    title: str,
    args: str,
    files: tuple[str, tuple[str, ...]] = KIBOTO_FILES,
    tail: str = TAIL,
) -> str:
    """This PC's menu in iPXE: "Start from this PC's own disk" starts after MENU_SECS. `files` is
    the kernel and its initrds, each under `base`."""
    kernel, initrds = files
    lines = "".join(f"initrd {base}/{_rel(i)}\n" for i in initrds)
    return (
        "#!ipxe\n"
        f"menu {_say('Kiboto: install on this PC')}\n"
        f"item disk {_say(OWN_DISK)}\n"
        f"item go {_say(title)}\n"
        f"choose --default disk --timeout {MENU_SECS * 1000} target || goto disk\n"
        "goto ${target}\n"
        ":disk\n"
        "exit 0\n"
        ":go\n"
        f"kernel {base}/{_rel(kernel)} {boot_args(args + tail)}\n"
        f"{lines}"
        "boot || goto disk\n"
    )


def grub_menu(
    http: tuple[str, int],
    path: str,
    title: str,
    args: str,
    sep: str = ",",
    files: tuple[str, tuple[str, ...]] = KIBOTO_FILES,
    tail: str = TAIL,
) -> str:
    """This PC's menu in GRUB (Secure Boot): the same two entries, the kernel checked by the shim."""
    dev = grub_device(http, sep)
    kernel, initrds = files
    inits = " ".join(f"{dev}{path}/{_rel(i)}" for i in initrds)
    return (
        f"set timeout={MENU_SECS}\n"
        "set default=0\n"
        f'menuentry "{_say(OWN_DISK)}" {{\n  exit\n}}\n'
        f'menuentry "{_say(title)}" {{\n'
        f"  linux {dev}{path}/{_rel(kernel)} {boot_args(args + tail)}\n"
        f"  initrd {inits}\n"
        "}\n"
    )


# Kiboto OS from the network: Debian's installer with Kiboto's answers from the extra initrd
KIBOTO_OS_ARGS = "auto=true priority=high preseed/file=/kiboto/preseed.cfg vga=788"


def firewall_lines(iface: str) -> list[str]:
    """The firewall's block while the service runs: a PC's first request comes from 0.0.0.0, which
    the home network's rule does not match; mesh VPN peers never reach the service. Never one of the
    services the outside may be let in to."""
    name = interface(iface)
    return [
        f'    iifname "{name}" udp sport 68 udp dport {{ 67, 4011 }} accept  # install on a PC, while on',
        '    iifname { "tailscale*", "wt*" } udp dport { 67, 69, 4011 } drop  # install on a PC: never mesh peers',
    ]


def interface_on(run_dir: str = RUN_DIR) -> str:
    """The home port the service runs on, from root's own mark; "" while off, or when the mark is
    not a plain file of root's that only root may change."""
    path = os.path.join(run_dir, MARK)
    try:
        st = os.lstat(path)
        if not os.path.isfile(path) or os.path.islink(path) or st.st_uid != 0 or st.st_mode & 0o022:
            return ""
        with open(path, encoding="utf-8") as f:
            return interface(f.read(64).strip())
    except (OSError, Refused):
        return ""
