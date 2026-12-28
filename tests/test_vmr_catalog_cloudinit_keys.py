"""VMs rebuild: the refreshed download catalog (pinned checksums, Windows from Microsoft's own page,
gz and mirror handling), the cloud-init seed disc, typing text by keyboard layout and the clipboard."""

import gzip
import io
import os
import re
import socket
import stat
import struct
import threading
import types

import pytest

from backend.services import vm_catalog, vm_clipboard, vm_cloudinit, vm_keys, vm_qemu, vm_store


def _bytes(path):
    with open(path, "rb") as f:
        return f.read()


# ---- catalog ----


def test_catalog_is_current_and_pinned():
    by_id = {e["id"]: e for e in vm_catalog.CATALOG}
    for wanted in (
        "ubuntu-2404",
        "debian-13",
        "fedora-45",
        "alpine-324",
        "haos",
        "openwrt",
        "truenas-scale",
        "virtio-win",
    ):
        assert wanted in by_id
    assert "24.04.5" in by_id["ubuntu-2404"]["download_url"] and by_id["openwrt"]["unpack"] == "gz"
    for e in vm_catalog.CATALOG:
        if e["kind"] == "guided":
            assert not e["download_url"] and e["guided_url"].startswith("https://www.microsoft.com/")
            continue
        digest = e.get("sha256") or e.get("sha512")
        assert re.fullmatch(r"[0-9a-f]{64}|[0-9a-f]{128}", digest), e["id"]
        assert "latest" not in e["download_url"] and "current" not in e["download_url"], e["id"]
    assert {"ubuntu-2404-cloud", "debian-13-cloud"} <= {e["id"] for e in vm_catalog.CATALOG if e["kind"] == "cloud"}


def test_windows_is_found_once_saved_into_the_iso_folder():
    isos = [{"name": "Win11_25H2_German_x64.iso", "path": "/isos/Win11_25H2_German_x64.iso", "mtime": 5}]
    state = {e["id"]: e for e in vm_catalog.with_local_state(isos, [])}
    assert state["windows-11"]["downloaded"] is True and state["windows-11"]["path"].endswith("German_x64.iso")
    assert state["haos"]["downloaded"] is False
    disks = [{"name": "haos_ova-18.4.qcow2", "path": "/isos/haos_ova-18.4.qcow2"}]
    assert {e["id"]: e for e in vm_catalog.with_local_state([], disks)}["haos"]["downloaded"] is True


def test_windows_cannot_be_downloaded_by_kiboto(client, auth_headers):
    res = client.post("/api/vms/catalog/windows-11/download", headers=auth_headers)
    assert res.status_code == 400


def test_openwrt_gz_with_a_signature_after_it_unpacks(tmp_path):
    raw = os.urandom(4096)
    path = tmp_path / "openwrt.img.gz"
    path.write_bytes(gzip.compress(raw) + b"\x00\x01FWSIGNATURE" * 4)
    out = vm_store.unpack(str(path), "gz")
    assert out.endswith("openwrt.img") and _bytes(out) == raw and not path.exists()


def test_download_tries_the_archive_when_the_release_moved():
    import backend.api.vms as vms_api

    class Resp:
        def __init__(self, status):
            self.status = status

        def close(self):
            pass

    asked = []

    def opener(url, **kw):
        asked.append(url)
        return Resp(404 if url.startswith("https://releases.") else 200)

    got = vms_api._first_answer(opener, ["https://releases.ubuntu.com/x.iso", "https://old-releases.ubuntu.com/x.iso"])
    assert got.status == 200 and len(asked) == 2


# ---- cloud-init ----


def test_sha512_crypt_matches_the_specification():
    assert vm_cloudinit.sha512_crypt("Hello world!", "saltstring") == (
        "$6$saltstring$svn8UoSVapNtMuq1ukKS4tPQd8iKwSMHWjl/O817G3uBnIFNjnQJuesI68u4OTLiBFdcbYEdFCoEOfaS35inz1"
    )
    assert vm_cloudinit.sha512_crypt("Hello world!", "saltstringsaltstring", rounds=10000) == (
        "$6$rounds=10000$saltstringsaltst$OW1/O6BYHV6BcXZu8QVeXbDWra3Oeqh0sbHbbMCVNSnCM/UrjmM0Dp8vOuZeHBy/YTBmSK6H9qs/y3RnOaw5v."
    )


PUB_LINE = " ".join(["ssh-ed25519", "AAAA" + "C3NzaC1lZDI1NTE5" + "Dummy", "anna@laptop"])


