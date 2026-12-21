"""pxe-2 (ADR 0032, batch N2): catalog systems over the network. A system is offered only with a
recipe; its disc is served only after its distribution's signature chain passed (gpgv with the
distribution's own pinned key, the signed list's SHA-256, the catalog's pin) and while it is still
the very file that passed; a system from a disc starts with iPXE, never through Debian's signed GRUB;
the N1 safety rules (readied PCs only, one start, home network, token) hold for every file."""

import hashlib
import logging
import os
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from backend import rate_limit, runtime
from backend.services import disc_image, lxc_images, netboot, netboot_debian, vm_catalog
from backend.services import netboot_rules as rules
from backend.services import netboot_systems as systems

PORT = {"interface": "enp3s0", "address": "192.0.2.10", "network": "192.0.2.0/24"}
PC = "52:54:00:12:34:56"
PC_IP = "192.0.2.77"
DISC = b"KIBOTO-TEST-DISC" * 64  # 1 KiB stands in for a disc


class Door:
    def __init__(self):
        self.applied = []

    def apply(self, port, machines, look):
        self.applied.append((port["interface"], [dict(m) for m in machines], look))
        return {"running": bool(machines or look)}


@pytest.fixture
def nb(tmp_path, monkeypatch):
    monkeypatch.setattr(netboot, "_path", lambda: str(tmp_path / "netboot.json"))
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(netboot, "ports", lambda: [dict(PORT)])
    monkeypatch.setattr(netboot, "own_macs", lambda: set())
    door = Door()
    monkeypatch.setattr(netboot, "_apply", door.apply)
    monkeypatch.setattr(netboot, "_watch", lambda: None)
    monkeypatch.setattr(netboot, "write_grub_stub", lambda port, data_dir="": None)
    monkeypatch.setattr(netboot, "neighbour_mac", lambda ip, table="": PC if ip == PC_IP else "")
    monkeypatch.setattr(netboot, "web_port", lambda: 8082)
    rate_limit.reset()
    yield door
    rate_limit.reset()


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    """Checks keep their records and keys in a folder of the test's own."""
    monkeypatch.setattr(systems, "DATA_DIR", str(tmp_path / "data"))
    systems._checking.clear()
    yield
    systems._checking.clear()


@pytest.fixture
def disc(tmp_path, monkeypatch):
    """A stand-in disc for Ubuntu Server 26.04 in the ISO folder, its pin its own SHA-256."""
    path = tmp_path / "iso" / "ubuntu-26.04.1-live-server-amd64.iso"
    path.parent.mkdir()
    path.write_bytes(DISC)
    item = dict(vm_catalog.entry("ubuntu-2604"), sha256=hashlib.sha256(DISC).hexdigest())
    real = vm_catalog.entry
    monkeypatch.setattr(vm_catalog, "entry", lambda cid: item if cid == "ubuntu-2604" else real(cid))
    monkeypatch.setattr(systems, "disc_of", lambda cid, files=None: str(path) if cid == "ubuntu-2604" else "")
    return path


def _ready():
    with netboot.locked_json(netboot._path()):
        st = netboot.state()
        st.update(enabled=True, interface="enp3s0", prepare={"state": "ready"})
        netboot._save(st)


def _pc():
    return netboot.add_machine("Den laptop", PC, "uefi", "admin")


def _status(fpr, good=True):
    if not good:
        return f"[GNUPG:] BADSIG {fpr[-16:]} someone\n"
    return f"[GNUPG:] GOODSIG {fpr[-16:]} someone\n[GNUPG:] VALIDSIG {fpr} 2026-12-01 0 0 4 0 1 10 00 {fpr}\n"


class Net:
    """The distributions' servers and gpgv, as stand-ins: what was asked, in order."""

    def __init__(self, sums=None, signer=systems.UBUNTU_SIGNER):
        self.asked, self.gpgv = [], []
        self.sums = sums
        self.signer = signer

    def fetch(self, url, path, most):
        self.asked.append(url)
        assert url.startswith("https://") and urlsplit(url).hostname in systems.HOSTS
        if url.startswith(systems.KEY_URL):
            body = b"-----BEGIN PGP PUBLIC KEY BLOCK-----\n\nAAAA\n-----END PGP PUBLIC KEY BLOCK-----\n"
        elif url.endswith("SHA256SUMS"):
            body = self.sums.encode()
        else:
            body = b"signature"
        with open(path, "wb") as f:
            f.write(body)

    def run(self, cmd, timeout=60):
        self.gpgv.append(cmd)
        return 0, _status(self.signer)


