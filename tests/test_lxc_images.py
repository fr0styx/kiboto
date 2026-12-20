"""lxc-1: light machines are made only from images the LXC image server's signed list names: the
list's signature must be the pinned key's, the build must be the one the list names now, and the
files must have the sums its signed SHA256SUMS names. gpgv's words and the server's files are
fixtures here; no test reaches the internet."""

import base64
import hashlib
import os
import subprocess
from pathlib import Path

import pytest

from backend.services import lxc_images as li
from backend.services import lxc_rules

FIX = Path(__file__).parent / "fixtures" / "lxc"


def _status(name):
    return (FIX / name).read_text()


class Gpgv:
    """gpgv's stand-in: answers with a fixture's status words; records what it was asked."""

    def __init__(self, status="gpgv-good.status", rc=0):
        self.status, self.rc, self.calls = status, rc, []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        assert kw.get("timeout")
        return subprocess.CompletedProcess(cmd, self.rc, _status(self.status), "")


def _key_packet(seed=b"\x01" * 128):
    """A v4 RSA public key packet (old format, two-byte length) and its fingerprint."""

    def mpi(b):
        return (len(b) * 8 - (8 - b[0].bit_length())).to_bytes(2, "big") + b

    body = b"\x04" + (1797789600).to_bytes(4, "big") + b"\x01" + mpi(b"\xc3" + seed[1:]) + mpi(b"\x01\x00\x01")
    packet = bytes([0x99]) + len(body).to_bytes(2, "big") + body
    return packet, hashlib.sha1(b"\x99" + len(body).to_bytes(2, "big") + body).hexdigest().upper()


def _armor(data, crc_ok=True):
    crc = li._crc24(data).to_bytes(3, "big") if crc_ok else b"\x00\x00\x00"
    b64 = base64.b64encode(data).decode()
    lines = [b64[i : i + 64] for i in range(0, len(b64), 64)]
    return "\n".join(
        [
            "-----BEGIN PGP PUBLIC KEY BLOCK-----",
            "Comment: Hostname: keyserver",
            "",
            *lines,
            "=" + base64.b64encode(crc).decode(),
            "-----END PGP PUBLIC KEY BLOCK-----",
            "",
        ]
    )


# ---- the list


def test_only_offered_amd64_default_images_with_their_own_path():
    got = li.parse_index((FIX / "index-system").read_text())
    names = {(e["distro"], e["release"]) for e in got}
    assert ("debian", "trixie") in names and ("rockylinux", "9") in names and ("archlinux", "current") in names
    assert not any(d == "almalinux" for d, _r in names)  # not one of the offered systems
    assert ("ubuntu", "jammy") not in names  # its path is not the one its own words make
    assert ("ubuntu", "resolute") not in names  # not a build stamp
    trixie = [e for e in got if e["release"] == "trixie"]
    assert trixie == [
        {
            "distro": "debian",
            "release": "trixie",
            "serial": "20261218_05:24",
            "path": "/images/debian/trixie/amd64/default/20261218_05:24/",
        }
    ]


def test_the_chooser_has_friendly_names_in_a_steady_order():
    got = li.choices(li.parse_index((FIX / "index-system").read_text()))
    assert [c["distro"] for c in got] == sorted((c["distro"] for c in got), key=list(lxc_rules.DISTROS).index)
    labels = {(c["distro"], c["release"]): c["label"] for c in got}
    assert labels[("debian", "trixie")] == "Debian 13 (trixie)"
    assert labels[("fedora", "44")] == "Fedora 44"
    alpine = [c["release"] for c in got if c["distro"] == "alpine"]
    assert alpine == ["3.22", "edge"]  # edge last
    debian = [c["release"] for c in got if c["distro"] == "debian"]
    assert debian == ["trixie", "bookworm"]


def test_only_the_build_the_list_names_now():
    listed = li.parse_index((FIX / "index-system").read_text())
    assert li.find(listed, "debian", "trixie", "20261218_05:24")["path"].endswith("/20261218_05:24/")
    with pytest.raises(lxc_rules.Refused, match="newer"):
        li.find(listed, "debian", "trixie", "20261101_05:24")
    with pytest.raises(lxc_rules.Refused, match="not in the signed"):
        li.find(listed, "debian", "sid", "20261218_05:24")


def test_sums_name_only_the_files_used():
    a, b = "a" * 64, "b" * 64
    text = f"{a}  rootfs.tar.xz\n{b} *meta.tar.xz\n{'c' * 64}  disk.qcow2\nnot a line\n"
    assert li.parse_sums(text) == {"rootfs.tar.xz": a, "meta.tar.xz": b}


# ---- signatures