def test_settings_are_checked():
    ok = vm_cloudinit.checked(
        {
            "user": "anna",
            "ssh_keys": [PUB_LINE],
            "static_ip": {"address": "192.168.1.50/24", "gateway": "192.168.1.1", "dns": ["1.1.1.1"]},
        }
    )
    assert ok["user"] == "anna" and ok["static_ip"]["dns"] == ["1.1.1.1"] and "password" not in ok
    for bad, key in (
        ({"user": "root", "ssh_keys": [PUB_LINE]}, "srv.vmx_ci_user_bad"),
        ({"user": "anna"}, "srv.vmx_ci_no_way_in"),
        ({"user": "anna", "ssh_keys": ["not a key"]}, "srv.vmx_ci_key_bad"),
        ({"user": "anna", "password": "short"}, "srv.vmx_ci_password"),
        (
            {"user": "anna", "ssh_keys": [PUB_LINE], "static_ip": {"address": "10.0.0.5/24", "gateway": "192.168.1.1"}},
            "srv.vmx_ci_gateway",
        ),
        (
            {"user": "anna", "ssh_keys": [PUB_LINE], "static_ip": {"address": "10.0.0.5", "gateway": "10.0.0.1"}},
            "srv.vmx_ci_ip_bad",
        ),
    ):
        with pytest.raises(vm_cloudinit.SeedError) as e:
            vm_cloudinit.checked(bad)
        assert e.value.text_key == key


def test_seed_files_say_the_user_keys_hash_and_address():
    settings = vm_cloudinit.checked(
        {
            "user": "anna",
            "ssh_keys": [PUB_LINE],
            "password": "Dummy-Other-77",
            "static_ip": {"address": "10.1.2.3/24", "gateway": "10.1.2.1"},
        }
    )
    files = vm_cloudinit.seed_files({"id": "vm-c", "name": "Web Server", "mac": "52:54:00:AA:BB:CC"}, settings)
    user_data = files["user-data"].decode()
    assert user_data.startswith("#cloud-config\n") and "- name: anna\n" in user_data and PUB_LINE in user_data
    assert "Dummy-Other-77" not in user_data and "passwd: $6$" in user_data and "ssh_pwauth: true" in user_data
    assert "local-hostname: web-server" in files["meta-data"].decode()
    net = files["network-config"].decode()
    assert '"macaddress": "52:54:00:aa:bb:cc"' in net and "10.1.2.3/24" in net and '"via": "10.1.2.1"' in net


def _read_iso(image: bytes) -> tuple[str, dict[str, bytes]]:
    """Reads the Joliet volume back: label and root files (what Linux shows)."""
    svd = image[17 * 2048 : 18 * 2048]
    assert svd[0] == 2 and svd[1:6] == b"CD001" and svd[88:91] == b"%/E"
    label = svd[40:72].decode("utf-16-be").strip()
    root_lba = struct.unpack("<I", svd[156 + 2 : 156 + 6])[0]
    sector = image[root_lba * 2048 : (root_lba + 1) * 2048]
    files, pos = {}, 0
    while pos < len(sector) and sector[pos]:
        length = sector[pos]
        rec = sector[pos : pos + length]
        assert length % 2 == 0  # each record's length counts its padding
        lba, size = struct.unpack("<I", rec[2:6])[0], struct.unpack("<I", rec[10:14])[0]
        name = rec[33 : 33 + rec[32]]
        if name not in (b"\x00", b"\x01"):
            files[name.decode("utf-16-be")] = image[lba * 2048 : lba * 2048 + size]
        pos += length
    return label, files


def test_the_seed_disc_reads_back():
    files = {"user-data": b"#cloud-config\n", "meta-data": b"instance-id: x\n", "network-config": b"n" * 5000}
    label, got = _read_iso(vm_cloudinit.iso_image(files, now=0))
    assert label == "cidata" and got == files
    assert vm_cloudinit.iso_image(files, now=0)[16 * 2048 + 40 : 16 * 2048 + 46] == b"cidata"