@pytest.fixture
def keys(monkeypatch):
    """Every key the key server gives has the fingerprint asked for (checked in its own test)."""
    asked = []

    def fingerprint(path):
        return os.path.basename(path).split(".")[0]

    monkeypatch.setattr(lxc_images, "dearmor", lambda text: b"\x99key")
    monkeypatch.setattr(lxc_images, "key_fingerprint", fingerprint)
    return asked


def _check(disc, net, keys):
    keys.append(systems.UBUNTU_SIGNER)
    return systems.check("ubuntu-2604", str(disc), fetch=net.fetch, run=net.run)


def _sums(disc_path, sha=None):
    sha = sha or hashlib.sha256(DISC).hexdigest()
    return f"{'0' * 64} *other.iso\n{sha} *{os.path.basename(disc_path)}\n"


# ---- the recipes ---------------------------------------------------------------------------------


def test_every_recipe_is_a_catalog_system_and_checks_where_the_catalog_was_pinned():
    for cid, rec in systems.RECIPES.items():
        item = vm_catalog.entry(cid)
        assert item and item["kind"] == "installer" and item["architecture"] == "x86_64", cid
        assert rec["kernel"] in rec["marks"] and all(i in rec["marks"] for i in rec["initrds"]), cid
        assert rec["source"] in ("debian", "iso") and isinstance(rec["ram_gb"], int), cid
        if rec["source"] == "debian":
            assert rec["secure_boot"] and "check" not in rec  # Debian's own signed chain (N1)
            continue
        assert rec["secure_boot"] is False  # Debian's iPXE is not signed
        plan = rec["check"]
        assert plan["key"] in (
            systems.UBUNTU_SIGNER,
            systems.FEDORA_45_SIGNER,
            systems.ALPINE_SIGNER,
            systems.ARCH_SIGNER,
        )
        if plan["how"] in ("sums", "clearsigned"):
            assert plan["list"] == item["checksum_url"], cid  # the list the pin was read from
        if plan["how"] == "sums":
            assert plan["sig"] == plan["list"] + ".gpg"
        if plan["how"] == "iso-sig":
            assert plan["sig"].rsplit(".", 1)[0] == item["download_url"], cid
        for url in (plan.get("list"), plan.get("sig")):
            assert url is None or urlsplit(url).hostname in systems.HOSTS
    assert set(systems.RECIPES) == {
        "debian-13",
        "ubuntu-2404",
        "ubuntu-2604",
        "ubuntu-2604-desktop",
        "fedora-45",
        "fedora-45-workstation",
        "alpine-324",
        "arch",
    }
    others = systems.others()  # a USB stick only
    assert vm_catalog.entry("truenas-scale")["name"] in others
    assert not {vm_catalog.entry(c)["name"] for c in systems.RECIPES} & set(others)


@pytest.mark.parametrize("cid", sorted(systems.RECIPES))
def test_each_recipe_makes_a_plain_command_line(cid):
    plan = systems.boot_plan(cid, "http://192.0.2.10:8082/api/netboot/pc", "T" * 43, PC)
    job = "http://192.0.2.10:8082/api/netboot/pc/t/" + "T" * 43
    assert rules.boot_args(plan["args"]) == plan["args"] and "{" not in plan["args"]
    if systems.RECIPES[cid]["source"] == "debian":
        assert plan["kernel"] == "f/linux" and plan["initrds"] == ("f/initrd.gz",)
    else:
        assert plan["kernel"].startswith("iso/") and all(i.startswith("iso/") for i in plan["initrds"])
        assert job in plan["args"]
    menu = rules.ipxe_menu(job, "Install x", plan["args"], (plan["kernel"], plan["initrds"]), plan["tail"])
    assert menu.index("item disk") < menu.index("item go") and "--default disk" in menu


def test_the_recipes_say_how_each_installer_finds_the_rest_of_itself():
    base, tok = "http://192.0.2.10:8082/api/netboot/pc", "A" * 43
    job = f"{base}/t/{tok}"
    assert f"url={job}/disc.iso" in systems.boot_plan("ubuntu-2604", base, tok, PC)["args"]
    assert "cloud-config-url=/dev/null" in systems.boot_plan("ubuntu-2404", base, tok, PC)["args"]
    assert f"inst.repo={job}/iso" in systems.boot_plan("fedora-45", base, tok, PC)["args"]
    assert (
        f"root=live:{job}/iso/LiveOS/squashfs.img" in systems.boot_plan("fedora-45-workstation", base, tok, PC)["args"]
    )
    alpine = systems.boot_plan("alpine-324", base, tok, PC)["args"]
    assert f"alpine_repo={job}/iso/apks" in alpine and f"modloop={job}/iso/boot/modloop-lts" in alpine
    arch = systems.boot_plan("arch", base, tok, PC)["args"]
    assert f"archiso_http_srv={job}/iso/" in arch and "BOOTIF=01-52-54-00-12-34-56" in arch
    with pytest.raises(rules.Refused):
        systems.boot_plan("arch", base, "short", PC)


