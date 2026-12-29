"""The Virtual Machines download catalog (vm_catalog): every entry is whole and pinned to an https
address and the vendor's checksum, has a shelf and other names for the search, and the weekly check
(scripts/check_disc_catalog.py) tells an entry that needs pinning again from one that is fine,
without the network. Also OPNsense's .bz2 disc unpacks, and a cut-off one leaves nothing behind."""

import bz2
import importlib.util
import pathlib
import re

import pytest

from backend.services import vm_catalog, vm_guest_tools, vm_store

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_disc_catalog", ROOT / "scripts" / "check_disc_catalog.py")
checker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checker)

REQUIRED = (
    "id",
    "name",
    "distribution",
    "version",
    "kind",
    "category",
    "section",
    "aliases",
    "badge",
    "architecture",
    "description",
    "download_url",
    "mirror_urls",
    "filename",
    "size_bytes",
    "size_formatted",
    "recommended_specs",
)
KINDS = {"installer", "disk", "cloud", "drivers", "guided"}
SECTIONS = {"desktop", "server", "network", "home", "other"}
NO_CHECKSUM_SOURCE = {"virtio-win"}  # pinned from a measured download: the vendor publishes none
DOWNLOADS = [e for e in vm_catalog.CATALOG if e["kind"] != "guided"]


def _https(url):
    return url.startswith("https://") and " " not in url


@pytest.mark.parametrize("entry", vm_catalog.CATALOG, ids=lambda e: e["id"])
def test_every_entry_is_whole(entry):
    missing = [k for k in REQUIRED if k not in entry]
    assert not missing, missing
    assert re.fullmatch(r"[a-z0-9-]{1,64}", entry["id"])  # the download route's own pattern (api/vms.py)
    assert entry["kind"] in KINDS and entry["section"] in SECTIONS
    assert entry["architecture"].startswith("x86_64")  # the NAS runs x86-64 machines only
    assert entry["aliases"] and all(a == a.lower() and a.strip() == a for a in entry["aliases"])
    assert entry["name"] and entry["description"].endswith(".")
    spec = entry["recommended_specs"]
    assert spec["min_vcpus"] >= 1 and spec["min_ram_gb"] > 0 and spec["min_disk_gb"] >= 1
    assert spec["recommended_bus"] in ("virtio", "sata")
    assert entry.get("firmware", "uefi") == "uefi"  # only UEFI is ever asked for; the rest start either way
    assert entry.get("family", "") in ("", *vm_guest_tools.FAMILIES)
    assert all(_https(u) for u in entry["mirror_urls"])


@pytest.mark.parametrize("entry", DOWNLOADS, ids=lambda e: e["id"])
def test_every_download_is_https_and_pinned_to_the_vendors_checksum(entry):
    assert _https(entry["download_url"])
    if entry["kind"] != "cloud":  # a cloud image keeps its build in its name on the NAS
        assert entry["download_url"].rsplit("/", 1)[1] == entry["filename"]
    assert "latest" not in entry["download_url"].lower() and "current" not in entry["download_url"].lower()
    digest = entry.get("sha512") or entry.get("sha256")
    assert re.fullmatch(r"[0-9a-f]{128}" if entry.get("sha512") else r"[0-9a-f]{64}", digest or "")
    if entry["id"] in NO_CHECKSUM_SOURCE:
        assert "checksum_url" not in entry
    else:
        assert _https(entry["checksum_url"])  # where the checksum was read; the weekly check reads it again
    assert isinstance(entry["size_bytes"], int) and entry["size_bytes"] >= 0
    if entry.get("unpack"):
        assert entry["unpack"] in ("xz", "gz", "bz2") and entry["filename"].endswith("." + entry["unpack"])


def test_fedora_has_a_direct_release_when_the_selected_mirror_refuses():
    entry = vm_catalog.entry("fedora-45-workstation")
    direct = "https://dl.fedoraproject.org/pub/fedora/linux/releases/"
    assert entry["checksum_url"].startswith(direct)

    def probe(url):
        if url.startswith(direct) and url.endswith("/" + entry["filename"]):
            return 200, entry["size_bytes"]
        return 403, 0

    result = checker.check_entry(entry, probe, lambda _: entry["sha256"])
    assert not result["problems"]
    assert result["notes"]


