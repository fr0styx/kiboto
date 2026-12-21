"""lxc-1: where light machines can run. Kiboto OS needs only the lxc tools; Companion offers them
only when every self-check passes (user namespaces, a cgroup v2 namespace of its own it may write
to, no AppArmor confinement, newuidmap/newgidmap, the lxc tools), and says which failed."""

import subprocess

import pytest

from backend import runtime
from backend.services import lxc_probe as p

GOOD_MOUNTS = "30 25 0:26 / /sys/fs/cgroup rw,nosuid,nodev,noexec,relatime - cgroup2 cgroup2 rw\n"
RO_MOUNTS = GOOD_MOUNTS.replace("/sys/fs/cgroup rw,", "/sys/fs/cgroup ro,")


@pytest.fixture(autouse=True)
def _fresh():
    p.forget()
    yield
    p.forget()


def _box(
    tmp_path,
    controllers="cpuset cpu io memory pids",
    own="0::/",
    mounts=GOOD_MOUNTS,
    label="unconfined",
    caps="00000000a80435fb",
):
    cg = tmp_path / "cgroup"
    proc = tmp_path / "proc"
    (proc / "self" / "attr" / "apparmor").mkdir(parents=True)
    cg.mkdir()
    if controllers is not None:
        (cg / "cgroup.controllers").write_text(controllers + "\n")
    (proc / "self" / "cgroup").write_text(own + "\n")
    (proc / "self" / "mountinfo").write_text(mounts.replace("/sys/fs/cgroup", str(cg)))
    if label is not None:
        (proc / "self" / "attr" / "apparmor" / "current").write_text(label + "\n")
    (proc / "self" / "status").write_text(f"Name:\tpython3\nCapEff:\t{caps}\n")
    return str(cg), str(proc)


def _run(rc=0):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, rc, "", "")

    run.calls = calls
    return run


ALL = {"newuidmap", "newgidmap", "lxc-create", "lxc-start", "lxc-stop", "lxc-info", "tar", "xz"}


def _which(have=ALL):
    return lambda t: f"/usr/bin/{t}" if t in have else None


def test_everything_set_up_passes(tmp_path):
    cg, proc = _box(tmp_path)
    run = _run()
    got = p.check(run=run, which=_which(), cgroup=cg, proc=proc)
    assert got == dict.fromkeys(p.CHECKS, True)
    assert run.calls == [["unshare", "--user", "--map-root-user", "true"]]


@pytest.mark.parametrize(
    ("box", "rc", "have", "failed"),
    [
        ({}, 1, ALL, {"userns"}),
        ({"controllers": None}, 0, ALL, {"cgroup"}),  # cgroup v1 or nothing there
        ({"controllers": "cpuset io pids"}, 0, ALL, {"cgroup"}),  # cpu and memory not handed down
        ({"own": "0::/system.slice/docker-abc.scope"}, 0, ALL, {"cgroup"}),  # the host's tree
        ({"label": "docker-default (enforce)"}, 0, ALL, {"apparmor", "cgroup"}),  # read-only and can't remount
        ({"label": "docker-default (enforce)", "mounts": GOOD_MOUNTS}, 0, ALL, {"apparmor"}),
        ({"label": None}, 0, ALL, set()),  # no AppArmor on the host at all
        ({}, 0, ALL - {"newgidmap"}, {"idmap_tools"}),
        ({"caps": "00000000a80425fb"}, 0, ALL, {"net_admin"}),  # Docker's default set: no NET_ADMIN
        ({"caps": "zz"}, 0, ALL, {"net_admin"}),
        ({}, 0, ALL - {"lxc-info"}, {"lxc_tools"}),  # the core image has no lxc
        ({}, 0, ALL - {"xz"}, {"lxc_tools"}),  # lxc-create's local template refuses to unpack without xz
    ],
)
def test_each_check_fails_on_its_own(tmp_path, box, rc, have, failed):
    if box.get("label", "unconfined") != "unconfined" and "mounts" not in box:
        box = {**box, "mounts": RO_MOUNTS}
    cg, proc = _box(tmp_path, **box)
    if box.get("mounts") == GOOD_MOUNTS:
        import os

        os.chmod(cg, 0o755)
    got = p.check(run=_run(rc), which=_which(have), cgroup=cg, proc=proc)
    assert {k for k, ok in got.items() if not ok} == failed


def test_a_read_only_cgroup_passes_when_it_may_be_remounted(tmp_path):
    cg, proc = _box(tmp_path, mounts=RO_MOUNTS)
    assert p.cgroup_ok(cg, proc, unconfined=True)
    assert not p.cgroup_ok(cg, proc, unconfined=False)


def test_unshare_missing_is_a_failed_check():
    def missing(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    assert p.userns_ok(missing) is False


def test_kiboto_os_needs_only_the_tools(monkeypatch):
    monkeypatch.setattr(runtime, "edition", lambda: "os")
    assert p.status(which=_which()) == {"here": True, "edition": "os", "why": "", "checks": []}
    assert p.status(which=_which(set()))["why"] == "tools_missing"


def test_by_hand_on_some_linux_is_not_offered(monkeypatch):
    monkeypatch.setattr(runtime, "edition", lambda: "other")
    assert p.status() == {"here": False, "edition": "other", "why": "not_supported", "checks": []}


def test_companion_says_which_checks_failed_and_keeps_the_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "edition", lambda: "companion")
    cg, proc = _box(tmp_path, own="0::/docker/abc")
    run = _run()
    got = p.status(run=run, which=_which(), cgroup=cg, proc=proc)
    assert got["here"] is False and got["why"] == "companion_setup"
    assert {c["id"]: c["ok"] for c in got["checks"]} == {
        "userns": True,
        "cgroup": False,
        "apparmor": True,
        "net_admin": True,
        "idmap_tools": True,
        "lxc_tools": True,
    }
    p.status(run=run, which=_which(), cgroup=cg, proc=proc)
    assert len(run.calls) == 1  # kept until Kiboto restarts
    cg2, proc2 = _box(tmp_path / "b")
    assert p.status(fresh=True, run=run, which=_which(), cgroup=cg2, proc=proc2)["here"] is True