def test_menus_take_only_plain_command_lines_and_paths():
    for bad in ('x" ; reboot', "a${net0/ip}", "a\nb", "a;b", "a{b}"):
        with pytest.raises(rules.Refused):
            rules.boot_args(bad)
    for bad in ("../linux", "/abs", "a//b", "a/$b"):
        with pytest.raises(rules.Refused):
            rules.ipxe_menu("http://h/t", "x", "", (bad, ()))
    grub = rules.grub_menu(("192.0.2.10", 8082), "/p", "Install x", "vga=788", ",", ("f/linux", ("f/initrd.gz",)))
    assert "linux (http,192.0.2.10,8082)/p/f/linux vga=788 --- quiet" in grub
    assert "initrd (http,192.0.2.10,8082)/p/f/initrd.gz\n" in grub


# ---- the distribution's signature chain --------------------------------------------------------


def test_a_disc_is_kept_only_after_its_signed_list_and_its_checksum(disc, keys):
    net = Net(sums=_sums(disc))
    done = _check(disc, net, keys)
    assert net.asked == [
        systems.KEY_URL + systems.UBUNTU_SIGNER,
        "https://releases.ubuntu.com/26.04.1/SHA256SUMS",
        "https://releases.ubuntu.com/26.04.1/SHA256SUMS.gpg",
    ]
    ring = net.gpgv[0][net.gpgv[0].index("--keyring") + 1]
    assert ring.endswith(f"keys/{systems.UBUNTU_SIGNER}.gpg")
    assert net.gpgv[0][-2:][0].endswith("SHA256SUMS.gpg") and net.gpgv[0][-1].endswith("SHA256SUMS")
    assert done["sha256"] == hashlib.sha256(DISC).hexdigest() and done["key"] == systems.UBUNTU_SIGNER
    assert systems.still_checked("ubuntu-2604", str(disc))
    assert not systems.still_checked("ubuntu-2604", str(disc) + "x")
    assert not systems.still_checked("fedora-45", str(disc))
    # the key is fetched once
    _check(disc, net, keys)
    assert net.asked.count(systems.KEY_URL + systems.UBUNTU_SIGNER) == 1


def test_a_changed_disc_is_no_longer_the_checked_one(disc, keys):
    _check(disc, Net(sums=_sums(disc)), keys)
    disc.write_bytes(DISC)  # the same bytes, written again: its times change
    st = disc.stat()
    os.utime(disc, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))  # even on a coarse clock
    assert not systems.still_checked("ubuntu-2604", str(disc))
    os.unlink(disc)
    assert not systems.still_checked("ubuntu-2604", str(disc))


@pytest.mark.parametrize(
    "case",
    ["bad signature", "another signer", "gpgv fails", "list names another disc", "list lacks it", "disc differs"],
)
def test_nothing_is_kept_when_a_check_fails(disc, keys, case):
    net = Net(sums=_sums(disc))
    if case == "bad signature":
        net.run = lambda cmd, timeout=60: (0, _status(systems.UBUNTU_SIGNER, good=False))
    if case == "another signer":
        net.signer = systems.ARCH_SIGNER
    if case == "gpgv fails":
        net.run = lambda cmd, timeout=60: (2, _status(systems.UBUNTU_SIGNER))
    if case == "list names another disc":
        net.sums = _sums(disc, sha="1" * 64)
    if case == "list lacks it":
        net.sums = f"{hashlib.sha256(DISC).hexdigest()} *ubuntu-other.iso\n"
    if case == "disc differs":
        disc.write_bytes(b"not the disc")
    with pytest.raises(systems.Unverified):
        _check(disc, net, keys)
    assert systems.record("ubuntu-2604") == {}
    assert not os.path.exists(os.path.join(systems.DATA_DIR, "netboot", "checking"))


