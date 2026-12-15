"""setcv-d: System › Diagnostics became one list and one side sheet, but who may run each tool did not
change. The server's checks on every read behind the list stay as they were: a kid or a guest is
refused all of them, an adult without system:config is refused the ones that needed it, and only
storage:admin adds up a shared folder's space. Each refusal comes from the route's scope check,
before anything runs on the machine."""

import pytest

from backend.users_db import create_user

# the tools' reads that system:view or system:config opens (unchanged)
VIEW_READS = [
    "/api/system/machine/pressure",
    "/api/system/machine/vmstat",
    "/api/system/machine/processes",
    "/api/system/machine/mounts",
    "/api/system/machine/hardware-inventory",
    "/api/system/machine/thermal-zones",
    "/api/system/machine/boot-profile",
    "/api/system/machine/failed-units",
    "/api/system/machine/hardware-security",
    "/api/system/machine/hugepages",
    "/api/system/machine/fd-limits",
    "/api/system/machine/inotify",
    "/api/system/machine/pcie-links",
    "/api/system/machine/acpi-wakeup",
    "/api/system/machine/interrupts",
    "/api/system/machine/timers",
    "/api/system/machine/cron",
    "/api/system/machine/modules",
    "/api/system/machine/sysctl",
    "/api/system/machine/clocksource",
    "/api/system/machine/cpu-mitigations",
    "/api/system/machine/logins",
    "/api/network/diagnostics/interfaces",
]
# what only system:config opens: the page itself, the kernel log, the network probes, the support file
CONFIG_READS = ["/api/system/machine", "/api/system/machine/kernel-diagnostics", "/api/system/diagnostics-bundle"]
CONFIG_WRITES = [
    ("/api/network/diagnostics/ping", {"target": "192.0.2.1"}),
    ("/api/network/diagnostics/dns", {"target": "example.com"}),
    ("/api/system/diagnostics-bundle", {}),
]
# where the space goes: storage:admin
SPACE_READ = "/api/storage/analysis/media"
SPACE_WRITE = ("/api/storage/analysis", {"share": "media"})


def _login(client, username, role_id, password="GoodPass123!"):
    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.mark.parametrize("role", ["kid", "guest"])
def test_a_kid_or_a_guest_is_refused_every_tool(client, role):
    h = _login(client, f"dgt_{role}", role)
    for path in VIEW_READS + CONFIG_READS + [SPACE_READ]:
        assert client.get(path, headers=h).status_code == 403, path
    for path, body in CONFIG_WRITES + [SPACE_WRITE]:
        assert client.post(path, json=body, headers=h).status_code == 403, path


@pytest.mark.parametrize("role", ["share_user", "storage_admin"])
def test_an_adult_without_system_config_is_still_refused_what_needed_it(client, role):
    h = _login(client, f"dgt_{role}", role)
    for path in CONFIG_READS:
        assert client.get(path, headers=h).status_code == 403, path
    for path, body in CONFIG_WRITES:
        assert client.post(path, json=body, headers=h).status_code == 403, path


def test_only_storage_admin_adds_up_a_folders_space(client):
    h = _login(client, "dgt_adult", "share_user")
    assert client.get(SPACE_READ, headers=h).status_code == 403
    assert client.post(SPACE_WRITE[0], json=SPACE_WRITE[1], headers=h).status_code == 403