def test_leap_cloud_build_and_pin_move_together():
    entry = vm_catalog.entry("opensuse-leap-161-cloud")
    build = entry["version"].split("(")[1].rstrip(")")
    assert entry["filename"].endswith(f"-{build}.qcow2")
    assert entry["checksum_url"] == entry["download_url"] + ".sha256"
    for url in [entry["download_url"], *entry["mirror_urls"]]:
        assert url.endswith("/" + entry["filename"])


def test_ids_files_and_shelves():
    ids = [e["id"] for e in vm_catalog.CATALOG]
    assert len(ids) == len(set(ids))
    kept = [vm_catalog.kept_name(e).lower() for e in DOWNLOADS]
    assert len(kept) == len(set(kept))  # two entries never share a file on the NAS
    shelves = {e["section"] for e in vm_catalog.CATALOG}
    assert {"desktop", "server", "network", "home"} <= shelves
    by_id = {e["id"]: e for e in vm_catalog.CATALOG}
    for wanted in ("omarchy", "mint-27-cinnamon", "opnsense", "arch", "popos-2404", "rocky-10", "freebsd-15"):
        assert wanted in by_id
    assert "omarchy" in by_id["omarchy"]["aliases"] and by_id["omarchy"]["firmware"] == "uefi"
    assert "pfsense" in by_id["opnsense"]["aliases"] and by_id["opnsense"]["unpack"] == "bz2"
    assert vm_catalog.kept_name(by_id["opnsense"]) == "OPNsense-26.7-dvd-amd64.iso"
    assert "network" not in by_id["opnsense"]  # a firewall never joins the home network by itself


def test_the_guest_tools_line_follows_the_catalogs_family():
    def family(catalog_id):
        return vm_guest_tools.family_of({"os_family": "linux", "catalog_id": catalog_id, "name": "Den"})

    assert family("arch") == "pacman" and family("cachyos") == "pacman"
    assert family("fedora-45-silverblue") == ""  # rpm-ostree, not dnf: every line is offered instead
    assert family("nixos-2611") == ""
    assert family("kali-2026") == "apt" and family("almalinux-10") == "dnf"
    assert vm_guest_tools.family_of({"os_family": "linux", "iso_path": "/isos/manjaro-kde-26.iso"}) == "pacman"


# ---- the weekly check, without the network ----


def _entry(**extra):
    return {
        "id": "x",
        "download_url": "https://example.org/x.iso",
        "mirror_urls": ["https://archive.example.org/x.iso"],
        "size_bytes": 100,
        "sha256": "ab" * 32,
        "checksum_url": "https://example.org/SHA256SUMS",
        **extra,
    }


def test_a_pinned_entry_that_still_answers_is_fine():
    answers = {"https://example.org/x.iso": (200, 100), "https://archive.example.org/x.iso": (404, 0)}
    got = checker.check_entry(_entry(), answers.get, lambda u: f"{'AB' * 32}  x.iso\n")
    assert got["problems"] == [] and got["notes"] == ["mirror not there (yet): https://archive.example.org/x.iso"]


def test_a_moved_file_a_new_size_or_a_new_checksum_needs_pinning_again():
    gone = {"https://example.org/x.iso": (404, 0), "https://archive.example.org/x.iso": (404, 0)}
    assert checker.check_entry(_entry(), gone.get, lambda u: "ab" * 32)["problems"] == ["download answers 404"]
    bigger = {"https://example.org/x.iso": (200, 101), "https://archive.example.org/x.iso": (200, 0)}
    assert checker.check_entry(_entry(), bigger.get, lambda u: "ab" * 32)["problems"] == [
        "download is 101 bytes, pinned 100"
    ]
    fine = {"https://example.org/x.iso": (200, 100), "https://archive.example.org/x.iso": (200, 0)}
    assert checker.check_entry(_entry(), fine.get, lambda u: "cd" * 32)["problems"] == [
        "the pinned checksum is no longer the one published"
    ]
    assert checker.check_entry(_entry(), fine.get, lambda u: "")["problems"] == ["checksum source does not answer"]