def test_a_key_with_another_fingerprint_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(lxc_images, "dearmor", lambda text: b"\x99key")
    monkeypatch.setattr(lxc_images, "key_fingerprint", lambda path: "F" * 40)
    net = Net()
    with pytest.raises(systems.Unverified, match="another key"):
        systems.keyring(systems.ALPINE_SIGNER, net.fetch, str(tmp_path))
    assert os.listdir(tmp_path / "netboot" / "keys") == []


def test_fedora_reads_only_the_signed_part_of_its_list(tmp_path, monkeypatch, keys):
    path = tmp_path / "Fedora-Server-dvd-x86_64-45-1.4.iso"
    path.write_bytes(DISC)
    sha = hashlib.sha256(DISC).hexdigest()
    item = dict(vm_catalog.entry("fedora-45"), sha256=sha)
    monkeypatch.setattr(vm_catalog, "entry", lambda cid: item)
    unsigned = f"SHA256 ({path.name}) = {sha}\n"
    signed = (
        "-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA256\n\n# x\nSHA256 ({}) = {}\n"
        "-----BEGIN PGP SIGNATURE-----\n\nabc\n-----END PGP SIGNATURE-----\n"
    )

    class Fedora(Net):
        body = ""

        def fetch(self, url, path_, most):
            if url.startswith(systems.KEY_URL):
                return super().fetch(url, path_, most)
            self.asked.append(url)
            with open(path_, "w") as f:
                f.write(self.body)

    net = Fedora(signer=systems.FEDORA_45_SIGNER)
    keys.append(systems.FEDORA_45_SIGNER)
    net.body = unsigned + signed.format("other.iso", sha)  # the name only outside the signed part
    with pytest.raises(systems.Unverified):
        systems.check("fedora-45", str(path), fetch=net.fetch, run=net.run)
    net.body = signed.format(path.name, sha)
    assert systems.check("fedora-45", str(path), fetch=net.fetch, run=net.run)["key"] == systems.FEDORA_45_SIGNER
    assert len(net.gpgv[-1]) == 6 and net.gpgv[-1][-1].endswith("CHECKSUM")  # a clear-signed file alone


def test_alpine_and_arch_signatures_cover_the_whole_disc(tmp_path, monkeypatch, keys):
    path = tmp_path / "archlinux-2026.12.01-x86_64.iso"
    path.write_bytes(DISC)
    item = dict(vm_catalog.entry("arch"), sha256=hashlib.sha256(DISC).hexdigest())
    monkeypatch.setattr(vm_catalog, "entry", lambda cid: item)
    net = Net(signer=systems.ARCH_SIGNER)
    keys.append(systems.ARCH_SIGNER)
    systems.check("arch", str(path), fetch=net.fetch, run=net.run)
    assert net.asked[-1].endswith("archlinux-2026.12.01-x86_64.iso.sig")
    assert net.gpgv[-1][-1] == str(path)  # gpgv reads the disc itself
    item["sha256"] = "2" * 64  # signed, but not the disc Kiboto's catalog pins
    with pytest.raises(systems.Unverified):
        systems.check("arch", str(path), fetch=net.fetch, run=net.run)
    with pytest.raises(systems.Unverified):
        systems.check("debian-13", str(path), fetch=net.fetch, run=net.run)
    with pytest.raises(systems.Unverified):
        systems.check("arch", "relative.iso", fetch=net.fetch, run=net.run)
    link = tmp_path / "link.iso"
    link.symlink_to(path)
    with pytest.raises(systems.Unverified):
        systems.check("arch", str(link), fetch=net.fetch, run=net.run)


def test_only_the_distributions_servers_are_asked(tmp_path):
    with pytest.raises(systems.Unverified):
        systems._fetch("https://example.com/SHA256SUMS", str(tmp_path / "x"), 10)
    with pytest.raises(systems.Unverified):
        systems._fetch("http://releases.ubuntu.com/26.04.1/SHA256SUMS", str(tmp_path / "x"), 10)


def test_listed_sha_reads_each_kind_of_list():
    assert systems.listed_sha("sums", f"{'a' * 64} *x.iso\n{'b' * 64}  y.iso\n", "y.iso") == "b" * 64
    assert systems.listed_sha("clearsigned", f"SHA256 (x.iso) = {'c' * 64}\n", "x.iso") == "c" * 64
    assert systems.listed_sha("sums", "garbage", "x.iso") == ""


# ---- checking from the page ------------------------------------------------------------------------