def test_only_a_good_signature_by_the_pinned_key_counts():
    assert li.signer_ok(_status("gpgv-good.status"))
    assert not li.signer_ok(_status("gpgv-other-key.status"))
    assert not li.signer_ok(_status("gpgv-bad.status"))
    assert not li.signer_ok(_status("gpgv-expired.status"))
    assert not li.signer_ok("")
    assert not li.signer_ok("[GNUPG:] GOODSIG X y\n")  # no VALIDSIG: nothing says which key
    sub = "[GNUPG:] GOODSIG X y\n[GNUPG:] VALIDSIG " + "2" * 40 + " d t 0 4 0 1 10 00 " + li.SIGNER + "\n"
    assert li.signer_ok(sub)  # made by a subkey of the pinned primary key


def test_verify_runs_gpgv_with_the_one_key_keyring(tmp_path):
    gpgv = Gpgv()
    li.verify("data", "data.asc", "/k.gpg", gpgv)
    assert gpgv.calls == [["gpgv", "--status-fd", "1", "--keyring", "/k.gpg", "data.asc", "data"]]
    for bad in (Gpgv("gpgv-other-key.status"), Gpgv("gpgv-bad.status"), Gpgv("gpgv-good.status", rc=1)):
        with pytest.raises(li.Unverified):
            li.verify("data", "data.asc", "/k.gpg", bad)


def test_the_key_is_dearmored_checked_and_its_fingerprint_worked_out(tmp_path, monkeypatch):
    packet, fpr = _key_packet()
    assert li.dearmor(_armor(packet)) == packet
    with pytest.raises(li.Unverified, match="damaged"):
        li.dearmor(_armor(packet, crc_ok=False))
    with pytest.raises(li.Unverified, match="public key"):
        li.dearmor("-----BEGIN PGP SIGNATURE-----\nAAAA\n-----END PGP SIGNATURE-----\n")
    path = tmp_path / "k.gpg"
    path.write_bytes(packet)
    assert li.key_fingerprint(str(path)) == fpr
    path.write_bytes(b"\x89\x00\x01x")  # a signature packet, not a key
    assert li.key_fingerprint(str(path)) == ""
    path.write_bytes(bytes([0xC6, 3]) + b"\x03ab")  # new format, but a v3 key
    assert li.key_fingerprint(str(path)) == ""
    assert li.key_fingerprint(str(tmp_path / "none")) == ""


def test_a_key_server_key_is_kept_only_with_the_pinned_fingerprint(tmp_path, monkeypatch):
    packet, fpr = _key_packet()
    fetched = []

    def fetch(url, dest, limit):
        fetched.append(url)
        Path(dest).write_text(_armor(packet))

    keyring = str(tmp_path / "image-key.gpg")
    with pytest.raises(li.Unverified, match="not the Linux Containers"):
        li.ensure_key(keyring, fetch, Gpgv(), str(tmp_path))  # this key is not the pinned one
    assert not os.path.exists(keyring) and not os.path.exists(keyring + ".new")
    monkeypatch.setattr(li, "SIGNER", fpr)
    assert li.ensure_key(keyring, fetch, Gpgv(), str(tmp_path)) == keyring
    assert Path(keyring).read_bytes() == packet
    assert fetched[-1].startswith("https://keyserver.ubuntu.com/") and "search=0x" in fetched[-1]
    li.ensure_key(keyring, fetch, Gpgv(), str(tmp_path))
    assert len(fetched) == 2  # kept: not fetched again


# ---- the whole chain, with a fake server


def _server(tmp_path, rootfs=b"root files", meta=b"meta", sums_for=None):
    sums_for = sums_for or {"rootfs.tar.xz": rootfs, "meta.tar.xz": meta}
    sums = "".join(f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in sums_for.items())
    base = li.SERVER + li.image_path("debian", "trixie", "20261218_05:24")
    files = {
        li.SERVER + li.INDEX: (FIX / "index-system").read_bytes(),
        li.SERVER + li.INDEX + ".asc": b"sig",
        base + "SHA256SUMS": sums.encode(),
        base + "SHA256SUMS.asc": b"sig",
        base + "rootfs.tar.xz": rootfs,
        base + "meta.tar.xz": meta,
    }
    asked = []

    def fetch(url, dest, limit):
        asked.append(url)
        if url not in files:
            raise OSError(f"404 {url}")
        Path(dest).write_bytes(files[url])

    return fetch, asked


@pytest.fixture
def pinned(tmp_path, monkeypatch):
    packet, fpr = _key_packet()
    monkeypatch.setattr(li, "SIGNER", fpr)
    keyring = tmp_path / "image-key.gpg"
    keyring.write_bytes(packet)
    status = _status("gpgv-good.status").replace("E7FB0CAEC8173D669066514CBAEFF88C22F6E216", fpr)
    good = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, status, "")  # noqa: E731
    return str(keyring), good


