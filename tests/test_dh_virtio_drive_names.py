"""Drive Health on a Kiboto OS machine in a VM: its disks are virtio (vda, or xvda on Xen), and the
detail and self-test routes answered 400 for them because they took only sd* and nvme* names. They
now take virtio names with the same strictness, and a sleeping one is never read without the
person's yes, like any other drive."""

import pytest

import backend.api.system as system_api


@pytest.fixture
def reads(monkeypatch):
    calls = []
    asleep = {"on": False}
    monkeypatch.setattr(system_api, "is_drive_asleep", lambda dev, **_kw: asleep["on"])
    monkeypatch.setattr(
        system_api, "read_smart_detail", lambda dev, wake=False, *_a, **_kw: calls.append((dev, wake)) or {"dev": dev}
    )
    return calls, asleep


@pytest.mark.parametrize("dev", ["vda", "vdb", "xvda", "/dev/vdc", "vdaa"])
def test_virtio_disks_have_a_detail(client, auth_headers, reads, dev):
    calls, _asleep = reads
    r = client.get("/api/disk_detail", params={"dev": dev}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert calls == [(dev.removeprefix("/dev/"), False)]  # read without waking


@pytest.mark.parametrize("dev", ["vd", "vd1", "vdaaa", "xvd", "vda1", "vda;reboot", "../vda", "hda"])
def test_other_names_are_still_refused(client, auth_headers, reads, dev):
    calls, _asleep = reads
    assert client.get("/api/disk_detail", params={"dev": dev}, headers=auth_headers).status_code == 400
    assert client.get("/api/disk/smart_tests", params={"dev": dev}, headers=auth_headers).status_code == 400
    assert calls == []


@pytest.mark.real_confirmations
def test_a_sleeping_virtio_disk_is_woken_only_after_a_yes(client, auth_headers, reads):
    calls, asleep = reads
    asleep["on"] = True
    r = client.get("/api/disk_detail", params={"dev": "vda", "wake": "true"}, headers=auth_headers)
    assert r.status_code == 428, r.text
    assert calls == []
    asleep["on"] = False  # awake: read at once, no yes needed
    assert (
        client.get("/api/disk_detail", params={"dev": "vda", "wake": "true"}, headers=auth_headers).status_code == 200
    )
    assert calls == [("vda", True)]


def test_virtio_disks_have_a_self_test_history(client, auth_headers):
    r = client.get("/api/disk/smart_tests", params={"dev": "vda"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["dev"] == "vda" and isinstance(r.json()["history"], list)
    assert (
        client.get("/api/disk/smart_tests", params={"dev": "/dev/xvdb"}, headers=auth_headers).json()["dev"] == "xvdb"
    )