def test_checking_runs_one_at_a_time_and_says_how_it_went(disc, keys, monkeypatch):
    runs = []
    seen = {}

    def fake_check(cid, path, say=None, **kw):
        say("hashing")
        seen["during"] = dict(systems._checking[cid])
        if runs:
            raise systems.Unverified("This disc is not the distribution's: its checksum differs.")
        runs.append(cid)

    monkeypatch.setattr(systems, "check", fake_check)
    held = []
    systems.start_check("ubuntu-2604", spawn=held.append)
    assert systems._checking["ubuntu-2604"]["state"] == "checking"
    with pytest.raises(BlockingIOError):
        systems.start_check("ubuntu-2604", spawn=held.append)
    held.pop()()
    assert seen["during"]["step"] == "hashing" and "ubuntu-2604" not in systems._checking
    systems.start_check("ubuntu-2604", spawn=lambda work: work())
    assert (
        systems._checking["ubuntu-2604"]["state"] == "failed"
        and "checksum" in systems._checking["ubuntu-2604"]["error"]
    )

    def unreachable(cid, path, say=None, **kw):
        raise OSError("connection refused to 198.51.100.1")

    monkeypatch.setattr(systems, "check", unreachable)
    systems.start_check("ubuntu-2604", spawn=lambda work: work())
    assert "could not be reached" in systems._checking["ubuntu-2604"]["error"]
    assert "198.51.100.1" not in systems._checking["ubuntu-2604"]["error"]
    with pytest.raises(RuntimeError, match="real disc check"):  # the suite never starts one (conftest)
        systems.start_check("ubuntu-2604")
    assert "ubuntu-2604" not in systems._checking and systems._lock.acquire(blocking=False)
    systems._lock.release()
    with pytest.raises(LookupError):
        systems.start_check("debian-13")
    with pytest.raises(LookupError):
        systems.start_check("windows-11")
    with pytest.raises(FileNotFoundError):
        systems.start_check("fedora-45")


def test_the_offers_say_what_is_missing(disc, keys):
    rows = {r["id"]: r for r in systems.offers(debian_ready=True, files=[])}
    assert rows["debian-13"]["ready"] and rows["debian-13"]["secure_boot"]
    assert rows["fedora-45"] == {
        "id": "fedora-45",
        "name": vm_catalog.entry("fedora-45")["name"],
        "distribution": "Fedora",
        "secure_boot": False,
        "ram_gb": 3,
        "downloaded": False,
        "check": {"state": "none"},
        "ready": False,
    }
    files = [{"name": disc.name, "path": str(disc)}]
    row = {r["id"]: r for r in systems.offers(True, files)}["ubuntu-2604"]
    assert row["downloaded"] and not row["ready"] and "path" not in row
    _check(disc, Net(sums=_sums(disc)), keys)
    row = {r["id"]: r for r in systems.offers(False, files)}["ubuntu-2604"]
    assert row["ready"] and row["check"]["state"] == "checked"
    assert not {r["id"]: r for r in systems.offers(False, files)}["debian-13"]["ready"]


# ---- readying a PC for a system ------------------------------------------------------------------