def test_a_checked_image_comes_down_with_its_sums(tmp_path, pinned):
    keyring, good = pinned
    fetch, asked = _server(tmp_path)
    work = tmp_path / "w"
    work.mkdir()
    listed = li.signed_index(str(work), keyring, fetch, good)
    entry = li.find(listed, "debian", "trixie", "20261218_05:24")
    got = li.download(entry, str(work), keyring, fetch, good)
    assert Path(got["rootfs.tar.xz"]).read_bytes() == b"root files"
    assert all(u.startswith("https://images.linuxcontainers.org/") for u in asked)


def test_a_changed_image_file_is_refused(tmp_path, pinned):
    keyring, good = pinned
    fetch, _ = _server(tmp_path, sums_for={"rootfs.tar.xz": b"other", "meta.tar.xz": b"meta"})
    work = tmp_path / "w"
    work.mkdir()
    entry = li.find(li.signed_index(str(work), keyring, fetch, good), "debian", "trixie", "20261218_05:24")
    with pytest.raises(li.Unverified, match="rootfs"):
        li.download(entry, str(work), keyring, fetch, good)


def test_sums_that_leave_a_file_out_are_refused(tmp_path, pinned):
    keyring, good = pinned
    fetch, _ = _server(tmp_path, sums_for={"rootfs.tar.xz": b"root files"})
    work = tmp_path / "w"
    work.mkdir()
    entry = li.find(li.signed_index(str(work), keyring, fetch, good), "debian", "trixie", "20261218_05:24")
    with pytest.raises(li.Unverified, match="name its files"):
        li.download(entry, str(work), keyring, fetch, good)


def test_an_unsigned_list_shows_no_images(tmp_path, pinned, monkeypatch):
    keyring, _good = pinned
    fetch, _ = _server(tmp_path)
    monkeypatch.setattr(li, "_cache", {"at": 0.0, "images": [], "error": ""})
    bad = Gpgv("gpgv-bad.status")
    root = tmp_path / "imgs"
    root.mkdir()
    (root / "image-key.gpg").write_bytes(Path(keyring).read_bytes())
    images, error = li.cached_choices(str(root), bad, fetch, now=100.0)
    assert images == [] and "signature" in error


def test_the_checked_list_is_kept_an_hour(tmp_path, pinned, monkeypatch):
    keyring, good = pinned
    fetch, asked = _server(tmp_path)
    monkeypatch.setattr(li, "_cache", {"at": 0.0, "images": [], "error": ""})
    root = tmp_path / "imgs"
    root.mkdir()
    (root / "image-key.gpg").write_bytes(Path(keyring).read_bytes())
    images, error = li.cached_choices(str(root), good, fetch, now=1000.0)
    assert error == "" and any(i["label"] == "Debian 13 (trixie)" for i in images)
    n = len(asked)
    li.cached_choices(str(root), good, fetch, now=1000.0 + li.CACHE_SECS - 1)
    assert len(asked) == n


def test_only_the_two_hosts_over_https(tmp_path):
    for url in (
        "http://images.linuxcontainers.org/x",
        "https://example.org/x",
        "https://images.linuxcontainers.org.evil/x",
    ):
        with pytest.raises(li.Unverified):
            li.fetch_https(url, str(tmp_path / "x"), 10)


def test_a_download_stops_at_its_size(tmp_path, monkeypatch):
    class Resp:
        def __init__(self):
            self.left = [b"x" * 6, b"x" * 6, b""]

        def read(self, n):
            return self.left.pop(0)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(li.urllib.request, "urlopen", lambda req, timeout, context: Resp())
    with pytest.raises(li.Unverified, match="more than"):
        li.fetch_https(li.SERVER + li.INDEX, str(tmp_path / "x"), 10)
    li.fetch_https(li.SERVER + li.INDEX, str(tmp_path / "y"), 100)
    assert (tmp_path / "y").read_bytes() == b"x" * 12


@pytest.mark.skipif(not __import__("shutil").which("gpgv"), reason="gpgv is not on this machine")
def test_real_gpgv_refuses_a_signature_without_the_key(tmp_path):
    packet, _fpr = _key_packet()
    (tmp_path / "k.gpg").write_bytes(packet)
    (tmp_path / "data").write_text("x")
    (tmp_path / "data.asc").write_bytes(b"\x89\x00\x01x")
    from backend.proc import run_bounded

    with pytest.raises(li.Unverified):
        li.verify(str(tmp_path / "data"), str(tmp_path / "data.asc"), str(tmp_path / "k.gpg"), run_bounded)
