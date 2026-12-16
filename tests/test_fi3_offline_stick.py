"""A faster Kiboto OS install, ADR 0027 option 4: everything on the stick. A release's install image
carries Debian's own packages for the install with Debian's signed lists of the same moment, the
native bundle and the image's signature. Debian's installer and Kiboto's first start take Debian's
packages from there, checked with Debian's keys like Debian's servers (never [trusted=yes]); a stick
without them, or whose lists do not pass, installs from the network as before; afterwards the
machine's package sources are Debian's servers, as before."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
INSTALL = (ROOT / "packaging" / "install.sh").read_text(encoding="utf-8")
STICK = ROOT / "packaging" / "image" / "stick-source.sh"
LATE = (ROOT / "packaging" / "image" / "late.sh").read_text(encoding="utf-8")
POOL = ROOT / "scripts" / "offline_pool.sh"
SIGNATURE = ROOT / "scripts" / "offline_signature.sh"
ISO_CHECK = (ROOT / "scripts" / "iso_install_check.sh").read_text(encoding="utf-8")
RELEASE_IMAGE = (ROOT / "scripts" / "build_release_image.sh").read_text(encoding="utf-8")
KEYS = "/usr/share/keyrings/debian-archive-keyring.gpg"
SUITES = {
    "trixie": "debian/dists/trixie",
    "trixie-updates": "debian/dists/trixie-updates",
    "trixie-security": "debian-security/dists/trixie-security",
}


def _fn(name: str) -> str:
    start = INSTALL.index(name + "() {")
    return INSTALL[start : INSTALL.index("\n}\n", start) + 3]


def _stub(bin_: Path, name: str, body: str) -> None:
    bin_.mkdir(exist_ok=True)
    (bin_ / name).write_text("#!/bin/sh\n" + body)
    (bin_ / name).chmod(0o755)


def _env(bin_: Path, **extra: str) -> dict:
    return {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", **extra}


def _medium(at: Path, suites=SUITES) -> Path:
    for path in suites.values():
        (at / path).mkdir(parents=True, exist_ok=True)
        (at / path / "InRelease").write_text("signed by Debian\n")
    (at / "debian" / "pool" / "main" / "z").mkdir(parents=True, exist_ok=True)
    (at / "debian" / "pool" / "main" / "z" / "zfs-dkms_2.3_all.deb").write_bytes(b"deb")
    return at


# --- Debian's installer (packaging/image/stick-source.sh) --------------------------------------------


def _stick(tmp_path: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    bin_ = tmp_path / "bin"
    _stub(bin_, "logger", "exit 0\n")
    return subprocess.run(["sh", str(STICK), *args], capture_output=True, text=True, env=_env(bin_, **env), check=False)


def test_the_installer_offers_the_mediums_packages_only_when_debians_lists_are_on_it(tmp_path):
    installer = tmp_path / "installer"
    medium = _medium(tmp_path / "cdrom")
    done = _stick(tmp_path, "hooks", KIBOTO_INSTALLER_ROOT=str(installer), KIBOTO_MEDIUM=str(medium))
    assert done.returncode == 0, done.stderr
    gen = installer / "usr/lib/apt-setup/generators/05kiboto-stick"
    assert os.access(gen, os.X_OK)
    assert 'exec sh /usr/lib/kiboto-stick-source.sh generator "$1"' in gen.read_text()
    assert (installer / "usr/lib/kiboto-stick-source.sh").read_bytes() == STICK.read_bytes()

    # a stick without Debian's security list (or none at all): the installer as before
    for missing in ("trixie-security", None):
        other = tmp_path / f"other-{missing}"
        suites = {k: v for k, v in SUITES.items() if k != missing} if missing else {}
        bare = _medium(tmp_path / f"cd-{missing}", suites)
        done = _stick(tmp_path, "hooks", KIBOTO_INSTALLER_ROOT=str(other), KIBOTO_MEDIUM=str(bare))
        assert done.returncode == 0 and not other.exists()


def test_the_generator_copies_the_packages_and_offers_them_first_signed_by_debian(tmp_path):
    medium = _medium(tmp_path / "cdrom")
    target = tmp_path / "target"
    listed = target / "tmp-sources"
    target.mkdir()
    listed.write_text("deb http://deb.debian.org/debian trixie main\n")
    done = _stick(tmp_path, "generator", str(listed), KIBOTO_MEDIUM=str(medium), ROOT=str(target))
    assert done.returncode == 0, done.stderr
    copied = target / "var/cache/kiboto/offline"
    assert (copied / "debian/pool/main/z/zfs-dkms_2.3_all.deb").read_bytes() == b"deb"
    assert not (target / "var/cache/kiboto/offline.part").exists()
    lines = [x for x in listed.read_text().splitlines() if x.startswith("deb ")]
    assert len(lines) == 4  # Debian's own first line stays
    ours = lines[1:]
    assert all(f"signed-by={KEYS}" in x and "trusted" not in x for x in ours)
    assert all("file:/var/cache/kiboto/offline/" in x for x in ours)  # as the new system sees it
    assert "check-valid-until" not in ours[0]  # the main part's list has no end date
    assert "check-valid-until=no" in ours[1] and " trixie-updates " in ours[1]
    assert "check-valid-until=no" in ours[2] and "/debian-security trixie-security " in ours[2]

    # apt-setup may run it again (a second verify): the folder is not copied twice, lines are added
    (medium / "debian/pool/main/z/zfs-dkms_2.3_all.deb").write_bytes(b"changed")
    assert _stick(tmp_path, "generator", str(listed), KIBOTO_MEDIUM=str(medium), ROOT=str(target)).returncode == 0
    assert (copied / "debian/pool/main/z/zfs-dkms_2.3_all.deb").read_bytes() == b"deb"


def _sources(target: Path, text: str) -> Path:
    listed = target / "etc/apt/sources.list"
    listed.parent.mkdir(parents=True, exist_ok=True)
    listed.write_text(text)
    return listed


OURS = (
    "# Kiboto's install medium: Debian's packages\n"
    f"deb [signed-by={KEYS} by-hash=no lang=none] file:/var/cache/kiboto/offline/debian trixie main\n"
    f"deb [signed-by={KEYS} by-hash=no lang=none check-valid-until=no] file:/var/cache/kiboto/offline/debian-security trixie-security main\n"
)
DEBIANS = "deb http://deb.debian.org/debian/ trixie main contrib\ndeb http://security.debian.org/debian-security trixie-security main\n"


def test_at_the_end_the_mediums_lines_go_and_debians_servers_stay(tmp_path):
    target = tmp_path / "target"
    listed = _sources(target, OURS + DEBIANS)
    done = _stick(tmp_path, "late", KIBOTO_TARGET=str(target))
    assert done.returncode == 0, done.stderr
    assert listed.read_text() == DEBIANS
    log = (target / "var/log/kiboto-install-medium.log").read_text()
    assert "installer used the install medium's packages" in log


def test_lines_apt_setup_refused_are_said_and_go_with_its_comment(tmp_path):
    target = tmp_path / "target"
    refused = "".join(
        "# Line commented out by installer because it failed to verify:\n#" + x + "\n"
        for x in OURS.splitlines()
        if x.startswith("deb ")
    )
    listed = _sources(target, "# Kiboto's install medium: Debian's packages\n" + refused + DEBIANS)
    assert _stick(tmp_path, "late", KIBOTO_TARGET=str(target)).returncode == 0
    assert listed.read_text() == DEBIANS
    log = (target / "var/log/kiboto-install-medium.log").read_text()
    assert "did not use the install medium's packages" in log


def test_an_install_without_the_mediums_lines_is_left_as_it_is(tmp_path):
    target = tmp_path / "target"
    listed = _sources(target, DEBIANS)
    assert _stick(tmp_path, "late", KIBOTO_TARGET=str(target)).returncode == 0
    assert listed.read_text() == DEBIANS and not (target / "var/log").exists()
    assert _stick(tmp_path, "bogus").returncode == 2


def test_the_image_and_both_install_entries_carry_the_step():
    for name in ("preseed.cfg", "preseed-mirror-luks.cfg"):
        text = (ROOT / "packaging" / "image" / name).read_text(encoding="utf-8")
        early = next(x for x in text.splitlines() if x.startswith("d-i preseed/early_command"))
        assert early.endswith(
            "sh /cdrom/kiboto/boot-files.sh hooks || true; sh /cdrom/kiboto/stick-source.sh hooks || true"
        )
    build = (ROOT / "packaging" / "image" / "build-image.sh").read_text(encoding="utf-8")
    assert '-map "$work/stick-source.sh" /kiboto/stick-source.sh' in build
    # the lines go before the install ends; the folder is copied once (the generator already did)
    assert LATE.index("sh /cdrom/kiboto/stick-source.sh late") < LATE.index("sh /cdrom/kiboto/boot-files.sh now")
    assert "[ ! -d /target/var/cache/kiboto/offline ]" in LATE


# --- Kiboto's first start (packaging/install.sh) -----------------------------------------------------


def _first_start(tmp_path: Path, off: Path, stick_ok: bool = True) -> tuple[subprocess.CompletedProcess, Path]:
    """The package source step of packages(), with apt-get recording what it is asked."""
    bin_ = tmp_path / "bin"
    calls = tmp_path / "calls"
    _stub(
        bin_,
        "apt-get",
        f'printf "%s\\n" "$*" >> {calls}\ncase "$*" in *sourceparts=-*) exit {0 if stick_ok else 100} ;; esac\n',
    )
    etc = tmp_path / "etc-apt"
    (etc / "sources.list.d").mkdir(parents=True, exist_ok=True)
    (etc / "sources.list").write_text("deb http://deb.debian.org/debian trixie main contrib\n")
    (etc / "sources.list.d" / "debian.sources").write_text("Types: deb\n")
    body = _fn("packages")
    step = body[body.index("  contrib_sources\n") : body.index("  # apt-get update reports")]
    script = (
        _fn("say")
        + f"APT_FROM=''\nAPT_ETC={etc}\nSTICK_LIST={tmp_path}/medium.sources\nSTICK_PARTS={tmp_path}/medium.d\n"
        + "contrib_sources() { :; }\nat_exit() { :; }\n"
        + _fn("apt_get")
        + _fn("stick_sources")
        + _fn("stick_done")
        + f"KIBOTO_OFFLINE_CACHE={off}\n"
        + step
        + 'echo "APT_FROM=$APT_FROM"\n'
    )
    done = subprocess.run(
        ["sh", "-c", script], capture_output=True, text=True, env=_env(bin_), cwd=tmp_path, check=False
    )
    return done, calls


def test_with_the_mediums_packages_apt_reads_them_first_signed_by_debian(tmp_path):
    off = _medium(tmp_path / "offline")
    done, calls = _first_start(tmp_path, off)
    assert done.returncode == 0, done.stderr
    asked = calls.read_text().splitlines()
    # the medium alone first, then with the machine's own sources after it
    assert len(asked) == 2 and asked[0].endswith(
        "-o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=false update -qq"
    )
    assert f"Dir::Etc::sourcelist={tmp_path}/medium.sources" in asked[0]
    assert asked[1] == (
        f"-o DPkg::Lock::Timeout=600 -o Dir::Etc::sourcelist={tmp_path}/medium.sources "
        f"-o Dir::Etc::sourceparts={tmp_path}/medium.d update -qq"
    )
    assert "APT_FROM=-o Dir::Etc::sourcelist=" in done.stdout
    assert "from the install medium, checked with Debian's keys" in done.stdout
    medium = (tmp_path / "medium.sources").read_text()
    assert "trusted" not in medium and medium.count(f"Signed-By: {KEYS}") == 3
    assert medium.count("Check-Valid-Until: no") == 2  # updates and security only
    for suite, path in SUITES.items():
        top, _, _ = path.partition("/dists/")
        assert f"URIs: file:{off}/{top}\nSuites: {suite}\n" in medium
    # the machine's own sources come along, after the medium's
    assert (tmp_path / "medium.d" / "machine.list").read_text().startswith("deb http://deb.debian.org")
    assert (tmp_path / "medium.d" / "debian.sources").exists()


def test_a_medium_whose_lists_do_not_pass_is_not_used_at_all(tmp_path):
    off = _medium(tmp_path / "offline")
    done, calls = _first_start(tmp_path, off, stick_ok=False)
    assert done.returncode == 0, done.stderr
    asked = calls.read_text().splitlines()
    assert asked[-1] == "-o DPkg::Lock::Timeout=600 update -qq"  # Debian's servers, as before
    assert done.stdout.rstrip().endswith("APT_FROM=")
    assert "did not pass apt's checks against Debian's keys" in done.stdout
    assert not (tmp_path / "medium.sources").exists() and not (tmp_path / "medium.d").exists()


@pytest.mark.parametrize("where", ["none", "partial", "relative", "odd"])
def test_without_the_mediums_lists_the_first_start_is_todays(tmp_path, where):
    if where == "none":
        off = tmp_path / "nothing"
    elif where == "partial":
        off = _medium(tmp_path / "offline", {"trixie": SUITES["trixie"]})
    elif where == "relative":
        off = Path("offline")
        _medium(tmp_path / "offline")
    else:
        off = _medium(tmp_path / "off line")
    done, calls = _first_start(tmp_path, Path(f"'{off}'"))
    assert done.returncode == 0, done.stderr
    assert calls.read_text().splitlines() == ["-o DPkg::Lock::Timeout=600 update -qq"]
    assert done.stdout.rstrip().endswith("APT_FROM=") and not (tmp_path / "medium.sources").exists()


def _count(tmp_path: Path, uris: str, apt_from: str = "-o x=y") -> str:
    bin_ = tmp_path / "bin"
    _stub(bin_, "apt-get", f'printf "%s\\n" "$*" > {tmp_path}/asked\nprintf "%b" "{uris}"\n')
    script = _fn("say") + _fn("apt_get") + _fn("stick_count") + f"APT_FROM='{apt_from}'\nstick_count zfs-dkms tgt\n"
    done = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=_env(bin_), check=True)
    return done.stdout


def test_the_first_start_says_how_many_packages_came_from_where(tmp_path):
    uris = (
        "'file:/var/cache/kiboto/offline/debian/pool/main/z/zfs-dkms_2.3_all.deb' zfs-dkms_2.3_all.deb 1 SHA256:aa\\n"
        "'file:/var/cache/kiboto/offline/debian/pool/main/t/tgt_1_amd64.deb' tgt_1_amd64.deb 1 SHA256:bb\\n"
        "'http://deb.debian.org/debian/pool/main/s/x_1_amd64.deb' x_1_amd64.deb 1 SHA256:cc\\n"
    )
    assert _count(tmp_path, uris) == "Debian's packages: 2 from the install medium, 1 from the network.\n"
    assert "--print-uris" in (tmp_path / "asked").read_text()
    assert _count(tmp_path, uris.replace("http://deb.debian.org/debian", "file:/x")) == (
        "Debian's packages: 3 from the install medium, 0 from the network.\n"
    )
    assert _count(tmp_path, uris, apt_from="") == ""  # no medium: nothing said


def test_the_medium_serves_the_whole_first_start_and_goes_after_the_network_move():
    body = _fn("packages")
    assert body.index("stick_count $(missing") < body.index('apt_get install -y -qq --no-install-recommends "$headers"')
    assert "apt-cache $APT_FROM policy zfs-dkms" in body
    first = INSTALL[INSTALL.index('FIRST_START="') :].split('"')[1].split()
    tools = INSTALL[INSTALL.index('TOOLS="') :].split('"')[1].split()
    # every package the first start installs by name is in what the image carries
    assert "systemd-resolved" in first + tools
    # ZFS is added when it is first needed (ADR 0027): neither installed nor carried by the image
    for name in ("linux-headers-amd64", "zfs-dkms", "zfsutils-linux", "zfs-zed"):
        assert name not in first + tools
    assert "systemd-resolved" in _fn("network_to_networkd")
    for flow in (
        "network_to_networkd; stick_done; say_where; initramfs_now; release_debian_jobs",
        "network_to_networkd; stick_done; say_where; initramfs_now\n",
    ):
        assert flow in INSTALL
    # the old unsigned source is gone
    for old in ("OFFLINE_APT_LIST", "KIBOTO_OFFLINE_ONLY", "[trusted=yes] file"):
        assert old not in INSTALL


def test_the_first_start_waits_briefly_for_the_network_with_debians_lists_on_the_medium(tmp_path):
    first = LATE[LATE.index("cat > /target/root/kiboto-firstboot.sh") :]
    wait = first[first.index("i=0\nwait=60") : first.index("rm -f /run/kiboto-install.rc")]
    wait = wait[: wait.index("; done\n") + 7]
    bin_ = tmp_path / "bin"
    _stub(bin_, "getent", "exit 2\n")
    _stub(bin_, "sleep", f"echo x >> {tmp_path}/slept\n")
    for lists, sleeps in ((True, 10), (False, 60)):
        off = tmp_path / f"off-{lists}"
        (tmp_path / "slept").unlink(missing_ok=True)
        if lists:
            _medium(off)
        script = (
            wait.replace("OFF=/var/cache/kiboto/offline", f"OFF={off}") + 'echo "cache=${KIBOTO_OFFLINE_CACHE:-}"\n'
        )
        done = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=_env(bin_), check=True)
        assert len((tmp_path / "slept").read_text().split()) == sleeps
        assert done.stdout.strip() == (f"cache={off}" if lists else "cache=")


# --- the image's build: scripts/offline_pool.sh ------------------------------------------------------

DEBIAN = "http://deb.debian.org/debian"
SECURITY = "http://security.debian.org/debian-security"
INDEX = b"Debian's Packages.xz"
INDEX_SUM = hashlib.sha256(INDEX).hexdigest()

APT_GET = r"""#!/usr/bin/env python3
import os, re, shutil, sys
conf = open(os.environ["APT_CONFIG"]).read()
def get(key):
    return re.search(r'^%s "([^"]*)";' % re.escape(key), conf, re.M).group(1)