def test_the_routes_are_for_administrators_and_need_it_on(client, auth_headers, nb, disc, monkeypatch):
    monkeypatch.setattr(systems, "offers", lambda debian, files=None: [{"id": "ubuntu-2604"}])
    r = client.get("/api/netboot/systems", headers=auth_headers)
    assert r.status_code == 200 and r.json()["systems"] == [{"id": "ubuntu-2604"}] and "others" in r.json()
    r = client.post("/api/netboot/systems/ubuntu-2604/check", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "netboot_off"
    _ready()
    started = []
    monkeypatch.setattr(systems, "start_check", lambda cid: started.append(cid) or {"state": "checking"})
    assert client.post("/api/netboot/systems/ubuntu-2604/check", headers=auth_headers).status_code == 200
    assert started == ["ubuntu-2604"]

    def refuse(error):
        def go(cid):
            raise error

        return go

    for error, code in (
        (LookupError("x"), "netboot_no_such_system"),
        (FileNotFoundError("x"), "netboot_no_disc"),
        (BlockingIOError("x"), "netboot_check_busy"),
    ):
        monkeypatch.setattr(systems, "start_check", refuse(error))
        r = client.post("/api/netboot/systems/ubuntu-2604/check", headers=auth_headers)
        assert r.json()["error"] == code
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert client.get("/api/netboot/systems", headers=auth_headers).json()["error"] == "netboot_edition"


def test_a_kid_cannot_see_or_check_systems(client, nb):
    from backend.users_db import create_user, create_user_session, get_user_by_username

    user = get_user_by_username("nbsyskid") or create_user("nbsyskid", "Kid", "GoodPass123!", role_id="kid")
    token = create_user_session(user["id"], user["username"], ip="192.0.2.31", user_agent="Mozilla/5.0 Firefox/133.0")
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/netboot/systems", headers=h).status_code == 403
    assert client.post("/api/netboot/systems/arch/check", headers=h).status_code == 403


def test_a_pc_is_readied_for_a_system_only_with_its_checked_disc(nb, disc, keys):
    _ready()
    pc = _pc()
    with pytest.raises(netboot.NetbootError) as no:
        netboot.arm(pc["id"], "catalog", "admin", ref="fedora-45")
    assert no.value.code == "netboot_no_disc"
    with pytest.raises(netboot.NetbootError) as unchecked:
        netboot.arm(pc["id"], "catalog", "admin", ref="ubuntu-2604")
    assert unchecked.value.code == "netboot_unchecked"
    with pytest.raises(netboot.NetbootError) as unknown:
        netboot.arm(pc["id"], "catalog", "admin", ref="windows-11")
    assert unknown.value.code == "netboot_kind"
    assert nb.applied == []
    _check(disc, Net(sums=_sums(disc)), keys)
    job = netboot.arm(pc["id"], "catalog", "admin", ref="ubuntu-2604")
    assert job["what"] == {"kind": "catalog", "ref": "ubuntu-2604"} and job["total"] == 3
    assert "disc" not in job and str(disc) not in str(netboot.status())
    assert nb.applied[-1] == ("enp3s0", [{"mac": PC, "sb": False}], False)  # iPXE, never Debian's GRUB


def test_debian_uses_its_own_checked_files_and_secure_boot(nb, monkeypatch, tmp_path):
    _ready()
    pc = _pc()
    monkeypatch.setattr(netboot_debian, "path_of", lambda name, data_dir="": "")
    with pytest.raises(netboot.NetbootError) as missing:
        netboot.arm(pc["id"], "catalog", "admin", ref="debian-13")
    assert missing.value.code == "netboot_files"
    files = {n: tmp_path / n for n in ("linux", "initrd.gz")}
    for p in files.values():
        p.write_bytes(b"x")
    monkeypatch.setattr(netboot_debian, "path_of", lambda name, data_dir="": str(files[name]) if name in files else "")
    netboot.arm(pc["id"], "catalog", "admin", ref="debian-13")
    assert nb.applied[-1][1] == [{"mac": PC, "sb": True}]
    menu = netboot.menu_for(PC, PC_IP, "grub")
    assert 'menuentry "Install Debian 13.8 (Trixie) network installer"' in menu
    token = menu.split("/api/netboot/pc/t/")[1].split("/")[0]
    assert f"/t/{token}/f/linux vga=788 --- quiet" in menu and "kiboto.cpio.gz" not in menu
    assert netboot.file_for(token, "linux", PC_IP) == str(files["linux"])
    assert netboot.file_for(token, "kiboto.cpio.gz", PC_IP) == ""  # not Kiboto OS: no Kiboto files
    assert netboot.status()["jobs"][0]["fetched"] == ["linux"] and netboot.status()["jobs"][0]["total"] == 2
    assert "firmware.cpio" not in menu and netboot.file_for(token, "firmware.cpio", PC_IP) == ""  # an older set


def test_debian_gets_the_network_card_firmware_and_a_disc_does_not(nb, disc, keys, monkeypatch, tmp_path):
    files = {n: tmp_path / n for n in ("linux", "initrd.gz", netboot_debian.FIRMWARE)}
    for p in files.values():
        p.write_bytes(b"x")
    monkeypatch.setattr(netboot_debian, "path_of", lambda name, data_dir="": str(files[name]) if name in files else "")
    _ready()
    pc = _pc()
    netboot.arm(pc["id"], "catalog", "admin", ref="debian-13")
    menu = netboot.menu_for(PC, PC_IP, "grub")
    token = menu.split("/api/netboot/pc/t/")[1].split("/")[0]
    assert f"/t/{token}/f/initrd.gz (http,192.0.2.10,8082)/api/netboot/pc/t/{token}/f/firmware.cpio\n" in menu
    assert netboot.file_for(token, "firmware.cpio", PC_IP) == str(files[netboot_debian.FIRMWARE])
    assert netboot.status()["jobs"][0]["fetched"] == [] and netboot.status()["jobs"][0]["total"] == 2
    netboot.stop(pc["id"])
    _check(disc, Net(sums=_sums(disc)), keys)
    netboot.arm(pc["id"], "catalog", "admin", ref="ubuntu-2604")
    menu = netboot.menu_for(PC, PC_IP, "ipxe")
    token = menu.split("/api/netboot/pc/t/")[1].split("/")[0]
    assert "firmware" not in menu and netboot.file_for(token, "firmware.cpio", PC_IP) == ""


def test_a_system_from_a_disc_never_starts_through_debians_grub(nb, disc, keys):
    _ready()
    _check(disc, Net(sums=_sums(disc)), keys)
    netboot.arm(_pc()["id"], "catalog", "admin", ref="ubuntu-2604")
    assert netboot.menu_for(PC, PC_IP, "grub") == ""
    assert netboot.state()["jobs"][0]["state"] == "armed"  # still its one start
    menu = netboot.menu_for(PC, PC_IP, "ipxe")
    assert "item go Install Ubuntu Server 26.04.1 LTS" in menu
    token = menu.split("/api/netboot/pc/t/")[1].split("/")[0]
    job = f"http://192.0.2.10:8082/api/netboot/pc/t/{token}"
    assert f"kernel {job}/iso/casper/vmlinuz root=/dev/ram0" in menu and f"url={job}/disc.iso ---\n" in menu
    assert f"initrd {job}/iso/casper/initrd\n" in menu and "kiboto.cpio.gz" not in menu
    assert netboot.file_for(token, "linux", PC_IP) == ""  # no f/ files for a disc's system


# ---- the PCs' own routes ------------------------------------------------------------------------


def _started_ubuntu(nb, disc, keys, monkeypatch):
    _ready()
    _check(disc, Net(sums=_sums(disc)), keys)
    netboot.arm(_pc()["id"], "catalog", "admin", ref="ubuntu-2604")
    import app as app_module

    pc_client = TestClient(app_module.app, client=(PC_IP, 50000))
    menu = pc_client.get(f"/api/netboot/pc/m/{PC}/boot.ipxe").text
    token = menu.split("/api/netboot/pc/t/")[1].split("/")[0]
    rows = {"/casper/vmlinuz": [[16, 32]], "/casper/initrd": [[100, 40], [300, 10]]}

    def readable(path, inner, who=""):
        assert path == str(disc) and who == "netboot"
        where = disc_image.inner_path(inner)
        if where not in rows:
            raise disc_image.ImageError("not_found", 404, "no such file")
        return {"name": where.rsplit("/", 1)[1], "size": sum(n for _, n in rows[where]), "is_dir": False}, rows[where]

    monkeypatch.setattr(disc_image, "readable_file", readable)
    return pc_client, token


def test_the_disc_files_go_only_with_the_token_and_in_ranges(nb, disc, keys, monkeypatch, caplog):
    pc_client, token = _started_ubuntu(nb, disc, keys, monkeypatch)
    with caplog.at_level(logging.INFO, logger="Kiboto"):
        r = pc_client.get(f"/api/netboot/pc/t/{token}/iso/casper/vmlinuz")
    assert r.status_code == 200 and r.content == DISC[16:48] and r.headers["accept-ranges"] == "bytes"
    assert not [r for r in caplog.records if r.name == "Kiboto" and token in r.getMessage()]
    r = pc_client.get(f"/api/netboot/pc/t/{token}/iso/casper/initrd", headers={"Range": "bytes=38-41"})
    assert r.status_code == 206 and r.content == DISC[138:140] + DISC[300:302]
    assert r.headers["content-range"] == "bytes 38-41/50"
    r = pc_client.head(f"/api/netboot/pc/t/{token}/iso/casper/initrd")
    assert r.status_code == 200 and r.headers["content-length"] == "50" and r.content == b""
    r = pc_client.get(f"/api/netboot/pc/t/{token}/iso/casper/initrd", headers={"Range": "bytes=90-99"})
    assert r.status_code == 416
    assert pc_client.get(f"/api/netboot/pc/t/{token}/iso/nothing/here").status_code == 404
    assert pc_client.get(f"/api/netboot/pc/t/{'x' * 43}/iso/casper/vmlinuz").status_code == 404
    other = TestClient(__import__("app").app, client=("192.0.2.99", 50000))
    assert other.get(f"/api/netboot/pc/t/{token}/iso/casper/vmlinuz").status_code == 404
    r = pc_client.get(f"/api/netboot/pc/t/{token}/disc.iso", headers={"Range": "bytes=0-15"})
    assert r.status_code == 206 and r.content == DISC[:16]
    job = netboot.status()["jobs"][0]
    assert job["fetched"] == ["casper/vmlinuz", "casper/initrd", "disc"] and job["total"] == 3


def test_a_disc_changed_after_its_check_is_not_served(nb, disc, keys, monkeypatch):
    pc_client, token = _started_ubuntu(nb, disc, keys, monkeypatch)
    disc.write_bytes(DISC[::-1])
    st = disc.stat()
    os.utime(disc, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert pc_client.get(f"/api/netboot/pc/t/{token}/iso/casper/vmlinuz").status_code == 404
    assert pc_client.get(f"/api/netboot/pc/t/{token}/disc.iso").status_code == 404


def test_only_ubuntu_loads_the_whole_disc(nb, disc, keys, monkeypatch, tmp_path):
    _ready()
    path = tmp_path / "alpine.iso"
    path.write_bytes(DISC)
    monkeypatch.setattr(systems, "disc_of", lambda cid, files=None: str(path))
    monkeypatch.setattr(systems, "still_checked", lambda cid, p, data_dir="": p == str(path))
    netboot.arm(_pc()["id"], "catalog", "admin", ref="alpine-324")
    menu = netboot.menu_for(PC, PC_IP, "ipxe")
    token = menu.split("/api/netboot/pc/t/")[1].split("/")[0]
    assert netboot.whole_disc(token, PC_IP) == ""
    assert netboot.disc_job(token, "192.0.2.99") is None
    assert netboot.disc_job("bad", PC_IP) is None


def test_the_tree_has_its_own_rate_limit(nb, disc, keys, monkeypatch):
    pc_client, token = _started_ubuntu(nb, disc, keys, monkeypatch)
    monkeypatch.setattr("backend.api.netboot.TREE_LIMIT", 3)
    for _ in range(3):
        assert pc_client.get(f"/api/netboot/pc/t/{token}/iso/casper/vmlinuz").status_code == 200
    assert pc_client.get(f"/api/netboot/pc/t/{token}/iso/casper/vmlinuz").status_code == 429


# ---- the weekly recipe check (scripts/netboot_recipe_check.py) ------------------------------------


def _script():
    import importlib.util
    import pathlib

    path = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "netboot_recipe_check.py"
    spec = importlib.util.spec_from_file_location("netboot_recipe_check", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_recipe_check_serves_the_disc_as_kiboto_does_and_waits_for_the_last_file(tmp_path, monkeypatch):
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    check = _script()
    path = tmp_path / "d.iso"
    path.write_bytes(DISC)
    rows = {"/boot/modloop-lts": [[0, 64]], "/boot/vmlinuz-lts": [[64, 16]]}

    def readable(p, inner, who=""):
        where = disc_image.inner_path(inner)
        if where not in rows:
            raise disc_image.ImageError("not_found", 404, "no")
        return {"size": sum(n for _, n in rows[where])}, rows[where]

    monkeypatch.setattr(disc_image, "readable_file", readable)
    served = check.Served(("boot/vmlinuz-lts", "boot/initramfs-lts", "boot/modloop-lts"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), check.handler(str(path), served))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/t/{check.TOKEN}"
    try:
        req = urllib.request.Request(f"{base}/iso/boot/modloop-lts", headers={"Range": "bytes=0-9"})
        assert urllib.request.urlopen(req).read() == DISC[:10] and not served.done.is_set()
        assert urllib.request.urlopen(f"{base}/iso/boot/vmlinuz-lts").read() == DISC[64:80]
        assert urllib.request.urlopen(f"{base}/iso/boot/modloop-lts").read() == DISC[:64]
        assert served.done.wait(5)  # set just after the last byte is sent: the read can finish first
        assert urllib.request.urlopen(f"{base}/disc.iso").read() == DISC
        for bad in (f"{base}/iso/nothing", f"{base}/other", f"http://127.0.0.1:{server.server_address[1]}/x"):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(bad)
    finally:
        server.shutdown()
    cmd = check.qemu_command("/k", "/i", "ip=dhcp", 3)
    assert cmd[0] == "qemu-system-x86_64" and cmd[cmd.index("-m") + 1] == "3584"
    assert cmd[cmd.index("-append") + 1] == "ip=dhcp console=ttyS0" and "-no-reboot" in cmd
    monkeypatch.setenv("DATA_DIR", os.environ.get("DATA_DIR", str(tmp_path / "data")))
    assert check.main(["debian-13", "--work", str(tmp_path)]) == 2  # Debian's set is N1's, not run here
