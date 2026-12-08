"""STORAGE-5: btrfs quotas are turned on only when a folder gets a limit, as simple quotas where the
kernel and btrfs-progs support them; a folder without a limit never turns them on for the pool.
btrfs is a fake here."""

import subprocess

from backend.hardware import fs_quota as fq


class Btrfs:
    """btrfs as a pool answers: quotas off until enabled; `simple` whether --simple is understood."""

    def __init__(self, quotas_on=False, simple=True):
        self.on, self.simple, self.calls = quotas_on, simple, []

    def __call__(self, cmd, timeout=20, capture_output=True, text=True):
        self.calls.append(cmd)
        rc = 0
        if cmd[1:3] == ["qgroup", "show"] and not self.on:
            rc = 1  # ERROR: can't list qgroups: quotas not enabled
        if cmd[1:3] == ["quota", "enable"]:
            if "--simple" in cmd and not self.simple:
                rc = 1
            else:
                self.on = True
        return subprocess.CompletedProcess(cmd, rc, "", "refused" if rc else "")

    def enabled(self):
        return [c for c in self.calls if c[1:3] == ["quota", "enable"]]


def _btrfs(tmp_path):
    return [{"device": "/dev/sdb", "mountpoint": str(tmp_path), "fstype": "btrfs", "options": "rw"}]


def test_a_folder_without_a_limit_never_turns_quotas_on(tmp_path):
    t = Btrfs()
    assert fq.apply(str(tmp_path), 0, t, _btrfs(tmp_path))["enforced"] is True
    assert t.enabled() == [] and not [c for c in t.calls if c[1:3] == ["qgroup", "limit"]]


def test_the_first_limit_turns_on_simple_quotas(tmp_path):
    t = Btrfs()
    assert fq.apply(str(tmp_path), 5 << 30, t, _btrfs(tmp_path))["method"] == "btrfs-qgroup"
    assert t.enabled() == [["btrfs", "quota", "enable", "--simple", str(tmp_path)]]
    assert t.calls[-1] == ["btrfs", "qgroup", "limit", str(5 << 30), str(tmp_path)]
    fq.apply(str(tmp_path), 6 << 30, t, _btrfs(tmp_path))
    assert len(t.enabled()) == 1  # on already: never enabled again


def test_full_quota_groups_where_simple_ones_are_not_supported(tmp_path):
    t = Btrfs(simple=False)
    assert fq.apply(str(tmp_path), 1 << 30, t, _btrfs(tmp_path))["enforced"] is True
    assert t.enabled() == [
        ["btrfs", "quota", "enable", "--simple", str(tmp_path)],
        ["btrfs", "quota", "enable", str(tmp_path)],
    ]


def test_taking_the_limit_off_clears_it_and_leaves_quotas_on(tmp_path):
    t = Btrfs(quotas_on=True)
    assert fq.apply(str(tmp_path), 0, t, _btrfs(tmp_path))["enforced"] is True
    assert t.calls[-1] == ["btrfs", "qgroup", "limit", "none", str(tmp_path)]
    assert t.enabled() == [] and not [c for c in t.calls if c[1:3] == ["quota", "disable"]]
