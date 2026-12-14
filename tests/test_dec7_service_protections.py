"""OS10-DOOR-14: the web process gets the protections ADR 0006 promises (a read-only system but for its
own folders, a /tmp of its own, only the address families it uses), also on a machine set up before;
the root service gets those that leave its mounts to the whole machine."""

import configparser
import os

import pytest

from backend.services import web_user

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _runner():
    ran = []

    def do(cmd, timeout=600):
        ran.append(cmd)
        return 0, ""

    return ran, do


def _directives(text):
    found = {}
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            found.setdefault(key.strip(), []).append(value.strip())
    return found


def test_the_web_process_gets_a_read_only_system_its_own_tmp_and_few_address_families():
    got = _directives(web_user.unit_text("/var/lib/kiboto", "/mnt/storage"))
    assert got["ProtectSystem"] == ["strict"] and got["PrivateTmp"] == ["yes"]
    assert got["ReadWritePaths"] == ["/var/lib/kiboto -/mnt -/media -/run/kiboto-vms"]
    assert got["RestrictAddressFamilies"] == ["AF_UNIX AF_INET AF_INET6 AF_NETLINK"]
    assert got["NoNewPrivileges"] == ["yes"] and got["User"] == ["kiboto"]  # as before


@pytest.mark.parametrize(
    "pool, extra",
    [("/srv/pools", " -/srv/pools"), ("/mnt/elsewhere", ""), ("/srv/my pools", ""), ("relative", ""), ("/a%b", "")],
)
def test_a_storage_root_elsewhere_stays_writable_when_a_unit_can_name_it(pool, extra):
    got = _directives(web_user.unit_text("/var/lib/kiboto", pool))
    assert got["ReadWritePaths"] == ["/var/lib/kiboto -/mnt -/media -/run/kiboto-vms" + extra]


def test_a_data_folder_a_unit_cannot_name_keeps_kiboto_starting():
    got = _directives(web_user.unit_text("/var/lib/my kiboto", "/mnt/storage"))
    assert "ProtectSystem" not in got and got["User"] == ["kiboto"]


def test_a_drop_in_from_before_is_brought_up_to_date_at_the_doors_start(tmp_path):
    data, drop_in, off, managed = tmp_path / "data", tmp_path / "web-user.conf", tmp_path / "off", tmp_path / "managed"
    data.mkdir()
    managed.write_text("x\n")
    drop_in.write_text(web_user.UNIT)  # what an older Kiboto wrote
    ran, do = _runner()
    assert web_user.default(do, str(drop_in), str(off), str(managed), str(data)) == (
        "already on (protections brought up to date)"
    )
    assert drop_in.read_text() == web_user.unit_text(str(data)) and ran[-1] == ["systemctl", "daemon-reload"]
    written = len(ran)  # with the groups joined (render came later)
    assert web_user.default(do, str(drop_in), str(off), str(managed), str(data)) == "already on"
    assert len(ran) == written  # nothing to write the second time


def test_turning_it_on_writes_the_protections(tmp_path, monkeypatch):
    for name in ("_homes", "_apps_root"):
        monkeypatch.setattr(web_user, name, lambda: "")
    monkeypatch.setattr(web_user, "_pool_roots", lambda: [])
    monkeypatch.setattr(web_user, "_vm_folders", lambda data_dir: [])
    monkeypatch.setattr(web_user, "keep_roots_own", lambda d: [])
    data, drop_in = tmp_path / "data", tmp_path / "d" / "web-user.conf"
    data.mkdir()
    _ran, do = _runner()
    assert web_user.turn_on(do, str(drop_in), str(data), str(tmp_path / "off")) == []
    assert "ProtectSystem=strict" in drop_in.read_text() and f"ReadWritePaths={data} " in drop_in.read_text()


def _unit(name):
    unit = configparser.ConfigParser(strict=False, interpolation=None)
    unit.optionxform = str
    with open(os.path.join(ROOT, "packaging", name), encoding="utf-8") as f:
        unit.read_string(f.read())
    return dict(unit["Service"])


def test_the_root_service_takes_what_leaves_its_mounts_to_the_machine():
    door = _unit("kiboto-door.service")
    assert door["NoNewPrivileges"] == "yes" and door["LockPersonality"] == "yes"
    assert door["RestrictRealtime"] == "yes" and door["SystemCallErrorNumber"] == "EPERM"
    assert door["SystemCallFilter"] == "~@obsolete @cpu-emulation"
    # nothing that gives it a file system of its own: its mounts must reach the whole machine
    for own in ("ProtectSystem", "PrivateTmp", "ReadWritePaths", "ProtectHome", "ProtectKernelModules"):
        assert own not in door, own
    for own in ("ProtectKernelTunables", "ProtectControlGroups", "PrivateDevices", "MountFlags", "PrivateMounts"):
        assert own not in door, own


def test_the_web_unit_itself_stays_as_root_needs_it():
    web = _unit("kiboto.service")
    for own in ("ProtectSystem", "PrivateTmp", "NoNewPrivileges", "User"):
        assert own not in web, own  # with the web user only: run as root, Kiboto mounts and writes /etc itself