def test_write_seed_uses_an_iso_maker_when_there_is_one(tmp_path, monkeypatch):
    from backend.services import vm_tools

    monkeypatch.setattr(vm_tools, "iso_maker", lambda: [])
    out = vm_cloudinit.write_seed(str(tmp_path / "seed.iso"), {"meta-data": b"x", "user-data": b"y"})
    assert oct(os.stat(out).st_mode & 0o777) == "0o600" and _read_iso(_bytes(out))[0] == "cidata"
    monkeypatch.setattr(vm_tools, "iso_maker", lambda: ["/usr/bin/genisoimage"])
    ran = []

    def run(argv, timeout):
        ran.append(argv)
        open(argv[argv.index("-output") + 1], "wb").close()

    vm_cloudinit.write_seed(str(tmp_path / "seed2.iso"), {"meta-data": b"x"}, run=run)
    assert ran[0][:2] == ["/usr/bin/genisoimage", "-output"] and "cidata" in ran[0]


@pytest.mark.parametrize("maker", [[], ["/usr/bin/genisoimage"]])
def test_the_seed_and_its_new_folder_are_on_the_drive_before_the_machine_is_listed(tmp_path, monkeypatch, maker):
    from backend.services import vm_tools

    folder = tmp_path / "vms" / "vm-new"
    folder.mkdir(parents=True)
    synced, fsync, modes, chmod = [], os.fsync, [], os.chmod
    monkeypatch.setattr(os, "chmod", lambda p, mode, **kw: (modes.append((str(p), mode)), chmod(p, mode, **kw))[1])
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(os.fstat(fd).st_ino), fsync(fd))[1])
    monkeypatch.setattr(vm_tools, "iso_maker", lambda: maker)

    def run(argv, timeout):
        open(argv[argv.index("-output") + 1], "wb").close()

    seed = vm_cloudinit.write_seed(str(folder / "seed.iso"), {"meta-data": b"x"}, run=run)
    # the disc itself, its name in the machine's folder, and that folder's name in the one above
    assert [os.stat(p).st_ino for p in (seed, folder, folder.parent)] == synced[:3]
    # said once more: ZFS makes a folder synced just before a cut again without its umask
    assert (str(folder), stat.S_IMODE(folder.stat().st_mode)) in modes


