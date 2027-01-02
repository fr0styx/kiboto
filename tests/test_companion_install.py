"""Companion install recipes should work on plain Linux and survive an external update."""

import re
import shlex
import xml.etree.ElementTree as ET
from pathlib import Path
from textwrap import dedent

import pytest
import yaml

from backend import config
from backend.services import app_catalog, self_updater, vm_household

ROOT = Path(__file__).resolve().parents[1]
GUIDE = (ROOT / "docs/INSTALLATION.md").read_text(encoding="utf-8")


def _compose(name):
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))["services"]["kiboto"]


def test_plain_linux_does_not_create_vendor_directories_or_override_the_pool():
    app = _compose("docker-compose.linux.yml")
    for volume in app["volumes"]:
        assert not volume.startswith(("/zettos:", "/mnt/user:", "/var/local/emhttp:"))


@pytest.mark.parametrize(
    "name, default", [("docker-compose.linux.yml", "/mnt/storage"), ("docker-compose.yml", "/mnt/user")]
)
@pytest.mark.parametrize("custom", ["", "/mnt/tank"])
def test_apps_and_host_see_the_same_pool(name, default, custom, monkeypatch):
    pool = custom or default
    text = (ROOT / name).read_text(encoding="utf-8")
    services = yaml.safe_load(text.replace("${STORAGE_POOL_PATH:-" + default + "}", pool))["services"]
    for service in ("kiboto", "kiboto-docker"):
        assert f"POOL_PATH={pool}" in services[service]["environment"]
    mode = ",rslave" if name == "docker-compose.linux.yml" else ""
    assert f"{pool}:{pool}:rw{mode}" in services["kiboto"]["volumes"]
    assert f"{pool}:{pool}:ro{mode}" in services["kiboto-docker"]["volumes"]
    if name == "docker-compose.linux.yml":
        assert f"{pool}:{pool}:rw,rslave" in services["kiboto-samba"]["volumes"]

    # The catalog gives Docker the paths it writes inside Companion, with no translation.
    monkeypatch.setattr(config, "POOL_PATH", pool)
    mounts = [{"Source": v.split(":")[0], "Destination": v.split(":")[1]} for v in services["kiboto"]["volumes"]]
    assert app_catalog._root_from_mounts(mounts, "/fallback") == f"{pool}/appdata"


def _check_rules(rules):
    assert rules == self_updater.narrow_device_rules(rules)
    assert "c 10:229 rwm" not in rules  # the /dev bind also exposes /host/dev/fuse


def _check_service(app):
    assert int(app["stop_grace_period"].removesuffix("s")) >= max(vm_household.WAITS) + 30
    assert not any("/dev/fuse" in v for v in app["volumes"] + app.get("devices", []))
    _check_rules(app["device_cgroup_rules"])


@pytest.mark.parametrize("name", ["docker-compose.linux.yml", "docker-compose.yml"])
def test_compose_guest_shutdown_and_optional_devices(name):
    _check_service(_compose(name))


def test_install_guide_compose_recipes():
    examples = re.findall(r"^\s*```yaml\n(.*?)^\s*```", GUIDE, re.MULTILINE | re.DOTALL)
    apps = [
        yaml.safe_load(dedent(block))["services"]["kiboto"] for block in examples if "container_name: kiboto\n" in block
    ]
    assert len(apps) >= 3
    for app in apps:
        _check_service(app)
        pool = next(item.split("=", 1)[1] for item in app["environment"] if item.startswith("POOL_PATH="))
        assert f"{pool}:{pool}:rw" in app["volumes"]


def _check_flags(flags):
    args = shlex.split(flags)
    timeout = next(arg.split("=")[1] for arg in args if arg.startswith("--stop-timeout="))
    assert int(timeout) >= max(vm_household.WAITS) + 30
    assert "/dev/fuse" not in flags
    _check_rules([arg.split("=")[1] for arg in args if arg.startswith("--device-cgroup-rule=")])


def test_unraid_guest_shutdown_and_optional_devices():
    root = ET.parse(ROOT / "unraid/kiboto.xml").getroot()
    _check_flags(root.findtext("ExtraParams"))


def test_cli_guest_shutdown_and_optional_devices():
    command = GUIDE.split("--name kiboto \\", 1)[1].split("ghcr.io/", 1)[0]
    _check_flags(command.replace("\\\n", " "))