args = sys.argv[1:]
log = os.environ["STUB_LOG"]
with open(log, "a") as f:
    f.write(" ".join(args) + "\n")
sources = open(get("Dir::Etc::sourcelist")).read()
medium = "file:" in sources
if "update" in args:
    if medium:
        sys.exit(int(os.environ.get("STUB_MEDIUM_FAILS", "0")))
    lists = get("Dir::State::lists")
    for name in ("deb.debian.org_debian_dists_trixie", "deb.debian.org_debian_dists_trixie-updates",
                 "security.debian.org_debian-security_dists_trixie-security"):
        open(os.path.join(lists, name + "_InRelease"), "w").write(os.environ["STUB_INRELEASE"])
    for name in os.listdir(os.environ["STUB_LISTS"]):
        shutil.copy(os.path.join(os.environ["STUB_LISTS"], name), lists)
    sys.exit(0)
if "indextargets" in args:
    lists = get("Dir::State::lists")
    for name in sorted(os.listdir(os.environ["STUB_LISTS"])):
        print(os.path.join(lists, name))
    sys.exit(0)
if "--print-uris" in args:
    if medium:
        out = os.environ["STUB_OUT"]
        for line in open(os.environ["STUB_URIS"]):
            uri, store = line.split()[:2]
            uri = uri.strip("'").replace(os.environ["STUB_DEBIAN"] + "/", "file:" + out + "/debian/")
            uri = uri.replace(os.environ["STUB_SECURITY"] + "/", "file:" + out + "/debian-security/")
            print("'%s' %s 1 SHA256:00" % (uri, store))
        sys.exit(0)
    if os.environ.get("STUB_STANDARD_CONFLICTS") and "less" in args:
        print("E: Unable to correct problems, you have held broken packages.", file=sys.stderr)
        sys.exit(100)
    sys.stdout.write(open(os.environ["STUB_URIS"]).read())
    sys.exit(0)
