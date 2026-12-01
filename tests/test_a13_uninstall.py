"""A13: uninstalling takes off what Kiboto wrote into the system (the paths are the modules' own)."""

from __future__ import annotations

import os
import re
from pathlib import Path

from backend.services import boot_environments, host_basics, security_updates, ssh_admin, vm_passthrough

HERE = os.path.dirname(__file__)


def _uninstall() -> str:
    text = Path(HERE, "..", "packaging", "install.sh").read_text(encoding="utf-8")
    return re.search(r"\nuninstall\(\) \{\n(.*?)\n\}\n", text, re.S).group(1)


def test_every_file_kiboto_writes_into_the_system_is_removed():
    body = _uninstall()
    written = [
        "/etc/apt/preferences.d/kiboto-debian13.pref",
        boot_environments.APT_HOOK,
        boot_environments.GRUB_SCRIPT,
        security_updates.APT_CONF,
        security_updates.GRUB_CONF,
        *security_updates.HOOKS,
        ssh_admin.SUDOERS,
        os.path.join("/etc/ssh/sshd_config.d", host_basics.IMAGE_SSH),  # SSHD_DIR is a test folder here
        os.path.join("/etc/ssh/sshd_config.d", host_basics.SIGN_IN_FILE),
        vm_passthrough.USB_RULES,
    ]
    missing = [p for p in written if p not in body]
    assert not missing, missing
    assert "update-grub" in body and "smb.conf.debian" in body
    assert "userdel -r kibadmin" in body.split('"--purge" ]; then', 1)[1]  # the account only with --purge