def test_a_release_in_its_archive_is_still_fine():
    archived = {"https://example.org/x.iso": (404, 0), "https://archive.example.org/x.iso": (200, 100)}
    got = checker.check_entry(_entry(), archived.get, lambda u: "ab" * 32)
    assert got["problems"] == [] and got["notes"] == ["download answers 404; https://archive.example.org/x.iso does"]


def test_windows_is_checked_by_its_page_and_the_report_counts():
    win = vm_catalog.entry("windows-11")
    ok = checker.check_entry(win, lambda u: (200, 0), lambda u: pytest.fail("no checksum"))
    down = checker.check_entry(win, lambda u: (0, 0), lambda u: "")
    assert ok["problems"] == [] and down["problems"] == ["guided page answers nothing"]
    text = checker.report([ok, down])
    assert text.startswith("## Disc image catalog: 1 of 2 entries fine") and "needs pinning again" in text


def test_the_check_exits_1_when_an_entry_needs_pinning(monkeypatch, tmp_path):
    monkeypatch.setattr(checker, "probe", lambda url, token="": (200, 0))
    monkeypatch.setattr(checker, "fetch_text", lambda url, token="": "")
    out = tmp_path / "summary.md"
    assert checker.main(["debian-13", "--summary", str(out)]) == 1
    assert "checksum source does not answer" in out.read_text()
    digest = vm_catalog.entry("debian-13")["sha256"]
    monkeypatch.setattr(checker, "fetch_text", lambda url, token="": f"{digest}  debian.iso")
    assert checker.main(["debian-13", "--json", str(tmp_path / "r.json")]) == 0


def test_the_downloaders_user_agent_and_githubs_token():
    assert checker._headers("https://example.org/x", "t") == {"User-Agent": "Kiboto-Hypervisor/2.0"}
    assert checker._headers("https://api.github.com/repos/x", "t")["Authorization"] == "Bearer t"


def test_probe_asks_with_get_when_head_is_refused(monkeypatch):
    calls = []

    class Resp:
        def __init__(self, status):
            self.status, self.headers = status, {"Content-Length": "7"}

        def close(self):
            calls.append("closed")

        def read(self, _n):
            return b"sums"

    def opener(url, method="GET", headers=None, timeout=0):
        calls.append(method)
        if "refused" in url:
            raise OSError("refused")
        return Resp(405 if method == "HEAD" else 200)

    monkeypatch.setattr(checker.safe_fetch, "safe_open", opener)
    assert checker.probe("https://example.org/x.iso") == (200, 7)
    assert calls == ["HEAD", "closed", "GET", "closed"]
    assert checker.probe("https://refused.example.org/x.iso") == (0, 0)
    assert checker.fetch_text("https://example.org/SUMS") == "sums"
    assert checker.fetch_text("https://refused.example.org/SUMS") == ""


# ---- OPNsense's disc comes as .bz2 ----


def test_a_bz2_disc_unpacks_next_to_itself(tmp_path):
    raw = b"ISO" * 5000
    path = tmp_path / "OPNsense-26.7-dvd-amd64.iso.bz2"
    path.write_bytes(bz2.compress(raw))
    out = vm_store.unpack(str(path), "bz2")
    assert out.endswith("OPNsense-26.7-dvd-amd64.iso") and pathlib.Path(out).read_bytes() == raw
    assert not path.exists()


def test_a_cut_off_bz2_leaves_no_half_disc(tmp_path):
    path = tmp_path / "x.iso.bz2"
    path.write_bytes(bz2.compress(b"ISO" * 5000)[:-20])
    with pytest.raises((OSError, EOFError, ValueError)):
        vm_store.unpack(str(path), "bz2")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["x.iso.bz2"]  # the archive stays for "Try again"
