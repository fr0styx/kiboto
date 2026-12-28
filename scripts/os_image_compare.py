"""Whether a machine from the image-based install image (prototype, ADR 0027 option 7) is made and starts
as one from the release's kind of image. Started by scripts/iso_install_check.sh (KB_ISO_FACTS, _AS):

    os_image_compare.py facts                    on the machine, as root: names and checksums, no content
    os_image_compare.py compare <theirs> <ours>  what differs and is not expected to; exit 1 if anything

Compared: /etc, /boot, Kiboto's start-up look with the splash and what it still has to write, dpkg's
diversions, the services and whether they are turned on, the packages and their versions, and every file
inside the start-up file (initramfs). The ids of disks are taken out first: each machine has its own."""

import hashlib
import os
import re
import subprocess
import sys
import tempfile

PLACES = (
    "/etc",
    "/boot",
    "/usr/lib/kiboto",
    "/usr/share/plymouth",
    "/usr/share/fonts",
    "/usr/share/initramfs-tools",
    "/var/lib/kiboto-brand",
)
UUID = re.compile(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|(?<=UUID=)[0-9A-F]{4}-[0-9A-F]{4}\b")

UNIT_ID = re.compile(r"[0-9a-f]{8}(\\x2d[0-9a-f]{4}){3}\\x2d[0-9a-f]{12}")  # as systemd writes one in a name

# What may differ, as "kind path" patterns (whole), and why.
# Each machine's own: both have it, with other content. On one of them only, it is a fault.
OWN = {
    r"file /etc/(\.updated|adjtime|machine-id|shadow-?)": "the machine's own ids, password and clock",
    r"file /etc/ssh/ssh_host_\w+(\.pub)?": "the machine's own SSH keys",
    r"file /etc/kiboto/(admin-verifiers\.(json|seeded)|second-steps\.seeded|managed|keys/.*)": "Kiboto's own keys and marks",
    r"file /etc/(issue|motd)\.d/kiboto(\.issue)?": "the code for the first sign-in",
    r"(file |boot \w+)/etc/lvm/backup/.*": "LVM's note of the disk, with its ids and the time",
    r"file /boot/(initrd\.img-.*|grub/(x86_64-efi/(core|grub)\.efi|i386-pc/core\.img|grubenv))": "packed or binary, with the disk's id in it (the start-up file is compared by its content, below)",
}
# Known and harmless: the same packages, set up in another order or from another list (ADR 0027)
EXPECTED = {
    r"file /etc/(gshadow-?|locale\.gen|ca-certificates\.conf|ssl/certs/ca-certificates\.crt)": "the same entries in another order",
    r"file /etc/emacs/site-start\.d/50dictionaries-common\.el|link /etc/dictionaries-common/.*"
    r"|diversion .* by dictionaries-common|package (dictionaries-common|emacsen-common|i(american|british|english-common|spell)|wamerican)": "the spelling dictionaries, which the image leaves out",
    r"package laptop-detect": "asked by Debian's installer alone, and left out of the image",
    r"file /etc/console-setup/cached_Uni2-Fixed16\.psf\.gz": "the console's font from before Kiboto's, unused",
    r"link /etc/systemd/system/timers\.target\.wants/apt-daily(-upgrade)?\.timer": "/lib and /usr/lib: the same file",
    r"package (firmware-.*|atmel-firmware)|file /etc/pcmcia/atmel\.conf|boot .*/firmware/.*": "network cards' firmware, which only the image has",
    # written by Debian's plymouth hook at each build of the start-up file, with the time of its own work
    # folders in them; the fonts they list are compared
    r"boot .*/var/cache/fontconfig/[0-9a-f]{32}-le64\.cache-\d+": "the splash's font index, made new at each build",
}


def digest(path: str) -> str:
    with open(path, "rb") as f:
        text = f.read()
    return hashlib.sha256(UUID.sub(b"an-id", text)).hexdigest()


def tree(kind: str, top: str, under: str = "") -> list[str]:
    out = []
    for here, folders, names in os.walk(top):
        for name in sorted(names) + [d for d in folders if os.path.islink(os.path.join(here, d))]:
            path = os.path.join(here, name)
            shown = path[len(under) :].lstrip("/") if under else path
            if os.path.islink(path):
                out.append(f"{'link' if kind == 'file' else kind} {shown}\t{os.readlink(path)}")
            elif os.path.isfile(path):
                st = os.stat(path)
                mode = f" {st.st_mode & 0o7777:o} {st.st_uid}:{st.st_gid}" if kind == "file" else ""
                out.append(f"{kind} {shown}\t{digest(path)}{mode}")
    return out


def said(*command: str) -> list[str]:
    done = subprocess.run(command, capture_output=True, text=True, check=True)  # noqa: S603
    return done.stdout.splitlines()


def facts() -> int:
    out = [line for place in PLACES for line in tree("file", place)]
    out += [f"diversion {line}\tyes" for line in said("dpkg-divert", "--list")]
    out += [f"package {line}" for line in said("dpkg-query", "-W", "-f=${Package}\\t${Version} ${db:Status-Abbrev}\\n")]
    for line in said("systemctl", "list-unit-files", "--no-legend", "--plain"):
        unit, state, *_ = line.split()
        out.append(f"unit {UNIT_ID.sub('an-id', unit)}\t{state}")
    with tempfile.TemporaryDirectory(dir="/var/tmp") as work:  # noqa: S108
        said("unmkinitramfs", f"/boot/initrd.img-{os.uname().release}", work)
        out += tree("boot", work, work)
    print("\n".join(sorted(out)))
    return 0


def read(path: str) -> dict[str, str]:
    with open(path, encoding="utf-8") as f:
        return dict(line.rstrip("\n").split("\t", 1) for line in f if "\t" in line)


def compare(theirs: str, ours: str) -> int:
    a, b = read(theirs), read(ours)
    # a list that is short or lacks a part would pass for "nothing differs"
    for name, got in ((theirs, a), (ours, b)):
        for need in ("file /boot/grub/grub.cfg", "file /etc/grub.d/10_linux", "unit ssh.service", "package systemd"):
            if need not in got:
                print(f"{name} does not say anything about: {need}")
                return 1
        if not any(k.startswith("boot ") and k.endswith("/plymouth/themes/kiboto/kiboto.script") for k in got):
            print(f"{name}: the splash is not in the start-up file")
            return 1
    # the image holds Debian of its pinned moment: once Debian has newer packages, the rest says nothing
    newer = [k for k in sorted(a.keys() & b.keys()) if k.startswith("package ") and a[k] != b[k]]
    if newer:
        print(f"{len(newer)} packages of another version: move packaging/image/os-image/snapshot, then compare again")
        print("\n".join(f"{k}: {a[k]}, on the image-based one {b[k]}" for k in newer))
        return 1
    differ = [k for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)]
    odd, known = [], dict.fromkeys([*OWN.values(), *EXPECTED.values()], 0)
    for k in differ:
        may = {**OWN, **EXPECTED} if k in a and k in b else EXPECTED
        why = next((reason for pattern, reason in may.items() if re.fullmatch(pattern, k)), None)
        if why is None:
            odd.append(k)
        else:
            known[why] += 1
    for why, n in known.items():
        if n:
            print(f"expected, {n}: {why}")
    for k in odd:
        how = "only on the release's" if k not in b else "only on the image-based one" if k not in a else "differs"
        print(f"{how}: {k}")
    print(f"{len(a.keys() & b.keys())} on both, {len(differ) - len(odd)} differ as expected, {len(odd)} not expected")
    return 1 if odd else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["facts"]:
        sys.exit(facts())
    if len(sys.argv) == 4 and sys.argv[1] == "compare":
        sys.exit(compare(sys.argv[2], sys.argv[3]))
    sys.exit(__doc__)