def test_cloud_create_makes_the_seed(client, auth_headers, monkeypatch, tmp_path):
    from backend.services import vm_host

    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 64 * 1024**3)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 2 * 1024**4)
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)
    img = {"name": "debian-13-genericcloud-amd64-20261130-2678.qcow2", "path": "/isos/d.qcow2"}
    monkeypatch.setattr(vm_host, "scan_isos", lambda *a, **k: [])
    monkeypatch.setattr(vm_host, "scan_disk_images", lambda *a, **k: [img])
    res = client.post(
        "/api/vms",
        json={
            "name": "web",
            "preset": "cloud",
            "cloud_image_id": "debian-13-cloud",
            "cloud_init": {"user": "anna", "ssh_keys": [PUB_LINE]},
        },
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    vm = res.json()
    assert vm["iso_path"].endswith("seed.iso") and os.path.exists(vm["iso_path"]) and vm["cloud_init_user"] == "anna"
    assert vm["disk_image_path"] == "/isos/d.qcow2" and vm["boot"]["order"] == "disk"
    bad = client.post(
        "/api/vms",
        json={"name": "web2", "preset": "cloud", "cloud_image_id": "debian-13-cloud", "cloud_init": {"user": "root"}},
        headers=auth_headers,
    )
    assert bad.status_code == 400 and bad.json()["text"]["msg_key"] == "srv.vmx_ci_user_bad"


# ---- typing ----


def test_keys_follow_the_layout():
    assert vm_keys.presses("zY", "de") == [("y",), ("shift", "z")]
    assert vm_keys.presses("@", "de") == [("alt_r", "q")]
    assert vm_keys.presses("a1", "fr") == [("q",), ("shift", "1")]
    assert vm_keys.presses("ñ", "es") == [("semicolon",)]
    assert vm_keys.presses("é", "es") == [("apostrophe",), ("e",)]
    assert vm_keys.presses("^", "de") == [("grave_accent",), ("spc",)]  # a dead key prints with a space
    assert vm_keys.presses("@\n", "en-us") == [("shift", "2"), ("ret",)]
    assert vm_keys.presses("~", "de", "windows") == [("alt_r", "bracket_right")]
    assert vm_keys.presses("~", "de", "linux") == [("alt_r", "bracket_right"), ("spc",)]


def test_characters_a_layout_cannot_type_are_refused():
    with pytest.raises(vm_keys.NotTypable) as e:
        vm_keys.presses("ok ß 日", "en-us")
    assert e.value.chars == ["ß", "日"]
    with pytest.raises(ValueError):
        vm_keys.presses("x", "jp")


def test_type_route(client, auth_headers, monkeypatch):
    from tests.vmr_helpers import rec

    vm_qemu._save_vms([rec("vm-type", "t", state="running")])
    monkeypatch.setattr(vm_qemu, "is_qemu_process_alive", lambda vm_id: True)
    sent = []
    monkeypatch.setattr(vm_keys, "time", types.SimpleNamespace(sleep=lambda s: None, monotonic=lambda: 0.0))
    monkeypatch.setattr(
        vm_qemu.qmp_engine,
        "execute",
        lambda vm_id, cmd, args, timeout=2.5: (cmd == "input-send-event" and sent.append(args)) or {"return": {}},
    )
    res = client.post("/api/vms/vm-type/type", json={"text": "Hi", "layout": "de"}, headers=auth_headers)
    assert res.json()["keys_sent"] == 2 and sent[0] == vm_keys.press_events(("shift", "h"))
    assert [e["data"]["down"] for e in sent[0]["events"]] == [True, True, False, False]
    bad = client.post("/api/vms/vm-type/type", json={"text": "日", "layout": "de"}, headers=auth_headers)
    assert bad.status_code == 400 and bad.json()["text"]["msg_key"] == "srv.vmx_type_unsupported" and len(sent) == 3


# ---- clipboard ----


def _fake_screen(sock, got):
    sock.sendall(b"RFB 003.008\n")
    sock.recv(12)
    sock.sendall(b"\x01\x01")
    sock.recv(1)
    sock.sendall(b"\x00\x00\x00\x00")
    sock.recv(1)
    sock.sendall(struct.pack(">HH", 800, 600) + b"\x00" * 16 + struct.pack(">I", 2) + b"vm")
    buf = b""
    while len(buf) < 8 or len(buf) < 8 + struct.unpack(">I", buf[4:8])[0]:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    got.append(buf)


def test_clipboard_text_goes_to_the_screen_as_cut_text(monkeypatch):
    ours, theirs = socket.socketpair()
    got = []
    t = threading.Thread(target=_fake_screen, args=(theirs, got))
    t.start()

    class Sock:  # the screen socket, already connected
        def __getattr__(self, name):
            return getattr(ours, name)

        def connect(self, path):
            return None

    monkeypatch.setattr(vm_clipboard.socket, "socket", lambda *a: Sock())
    assert vm_clipboard.set_text("/sock", "Grüße") == 5
    t.join(5)
    assert got[0][:4] == b"\x06\x00\x00\x00" and got[0][8:] == "Grüße".encode("latin-1")
    with pytest.raises(vm_clipboard.ClipboardError) as e:
        vm_clipboard.set_text("/sock", "日本")
    assert e.value.text_key == "srv.vmx_clip_charset"


def test_clipboard_route_needs_the_channel(client, auth_headers, monkeypatch):
    from tests.vmr_helpers import rec

    vm_qemu._save_vms([rec("vm-clip", "c", state="running")])
    monkeypatch.setattr(vm_qemu, "is_qemu_process_alive", lambda vm_id: True)
    res = client.post("/api/vms/vm-clip/agent/clipboard", json={"text": "x"}, headers=auth_headers)
    body = res.json()
    assert res.status_code == 409 and body["text_key"] == "srv.vmx_clip_needs_channel" and body["params"] == {}
    got = client.get("/api/vms/vm-clip/agent/clipboard", headers=auth_headers)
    assert got.status_code == 409 and got.json()["text_key"] == "srv.vmx_clip_get_console"


def test_cloud_init_without_a_preset_and_a_gateway(client, auth_headers, monkeypatch):
    """What the page sends: the downloaded image as disk_image_path, catalog_id, cloud_init."""
    from backend.services import vm_host

    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 64 * 1024**3)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 2 * 1024**4)
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)
    res = client.post(
        "/api/vms",
        json={
            "name": "web3",
            "catalog_id": "ubuntu-2404-cloud",
            "firmware": "uefi",
            "bridge": "nat",
            "cloud_init": {
                "user": "anna",
                "ssh_keys": [PUB_LINE],
                "static_ip": {"address": "10.9.8.7/24", "gateway": None},
            },
        },
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    vm = res.json()
    assert vm["iso_path"].endswith("seed.iso") and vm["catalog_id"] == "ubuntu-2404-cloud" and vm["bridge"] == "nat"
    label, files = _read_iso(_bytes(vm["iso_path"]))
    assert '"via": "10.9.8.1"' in files["network-config"].decode()  # the network's first address