if "--download-only" in args:
    archives = get("Dir::Cache::archives")
    for name in os.listdir(os.environ["STUB_DEBS"]):
        shutil.copy(os.path.join(os.environ["STUB_DEBS"], name), archives)
    sys.exit(0)
sys.exit("unexpected: %s" % args)
"""

APT_HELPER = r"""#!/bin/sh
echo "apt-helper $*" >> "$STUB_LOG"
case $1 in
  cat-file) cat "$2" ;;
  download-file) printf '%s' "$STUB_INDEX" > "$3" ;;
esac
"""

PACKAGES = """Package: libc6
Priority: required
Architecture: amd64

Package: less
Priority: standard
Architecture: amd64

Package: ifupdown
Priority: important
Architecture: amd64

Package: firmware-x
Priority: optional
Architecture: all
Filename: pool/non-free-firmware/f/firmware-x/firmware-x_1_all.deb
SHA256: 1111111111111111111111111111111111111111111111111111111111111111
"""


def _inrelease() -> str:
    lines = "".join(
        f" {INDEX_SUM} {len(INDEX)} {c}/binary-amd64/Packages.xz\n" for c in ("main", "contrib", "non-free-firmware")
    )
    return f"-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\nOrigin: Debian\nSHA256:\n{lines}-----BEGIN PGP SIGNATURE-----\nx\n"


LISTS = {  # apt's own names for the lists of each part
    DEBIAN: "deb.debian.org_debian_dists_trixie_main_binary-amd64_Packages",
    SECURITY: "security.debian.org_debian-security_dists_trixie-security_main_binary-amd64_Packages",
}


def _lists(stub: Path, debs: dict[str, tuple[str, bytes]], unlisted: tuple[str, ...]) -> None:
    """Debian's Packages lists as apt keeps them: each package's path in its archive and SHA-256."""
    (stub / "lists").mkdir()
    text = {DEBIAN: PACKAGES, SECURITY: ""}
    for store, (uri, data) in debs.items():
        base = next((b for b in LISTS if uri.startswith(b + "/")), None)
        if base is None or store in unlisted:
            continue
        path = uri[len(base) + 1 :].replace("%2b", "+")
        text[base] += (
            f"\nPackage: {store.split('_')[0]}\nFilename: {path}\nSize: {len(data)}\n"
            f"SHA256: {hashlib.sha256(data).hexdigest()}\n"
        )
    for base, name in LISTS.items():
        (stub / "lists" / name).write_text(text[base])


def _pool(
    tmp_path: Path,
    debs: dict[str, tuple[str, bytes]],
    netinst: list[str] | None = None,
    apt_hash=lambda data: "SHA256:" + hashlib.sha256(data).hexdigest(),
    unlisted: tuple[str, ...] = (),
    **env: str,
):
    """offline_pool.sh against a stubbed apt: debs is {apt's archive name: (URI, file)}; apt_hash is
    the checksum apt prints for a package, unlisted the packages no Debian list names."""
    stub = tmp_path / "stub"
    (stub / "debs").mkdir(parents=True)
    (stub / "bin").mkdir()
    (stub / "bin" / "apt-get").write_text(APT_GET)
    (stub / "apt-helper").write_text(APT_HELPER)
    for f in ((stub / "bin" / "apt-get"), (stub / "apt-helper")):
        f.chmod(0o755)
    uris = ""
    for store, (uri, data) in debs.items():
        (stub / "debs" / store).write_bytes(data)
        uris += f"'{uri}' {store} {len(data)} {apt_hash(data)}\n"
    (stub / "uris").write_text(uris)
    _lists(stub, debs, unlisted)
    args = ["sh", str(POOL), str(tmp_path / "out")]
    if netinst is not None:
        (stub / "netinst").write_text("".join(x + "\n" for x in netinst))
        args.append(str(stub / "netinst"))
    run_env = {
        **os.environ,
        "PATH": f"{stub / 'bin'}:{os.environ['PATH']}",
        "KIBOTO_POOL_HERE": "1",
        "KIBOTO_APT_HELPER": str(stub / "apt-helper"),
        "STUB_LOG": str(stub / "log"),
        "STUB_INRELEASE": _inrelease(),
        "STUB_LISTS": str(stub / "lists"),
        "STUB_URIS": str(stub / "uris"),
        "STUB_DEBS": str(stub / "debs"),
        "STUB_OUT": str(tmp_path / "out"),
        "STUB_DEBIAN": DEBIAN,
        "STUB_SECURITY": SECURITY,
        "STUB_INDEX": INDEX.decode(),
        **env,
    }
    done = subprocess.run(args, capture_output=True, text=True, env=run_env, check=False)
    return done, tmp_path / "out", (stub / "log").read_text() if (stub / "log").exists() else ""


DEBS = {
    "zfs-dkms_2.3.2-2_all.deb": (f"{DEBIAN}/pool/contrib/z/zfs-linux/zfs-dkms_2.3.2-2_all.deb", b"zfs"),
    "libc6_2.41-12_amd64.deb": (f"{DEBIAN}/pool/main/g/glibc/libc6_2.41-12_amd64.deb", b"libc"),
    "less_668-1_amd64.deb": (f"{DEBIAN}/pool/main/l/less/less_668-1_amd64.deb", b"less"),
    "linux-image-6.12.9-amd64_6.12.9-1_amd64.deb": (
        f"{SECURITY}/pool/updates/main/l/linux-signed-amd64/linux-image-6.12.9-amd64_6.12.9-1_amd64.deb",
        b"kernel",
    ),
    "libstdc++6_14.2.0-19_amd64.deb": (f"{DEBIAN}/pool/main/g/gcc-14/libstdc%2b%2b6_14.2.0-19_amd64.deb", b"c++"),
    # a security fix: debian-security's own layout (pool/updates/...), its version escaped in the URI
    "libc6_2.41-12+deb13u6_amd64.deb": (
        f"{SECURITY}/pool/updates/main/g/glibc/libc6_2.41-12%2bdeb13u6_amd64.deb",
        b"libc fixed",
    ),
}


def test_the_pool_holds_debians_packages_and_lists_in_debians_layout(tmp_path):
    done, out, log = _pool(tmp_path, DEBS)
    assert done.returncode == 0, done.stderr + done.stdout
    for uri, data in DEBS.values():
        top = "debian-security" if uri.startswith(SECURITY) else "debian"
        rel = uri.split("/pool/", 1)[1].replace("%2b", "+")
        assert (out / top / "pool" / rel).read_bytes() == data
    for path in SUITES.values():
        assert (out / path / "InRelease").read_text() == _inrelease()  # Debian's own, as signed
        for comp in ("main", "contrib", "non-free-firmware"):
            assert (out / path / comp / "binary-amd64" / "Packages.xz").read_bytes() == INDEX
    # fetched by the checksum Debian's signed list names, from Debian's servers
    assert f"download-file {DEBIAN}/dists/trixie-updates/main/binary-amd64/by-hash/SHA256/{INDEX_SUM}" in log
    assert f"download-file {SECURITY}/dists/trixie-security/contrib/binary-amd64/by-hash/SHA256/{INDEX_SUM}" in log
    asked = [x for x in log.splitlines() if "--print-uris" in x]
    # Kiboto's first start, the installer's own, and Debian's standard system, in one go
    for name in (
        "mokutil",
        "systemd-resolved",
        "tgt",
        "linux-image-amd64",
        "shim-signed",
        "less",
        "plymouth",
    ):
        assert f" {name} " in f" {asked[0]} "
    assert " firmware-x " not in f" {asked[0]} "  # optional: not Debian's standard system
    for name in ("zfs-dkms", "zfsutils-linux", "linux-headers-amd64"):  # ZFS comes when first needed (ADR 0027)
        assert f" {name} " not in f" {asked[0]} "
    # and read back as the machine reads it, before the build goes on
    assert asked[-1].split()[:4] == ["-q", "-y", "install", "--print-uris"]
    assert "Debian's packages on the install image: 6 files" in done.stdout


def test_packages_debians_image_installs_itself_are_not_carried_twice(tmp_path):
    netinst = ["libc6_2.41-12_amd64.deb", "less_668-1_amd64.deb", "linux-image-6.12.9-amd64_6.12.9-1_amd64.deb"]
    done, out, _ = _pool(tmp_path, DEBS, netinst=netinst)
    assert done.returncode == 0, done.stderr + done.stdout
    assert not (out / "debian/pool/main/g/glibc/libc6_2.41-12_amd64.deb").exists()  # required
    assert not (out / "debian-security/pool/updates/main/l/linux-signed-amd64").exists()  # the kernel
    assert (out / "debian/pool/main/l/less/less_668-1_amd64.deb").exists()  # standard: kept
    assert "(2 left out: already on Debian's own image)" in done.stdout


def test_when_debians_standard_system_does_not_resolve_kibotos_packages_still_go_on(tmp_path):
    done, out, log = _pool(tmp_path, DEBS, STUB_STANDARD_CONFLICTS="1")
    assert done.returncode == 0, done.stderr + done.stdout
    assert "only Kiboto's and the installer's own go on the image" in done.stdout
    second = [x for x in log.splitlines() if "--print-uris" in x][1]
    assert " less " not in f" {second} " and " systemd-resolved " in f" {second} " and " mokutil " in f" {second} "


@pytest.mark.parametrize(
    ("debs", "why"),
    [
        ({"x_1_all.deb": ("http://example.org/debian/pool/main/x/x_1_all.deb", b"x")}, "not from Debian"),
        ({"x_1_all.deb": (f"{DEBIAN}/pool/../../etc/x_1_all.deb", b"x")}, "an odd path in"),
        ({"x_1_all.deb": (f"{DEBIAN}/pool/main/x/x%20y_1_all.deb", b"x")}, "an odd path in"),
    ],
)
def test_the_pool_refuses_what_debians_lists_do_not_vouch_for(tmp_path, debs, why):
    done, out, _ = _pool(tmp_path, debs)
    assert done.returncode != 0 and why in done.stderr
    assert not list(out.glob("debian/pool/**/*.deb"))


def test_a_package_that_is_not_the_one_debian_names_stops_the_build(tmp_path):
    # apt's download stood in by other bytes than Debian's list names
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for store in DEBS:
        (elsewhere / store).write_bytes(b"changed")
    done, out, _ = _pool(tmp_path, DEBS, STUB_DEBS=str(elsewhere))
    assert done.returncode != 0 and "is not the package Debian's list names" in done.stderr


SECURITY_FIX = "debian-security/pool/updates/main/g/glibc/libc6_2.41-12+deb13u6_amd64.deb"


@pytest.mark.parametrize("given", ["sha256", "MD5Sum:0123", ""])
def test_each_package_takes_the_checksum_its_own_suites_list_names(tmp_path, given):
    """A security fix sits under debian-security/pool/updates/...: its checksum comes from the
    security suite's list, for that very path, whatever hash apt prints beside it."""

    def apt_hash(data: bytes) -> str:
        return "SHA256:" + hashlib.sha256(data).hexdigest() if given == "sha256" else given

    done, out, _ = _pool(tmp_path, DEBS, apt_hash=apt_hash)
    assert done.returncode == 0, done.stderr + done.stdout
    assert (out / SECURITY_FIX).read_bytes() == b"libc fixed"
    assert (out / "debian/pool/main/g/glibc/libc6_2.41-12_amd64.deb").read_bytes() == b"libc"


def test_a_package_no_debian_list_names_stops_the_build(tmp_path):
    done, out, _ = _pool(tmp_path, DEBS, unlisted=("libc6_2.41-12+deb13u6_amd64.deb",))
    assert done.returncode != 0
    assert f"no checksum in the lists of Debian for {SECURITY_FIX}" in done.stderr
    assert not (out / SECURITY_FIX).exists()


def test_apt_and_debians_list_must_agree(tmp_path):
    done, out, _ = _pool(tmp_path, DEBS, apt_hash=lambda data: "SHA256:" + "0" * 64)
    assert done.returncode != 0 and "apt and the list of Debian disagree on" in done.stderr
    assert not list(out.glob("debian*/pool/**/*.deb"))


def test_a_pool_apt_does_not_take_back_stops_the_build(tmp_path):
    done, _, _ = _pool(tmp_path, DEBS, STUB_MEDIUM_FAILS="100")
    assert done.returncode != 0 and "apt does not take the folder as a package source" in done.stderr


def test_without_the_first_starts_list_nothing_goes_on_the_image(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "packaging" / "image").mkdir(parents=True)
    (repo / "scripts" / "offline_pool.sh").write_bytes(POOL.read_bytes())
    (repo / "packaging" / "install.sh").write_text('TOOLS="a b"\n')
    done = subprocess.run(
        ["sh", str(repo / "scripts" / "offline_pool.sh"), str(tmp_path / "out")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0 and "none are put on it" in done.stdout
    assert not (tmp_path / "out").exists()


def test_off_debian_the_pool_is_made_in_debians_own_container(tmp_path):
    bin_ = tmp_path / "bin"
    _stub(bin_, "docker", f'printf "%s\\n" "$@" > {tmp_path}/docker\n')
    _stub(bin_, "id", "echo 1000\n")
    (tmp_path / "netinst").write_text("a.deb\n")
    done = subprocess.run(
        ["sh", str(POOL), str(tmp_path / "out"), str(tmp_path / "netinst")],
        capture_output=True,
        text=True,
        env=_env(bin_),
        check=False,
    )
    assert done.returncode == 0, done.stderr
    argv = (tmp_path / "docker").read_text().splitlines()
    assert argv[:2] == ["run", "--rm"] and f"{ROOT}:/src:ro" in argv and f"{tmp_path}/out:/out" in argv
    assert f"{tmp_path}/netinst:/netinst.txt:ro" in argv and "KB_OWNER=1000:1000" in argv
    assert argv[-4:] == ["sh", "/src/scripts/offline_pool.sh", "/out", "/netinst.txt"]
    assert "debian:13" in argv


# --- the image's signature: scripts/offline_signature.sh ---------------------------------------------

IMAGE = "ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64


def _signature(tmp_path: Path, *args: str, docker: str) -> subprocess.CompletedProcess:
    bin_ = tmp_path / "bin"
    _stub(bin_, "docker", f'for a; do printf "%s\\000" "$a"; done > {tmp_path}/argv\n' + docker)
    return subprocess.run(["sh", str(SIGNATURE), *args], capture_output=True, text=True, env=_env(bin_), check=False)


def test_the_signature_is_written_only_once_the_images_own_check_passed(tmp_path):
    out = tmp_path / "kiboto-image.sigstore.json"
    done = _signature(tmp_path, IMAGE, str(out), docker='echo "{\\"bundle\\": 1}"\n')
    assert done.returncode == 0 and out.read_text() == '{"bundle": 1}\n'
    argv = (tmp_path / "argv").read_text().split("\0")
    assert argv[:5] == ["run", "--rm", "--entrypoint", "python3", IMAGE]
    assert argv[7:9] == ["sha256:" + "a" * 64, "1"]  # a version tag's only
    assert "verify_bundle(bundle, digest, verifier, tags_only)" in argv[6]

    assert _signature(tmp_path, IMAGE, str(out), "--main", docker="echo '{}'\n").returncode == 0
    assert (tmp_path / "argv").read_text().split("\0")[8] == "0"

    out.unlink()
    for docker in ("exit 1\n", ":\n"):  # the check failed, or nothing came back
        done = _signature(tmp_path, IMAGE, str(out), docker=docker)
        assert done.returncode == 1 and not out.exists() and not Path(f"{out}.part").exists()
    assert _signature(tmp_path, "ghcr.io/fr0styx/kiboto:latest", str(out), docker=":\n").returncode == 2


# --- the release and its check -----------------------------------------------------------------------


def test_the_release_image_carries_debians_packages_unless_told_not_to():
    assert 'if [ "${KIBOTO_OFFLINE_POOL:-1}" != 0 ]; then' in RELEASE_IMAGE
    pool = RELEASE_IMAGE.index('sh "$here/scripts/offline_pool.sh" "$offline" "$work/netinst-debs"')
    assert RELEASE_IMAGE.index("sha256sum -c --quiet") < pool < RELEASE_IMAGE.index("build-image.sh")
    assert "-find /pool -type f -name '*.deb'" in RELEASE_IMAGE
    assert 'echo "size: install image' in RELEASE_IMAGE


def test_the_release_puts_bundle_and_signature_on_the_stick():
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    steps = {s.get("name"): s for s in ci["jobs"]["create-release"]["steps"]}
    step = steps["Build the install image"]
    assert step["env"]["BUNDLE"] == "${{ steps.bundle.outputs.name }}"
    run = step["run"]
    assert 'cp "$BUNDLE" offline/' in run
    assert "sh scripts/offline_signature.sh" in run and "offline/kiboto-image.sigstore.json" in run
    assert 'KIBOTO_OFFLINE_DIR="$PWD/offline" sh scripts/build_release_image.sh' in run
    assert "::warning" in run  # no signature: the first start checks online, the release goes on
    assert "GITHUB_STEP_SUMMARY" in run


def test_the_install_image_check_runs_with_and_without_the_network():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "iso-check.yml").read_text(encoding="utf-8"))
    job = wf["jobs"]["iso"]
    assert "matrix.network" in job["name"] and job["strategy"]["fail-fast"] is False
    assert '["online","offline"]' in job["strategy"]["matrix"]["network"]
    on = wf.get("on", wf.get(True))
    assert on["workflow_dispatch"]["inputs"]["offline"]["type"] == "boolean"
    last = job["steps"][-1]
    assert last["env"]["NETWORK"] == "${{ matrix.network }}"
    assert "KB_ISO_OFFLINE=$offline" in last["run"]

    # no way out, but a router that answers: QEMU's restrict=on would hand out no router at all
    assert "restrict=on" not in ISO_CHECK.replace("QEMU's restrict=on", "")
    assert 'if [ "$OFFLINE_RUN" = 1 ]; then VM_NET="--network none"; fi' in ISO_CHECK
    assert "$VM_NET --device /dev/kvm" in ISO_CHECK
    assert 'sh "$HERE/scripts/offline_signature.sh" "$IMAGE" "$OFFLINE/kiboto-image.sigstore.json"' in ISO_CHECK
    assert "Debian's packages came from the stick, none from the network (path: stick)" in ISO_CHECK
    assert "Debian's packages for Kiboto came from: $came" in ISO_CHECK
    assert "the stick's package lines are gone, Debian's servers stay the package sources" in ISO_CHECK
    assert 'KIBOTO_OFFLINE_POOL="$POOL"' in ISO_CHECK
    assert "stick-source.sh NOTICE.txt; do" in ISO_CHECK


def test_the_check_reads_the_first_starts_count_line(tmp_path):
    """The check's pattern matches the line install.sh writes, for each mode."""
    line = _count(tmp_path, "'file:/x/a.deb' a.deb 1 SHA256:aa\\n'file:/x/b.deb' b.deb 1 SHA256:bb\\n").strip()
    offline = "packages: [1-9][0-9]* from the install medium, 0 from the network"
    assert subprocess.run(["grep", "-q", offline], input=line, text=True, check=False).returncode == 0
    online = _count(tmp_path, "'file:/x/a.deb' a.deb 1 SHA256:aa\\n'http://d/b.deb' b.deb 1 SHA256:bb\\n").strip()
    assert subprocess.run(["grep", "-q", offline], input=online, text=True, check=False).returncode == 1
    shown = "grep -o 'packages: [0-9]* from the install medium, [0-9]* from the network'"
    assert shown in ISO_CHECK
    assert subprocess.run(
        ["grep", "-o", shown.split("'")[1]], input=online, text=True, capture_output=True, check=False
    ).stdout


# --- Debian's installer must not take the stick's lists for the medium's own (apt-cdrom) -----------

XORRISO = r"""#!/bin/sh
while [ $# -gt 0 ]; do
  case $1 in
    -extract) mkdir -p "$(dirname "$3")"; : > "$3"; shift 3 ;;
    -map) printf '%s %s %s\n' "$3" "$2" "$(wc -c < "$2" | tr -d ' ')" >> "$XLOG"; shift 3 ;;
    *) shift ;;
  esac
done
"""


def test_apt_cdrom_does_not_look_into_kibotos_folder_on_the_image(tmp_path):
    """apt-setup's cdrom step (apt-cdrom add) searches the whole medium for package lists and took
    kiboto/offline's for the medium's own: it failed and Debian's installer stopped at a question
    ("apt configuration problem"). An empty .aptignr in /kiboto is apt-cdrom's mark to skip it."""
    bin_ = tmp_path / "bin"
    _stub(bin_, "xorriso", XORRISO.removeprefix("#!/bin/sh\n"))
    offline = tmp_path / "offline"
    _medium(offline)
    (tmp_path / "debian.iso").write_bytes(b"")
    done = subprocess.run(
        [
            "sh",
            str(ROOT / "packaging" / "image" / "build-image.sh"),
            str(tmp_path / "debian.iso"),
            "ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64,
            str(tmp_path / "out.iso"),
        ],
        capture_output=True,
        text=True,
        env=_env(bin_, XLOG=str(tmp_path / "maps"), KIBOTO_OFFLINE_DIR=str(offline)),
        check=False,
    )
    assert done.returncode == 0, done.stderr
    maps = {line.split()[0]: line.split()[1:] for line in (tmp_path / "maps").read_text().splitlines()}
    assert maps["/kiboto/.aptignr"][1] == "0"  # an empty file: only its name counts
    assert maps["/kiboto/offline"][0] == str(offline)  # and the stick's lists are under it


def _installer_log_part() -> str:
    return ISO_CHECK[
        ISO_CHECK.index("# Debian's installer's own log goes") : ISO_CHECK.index(
            "# Debian's packages go on the image only"
        )
    ]


def test_a_check_stopped_in_the_installer_shows_the_installers_log(tmp_path):
    src = tmp_path / "src" / "packaging" / "image"
    src.mkdir(parents=True)
    (src / "preseed.cfg").write_text("d-i preseed/early_command string sh /cdrom/kiboto/boot-files.sh hooks || true\n")
    (tmp_path / "answers.cfg").write_text("d-i partman/confirm boolean true\n")
    (tmp_path / "install.log").write_text("Configuring apt\n")
    (tmp_path / "syslog.log").write_text(
        "apt-setup: E: Failed to mount the cdrom\nuser-setup: passwd hash given\napt-setup: code ABCD-EFGH-IJKL\n"
    )
    script = (
        "say() { printf '%s\\n' \"$*\"; }\n"
        "hide() { sed 's/[A-Z0-9]\\{4\\}-[A-Z0-9]\\{4\\}-[A-Z0-9]\\{4\\}/(code not shown)/g'; }\n"
        f"SRC={tmp_path / 'src'}\nWORK={tmp_path}\n" + _installer_log_part() + "installer_log\n"
    )
    done = subprocess.run(["sh", "-c", script], capture_output=True, text=True, check=True)
    assert "Configuring apt" in done.stdout and "E: Failed to mount the cdrom" in done.stdout
    assert "passwd" not in done.stdout and "ABCD-EFGH-IJKL" not in done.stdout
    # the image's own first step stays, and the log goes to the second serial port in the background
    early = (tmp_path / "answers.cfg").read_text().splitlines()[-1]
    assert early.startswith("d-i preseed/early_command string sh /cdrom/kiboto/boot-files.sh hooks || true; (tail ")
    assert ">/dev/ttyS1" in early and early.endswith("&)")
    assert "-serial file:/vm/install.log -serial file:/vm/syslog.log" in ISO_CHECK
    assert ISO_CHECK.count("installer_log\n") + ISO_CHECK.count("installer_log;") >= 2


# --- the check without the network: SSH through the container, install.sh's own lines shown --------


def _relay() -> str:
    return ISO_CHECK[ISO_CHECK.index("<<'RELAY'\n") + 10 : ISO_CHECK.index("\nRELAY\n")]


def test_ssh_reaches_the_machine_through_the_containers_relay(tmp_path):
    """The offline machine's container has no network this machine could reach it by: ssh's
    ProxyCommand runs the relay inside the container, to QEMU's forwarded port on its loopback."""
    import socket
    import threading

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def echo():
        conn, _ = server.accept()
        with conn:
            while data := conn.recv(1024):
                conn.sendall(data.upper())

    threading.Thread(target=echo, daemon=True).start()
    relay = tmp_path / "relay.py"
    relay.write_text(_relay())
    done = subprocess.run(
        [sys.executable, str(relay), str(port)], input=b"ssh-2.0 hello\n", capture_output=True, timeout=20, check=False
    )
    server.close()
    assert done.returncode == 0 and done.stdout == b"SSH-2.0 HELLO\n"
    # nothing listening (the machine still starting): it ends at once, and ssh tries again
    gone = subprocess.run(
        [sys.executable, str(relay), str(port)], input=b"", capture_output=True, timeout=20, check=False
    )
    assert gone.returncode == 255 and gone.stderr == b""


def test_offline_ssh_goes_through_the_container(tmp_path):
    top = ISO_CHECK[ISO_CHECK.index('cat > "$WORK/relay.py"') : ISO_CHECK.index("failed=0\n")]
    script = (
        f"WORK={tmp_path}\nNAME=kb-iso-check-2250\nPORT=2250\nSSH='ssh -i k -p 2250 root@127.0.0.1'\n"
        + top
        + 'printf "%s\\n" "$SSH"\n'
    )
    for offline, proxied in (("1", True), ("0", False)):
        (tmp_path / "ssh_config").unlink(missing_ok=True)
        done = subprocess.run(
            ["sh", "-c", script],
            capture_output=True,
            text=True,
            env={**os.environ, "KB_ISO_OFFLINE": offline},
            check=True,
        )
        assert (tmp_path / "relay.py").read_text() == _relay() + "\n"
        if proxied:
            assert done.stdout.strip() == f"ssh -F {tmp_path}/ssh_config -i k -p 2250 root@127.0.0.1"
            assert (tmp_path / "ssh_config").read_text() == (
                "Host *\n  ProxyCommand docker exec -i kb-iso-check-2250 python3 /vm/relay.py 2250\n"
            )
        else:
            assert done.stdout.strip() == "ssh -i k -p 2250 root@127.0.0.1"
            assert not (tmp_path / "ssh_config").exists()


def test_a_failed_check_shows_what_the_install_script_said(tmp_path):
    bin_ = tmp_path / "bin"
    log = "Moving this machine's network (ens3) to systemd-networkd...\nThe network was left with ifupdown: no default route to move.\n\nKiboto is installed. ABCD-EFGH-IJKL\n"
    (tmp_path / "install.log").write_text(log)
    # the machine stood in by a shell over the log file
    _stub(
        bin_,
        "fakessh",
        f'shift; eval "$(printf "%s" "$*" | sed "s#/var/log/kiboto-install.log#{tmp_path}/install.log#g")"\n',
    )
    part = ISO_CHECK[ISO_CHECK.index("install_said() {") :]
    part = part[: part.index("\n}\n") + 3]
    script = (
        "say() { printf '%s\\n' \"$*\"; }\n"
        "hide() { sed 's/[A-Z0-9]\\{4\\}-[A-Z0-9]\\{4\\}-[A-Z0-9]\\{4\\}/(code not shown)/g'; }\n"
        "SSH='fakessh host'\n" + part + "install_said\n"
    )
    done = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=_env(bin_), check=True)
    about, _, last = done.stdout.partition("The install script said last:")
    assert "    The network was left with ifupdown: no default route to move." in about
    assert "Kiboto is installed. (code not shown)" in last and "ABCD-EFGH-IJKL" not in done.stdout
    assert "\n    \n" not in last  # empty lines left out
    assert ISO_CHECK.count("  install_said\n") == 2  # on a failed check and on the forty-minute timeout
