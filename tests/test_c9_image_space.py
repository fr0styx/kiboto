"""C9: Kiboto OS keeps Docker's images on the system disk; a download is refused while less than 4 GB
is free there, and install.sh says when the disk is under 64 GB."""

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import docker_proxy, runtime

GB = 1024**3


def _disk(free_gb, unreadable=()):
    def statvfs(path):
        if path in unreadable:
            raise PermissionError(path)
        return SimpleNamespace(f_bavail=int(free_gb * GB / 4096), f_frsize=4096)

    return statvfs


@pytest.fixture
def os_edition(monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)


def test_a_download_is_refused_while_the_system_disk_is_nearly_full(os_edition):
    why = docker_proxy.room_for_images(_disk(2.5))
    assert "Only 2.5 GB is free on the system disk" in why and "at least 4 GB" in why and "Clean up" in why
    assert docker_proxy.room_for_images(_disk(4)) == ""
    assert docker_proxy.room_for_images(_disk(120)) == ""


def test_dockers_own_folder_may_be_unreadable_its_parent_is_the_same_disk(os_edition):
    assert docker_proxy.room_for_images(_disk(1, unreadable={"/var/lib/docker"})) != ""
    assert docker_proxy.room_for_images(_disk(1, unreadable={"/var/lib/docker", "/var/lib"})) == ""


def test_beside_another_system_the_disk_is_the_hosts(monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert docker_proxy.room_for_images(_disk(0.1)) == ""


def test_the_refusal_says_insufficient_storage():
    said = docker_proxy._refusal(507, "full").decode()
    assert said.startswith("HTTP/1.1 507 Insufficient Storage") and '"message": "full"' in said


def test_only_a_download_asks_for_room():
    src = (Path(docker_proxy.__file__)).read_text()
    assert 'path == "/images/create" and "fromImage" in urllib.parse.parse_qs(query)' in src


@pytest.mark.parametrize("kb,said", [(30_000_000, True), (62_000_000, False)])
def test_install_says_a_small_system_disk(tmp_path, kb, said):
    sh = (Path(__file__).resolve().parents[1] / "packaging" / "install.sh").read_text()
    start = sh.index("disk_note() {")
    fn = sh[start : sh.index("\n}\n", start) + 3]
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "df").write_text(
        f"#!/bin/sh\necho 'Filesystem 1024-blocks Used Available Capacity Mounted'\necho '/dev/vda2 {kb} 1 1 1% /'\n"
    )
    (bin_ / "df").chmod(0o755)
    out = subprocess.run(
        ["sh", "-c", "say() { printf '%s\\n' \"$*\"; }\n" + fn + "disk_note"],
        env={**os.environ, "PATH": f"{bin_}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert ("64 GB or more is advised" in out) is said


def test_the_proxy_refuses_a_download_without_room_and_forwards_one_with_it(monkeypatch):
    import asyncio
    import tempfile

    import httpx

    tmp = tempfile.mkdtemp(dir="/tmp")  # a short path: a socket's name has a length limit
    monkeypatch.setenv("DATA_DIR", tmp)
    up, listen = os.path.join(tmp, "up.sock"), os.path.join(tmp, "p.sock")
    seen = []

    async def upstream_handle(r, w):
        head = await r.readuntil(b"\r\n\r\n")
        seen.append(head.decode().split("\r\n")[0])
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
        await w.drain()
        w.close()

    room = {"why": "Only 1.0 GB is free on the system disk"}
    monkeypatch.setattr(docker_proxy, "room_for_images", lambda: room["why"])

    async def scenario():
        upstream = await asyncio.start_unix_server(upstream_handle, path=up)
        proxy = await docker_proxy.serve(listen, up)
        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=listen), base_url="http://docker") as c:
            full = await c.post("/images/create?fromImage=nginx&tag=1.27")
            room["why"] = ""
            ok = await c.post("/images/create?fromImage=nginx&tag=1.27")
            listing = await c.get("/images/json")
        proxy.close()
        upstream.close()
        return full, ok, listing

    full, ok, listing = asyncio.run(scenario())
    assert full.status_code == 507 and "1.0 GB is free" in full.json()["message"]
    assert ok.status_code == 200 and listing.status_code == 200
    assert len(seen) == 2 and seen[0].startswith("POST /images/create?fromImage=nginx")
