"""lxc-1: LXC itself reads the configuration Kiboto writes (only where LXC is installed: Kiboto OS
and the full Companion image; skipped elsewhere, as on a Mac)."""

import shutil
import subprocess
import sys

import pytest

from backend.services import lxc_rules

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux") or not shutil.which("lxc-info"), reason="LXC is not installed here"
)


def test_lxc_reads_kibotos_config(tmp_path):
    spec = {
        "name": "web-1",
        "distro": "debian",
        "release": "trixie",
        "cpus": 2,
        "memory_mb": 512,
        "network": "nat",
        "shares": [{"path": str(tmp_path), "target": "share", "read_only": True}],
        "nesting": False,
        "autostart": True,
    }
    (tmp_path / "web-1").mkdir()
    rootfs = str(tmp_path / "web-1" / "rootfs")
    (tmp_path / "web-1" / "config").write_text(lxc_rules.build_config(spec, rootfs, 16 * 65536, 2, "lxcbr0"))
    done = subprocess.run(
        ["lxc-info", "-n", "web-1", "-P", str(tmp_path), "-c", "lxc.uts.name", "-c", "lxc.start.auto"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "web-1" in done.stdout and "1" in done.stdout
