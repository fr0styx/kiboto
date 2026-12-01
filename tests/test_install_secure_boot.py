"""Secure Boot on Kiboto OS: ZFS is signed with the machine's own DKMS key, which the firmware learns
once at the screen. The install used to stop when Secure Boot was on (found by the OS audit); it now
queues the key under a one-time code and carries on."""

import os
import subprocess
from pathlib import Path

from backend.services import secure_boot

INSTALL = Path(__file__).resolve().parents[1] / "packaging" / "install.sh"
VAR = "SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"


def _secure_boot(efivars) -> str:
    text = INSTALL.read_text(encoding="utf-8")
    fn = text[text.index("secure_boot_on() {") : text.index("}\n", text.index("secure_boot_on() {")) + 2]
    script = fn + "\nsecure_boot_on && echo on || echo off\n"
    env = {**os.environ, "KIBOTO_EFIVARS": str(efivars)}
    return subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=env).stdout.strip()


def test_secure_boot_is_read_from_the_firmware_variable(tmp_path):
    assert _secure_boot(tmp_path) == "off"  # no variable: a BIOS machine, or no EFI
    (tmp_path / VAR).write_bytes(bytes([6, 0, 0, 0, 0]))
    assert _secure_boot(tmp_path) == "off"
    (tmp_path / VAR).write_bytes(bytes([6, 0, 0, 0, 1]))
    assert _secure_boot(tmp_path) == "on"
    assert secure_boot.on(str(tmp_path)) is True  # the same reading on Kiboto's side


def test_with_secure_boot_on_the_install_queues_the_key_and_carries_on():
    text = INSTALL.read_text(encoding="utf-8")
    assert "KIBOTO_ALLOW_SECURE_BOOT" not in text and "Turn Secure Boot off in the firmware settings (often" not in text
    packages = text[text.index("packages() {") : text.index("\n}\n", text.index("packages() {"))]
    assert "secure_boot_on || die" in packages and "secure_boot_key" in packages  # only then, not on a plain failure
    key = text[text.index("secure_boot_key() {") : text.index("\n}\n", text.index("secure_boot_key() {"))]
    assert "dkms generate_mok" in key and "mokutil --test-key" in key
    # the code is never typed into a prompt: mokutil takes a hash of it, and the code stays root's
    assert 'mokutil --generate-hash="$sb_code"' in key and "--hash-file" in key
    assert "umask 077" in key and "secure-boot-code" in key and 'rm -f "$ETC/secure-boot.hash"' in key
    assert "/etc/issue.d/kiboto-secure-boot.issue" in key and "Enroll MOK" in key
    assert "mokutil " in text.split("TOOLS=")[1].split("\n")[0] or "mokutil" in text.split('TOOLS="')[1][:40]


def test_kiboto_tells_where_secure_boot_stands_without_reading_the_code(tmp_path, monkeypatch):
    monkeypatch.setattr(secure_boot, "CODE", str(tmp_path / "secure-boot-code"))
    monkeypatch.setattr(secure_boot, "EFIVARS", str(tmp_path))
    assert secure_boot.status() == "off"
    (tmp_path / VAR).write_bytes(bytes([6, 0, 0, 0, 1]))
    assert secure_boot.status() == "on"
    (tmp_path / "secure-boot-code").write_text("12345678\n")
    os.chmod(tmp_path / "secure-boot-code", 0)  # root's only: Kiboto only sees that it is there
    assert secure_boot.status() == "waiting"


def test_once_the_firmware_knows_the_key_the_code_goes_and_zfs_loads(tmp_path, monkeypatch):
    code, issue = tmp_path / "secure-boot-code", tmp_path / "kiboto-secure-boot.issue"
    monkeypatch.setattr(secure_boot, "CODE", str(code))
    monkeypatch.setattr(secure_boot, "ISSUE", str(issue))
    monkeypatch.setattr(secure_boot, "on", lambda efivars=None: True)
    ran = []
    answers = {"mokutil": (1, "/var/lib/dkms/mok.pub is not enrolled")}

    def run(cmd):
        ran.append(cmd)
        return answers.get(cmd[0], (0, ""))

    assert secure_boot.settle(run) is False and ran == []  # nothing waits: nothing asked
    code.write_text("12345678\n")
    issue.write_text("note")
    assert secure_boot.settle(run) is False and code.exists() and ["modprobe", "zfs"] not in ran
    answers["mokutil"] = (0, "/var/lib/dkms/mok.pub is already enrolled")
    assert secure_boot.settle(run) is True
    assert not code.exists() and not issue.exists() and ["modprobe", "zfs"] in ran


def test_a_missed_key_screen_is_asked_for_again_with_the_same_code(tmp_path, monkeypatch):
    """A12: the firmware forgets a request nobody answered, and the page said "waiting" for good."""
    code = tmp_path / "secure-boot-code"
    code.write_text("12345678\n")
    monkeypatch.setattr(secure_boot, "CODE", str(code))
    monkeypatch.setattr(secure_boot, "HASH", str(tmp_path / "secure-boot.hash"))
    monkeypatch.setattr(secure_boot, "on", lambda efivars=None: True)
    ran, hashes = [], []
    queued = {"now": ""}

    def run(cmd):
        ran.append(cmd)
        if cmd[:2] == ["mokutil", "--test-key"]:
            return 1, "not enrolled"
        if cmd[:2] == ["mokutil", "--list-new"]:
            return (0, queued["now"]) if queued["now"] else (1, "MokNew is empty")
        if cmd[1].startswith("--generate-hash="):
            return 0, "$6$salt$hashed\nmokutil: a note on stderr"
        if cmd[:2] == ["mokutil", "--import"]:
            hashes.append(Path(cmd[-1]).read_text())
            return 0, ""
        return 0, ""

    assert secure_boot.settle(run) is False
    assert ["mokutil", "--generate-hash=12345678"] in ran and hashes == ["$6$salt$hashed\n"]
    assert not (tmp_path / "secure-boot.hash").exists() and code.exists()
    ran.clear()
    queued["now"] = "[key 1]\nSHA1 Fingerprint: ab:cd"
    assert secure_boot.settle(run) is False and not any("--generate-hash" in c[1] for c in ran)  # still queued


def test_secure_boot_turned_off_loads_zfs_and_keeps_the_code(tmp_path, monkeypatch):
    code, issue = tmp_path / "secure-boot-code", tmp_path / "kiboto-secure-boot.issue"
    code.write_text("12345678\n")
    issue.write_text("note")
    monkeypatch.setattr(secure_boot, "CODE", str(code))
    monkeypatch.setattr(secure_boot, "ISSUE", str(issue))
    monkeypatch.setattr(secure_boot, "EFIVARS", str(tmp_path))  # no SecureBoot variable: off
    assert secure_boot.status() == "off"  # a code left over is not "waiting"
    ran = []
    assert secure_boot.settle(lambda cmd: ran.append(cmd) or (1, "not enrolled")) is False
    assert ["modprobe", "zfs"] in ran  # ZFS loads without the key
    assert code.exists() and issue.exists()  # kept for the day Secure Boot is on again


def test_a_code_that_is_not_ours_is_never_handed_to_mokutil(tmp_path, monkeypatch):
    code = tmp_path / "secure-boot-code"
    code.write_text("12; rm -rf /\n")
    monkeypatch.setattr(secure_boot, "CODE", str(code))
    ran = []
    assert secure_boot.queue_again(lambda cmd: ran.append(cmd) or (1, "MokNew is empty")) is False
    assert ran == [["mokutil", "--list-new"]]


def test_the_boot_unit_settles_secure_boot_before_the_pools_come_back():
    text = (Path(__file__).resolve().parents[1] / "backend" / "services" / "pools_at_boot.py").read_text()
    main = text[text.index("def main()") :]
    assert main.index("secure_boot.settle(") < main.index("bring_back_all")


def test_ci_installs_with_secure_boot_on_and_answers_the_key_manager():
    root = Path(__file__).resolve().parents[1]
    sh = (root / "scripts" / "os_install_check.sh").read_text()
    assert "OVMF_CODE_4M.secboot.fd" in sh and "OVMF_VARS_4M.ms.fd" in sh and "smm=on" in sh
    restart = sh[sh.index('stage "The same after a restart"') :]
    for words in ("Press any key to perform MOK management", "Enroll MOK", "Enroll the key", "Password", "Reboot"):
        assert words in restart
    # the code is read inside the machine and typed through the monitor, never printed
    assert 'sb_code=$($SSH "cat /etc/kiboto/secure-boot-code"' in restart and 'say "$sb_code' not in sh
    assert "mokutil --test-key /var/lib/dkms/mok.pub | grep -q 'already enrolled'" in sh
    import yaml

    job = yaml.safe_load((root / ".github" / "workflows" / "ci.yml").read_text())["jobs"]["os-secure-boot"]
    assert job["with"] == {"early": True, "fast": True, "secure_boot": True}


def test_the_boot_unit_hands_its_own_runner_to_secure_boot(monkeypatch):
    from backend.services import pools_at_boot

    seen = {}
    monkeypatch.setattr(secure_boot, "settle", lambda run: seen.setdefault("run", run))
    monkeypatch.setattr(pools_at_boot.pool_registry, "bring_back_all", lambda run: {})
    monkeypatch.setattr(pools_at_boot, "_run", lambda cmd: (0, "out of " + cmd[0], "err"))
    assert pools_at_boot.main() == 0
    assert seen["run"](["mokutil", "--test-key"]) == (0, "out of mokutil\nerr")


def test_the_boot_unit_also_runs_for_a_key_on_a_machine_with_no_pools_yet():
    """Found by CI's Secure Boot check: the unit ran only when a pool record existed, so on a fresh
    machine the code and the note stayed after the key was enrolled."""
    unit = (Path(__file__).resolve().parents[1] / "packaging" / "kiboto-pools.service").read_text()
    assert "ConditionPathExists=|/var/lib/kiboto/storage/pools.json" in unit
    assert "ConditionPathExists=|/etc/kiboto/secure-boot-code" in unit
    assert "ConditionPathExists=/var" not in unit  # a plain condition would still demand the record


def test_the_boot_unit_may_run_what_settling_the_key_needs(monkeypatch):
    """Found by CI's Secure Boot check: the boot unit runs only the programs on its list, and mokutil
    and modprobe were not on it, so settle() saw no answer and the code stayed (the test above fakes
    the runner, so it could not see that)."""
    from backend.services import pools_at_boot

    ran = []

    def fake_run(cmd, **kw):
        ran.append(cmd)
        return type("R", (), {"returncode": 0, "stdout": "/var/lib/dkms/mok.pub is already enrolled", "stderr": ""})()

    monkeypatch.setattr(pools_at_boot.subprocess, "run", fake_run)
    for cmd in (["mokutil", "--test-key", secure_boot.KEY], ["modprobe", "zfs"]):
        assert pools_at_boot._run(cmd)[0] == 0
    assert ran == [["mokutil", "--test-key", secure_boot.KEY], ["modprobe", "zfs"]]
    assert pools_at_boot._run(["rm", "-rf", "/"])[0] == 126  # still nothing off the list


def test_secure_boot_turned_on_after_the_install_asks_for_the_key(tmp_path, monkeypatch):
    """A6: a firmware reset turned Secure Boot on; ZFS did not load, the page said "on", nothing asked."""
    code = tmp_path / "etc" / "secure-boot-code"
    issue = tmp_path / "issue.d" / "kiboto-secure-boot.issue"
    key = tmp_path / "mok.pub"
    key.write_text("key")
    monkeypatch.setattr(secure_boot, "CODE", str(code))
    monkeypatch.setattr(secure_boot, "HASH", str(tmp_path / "secure-boot.hash"))
    monkeypatch.setattr(secure_boot, "ISSUE", str(issue))
    monkeypatch.setattr(secure_boot, "KEY", str(key))
    monkeypatch.setattr(secure_boot, "on", lambda efivars=None: True)
    answer = {"test": "not enrolled", "import": 0}

    def run(cmd):
        if cmd[:2] == ["mokutil", "--test-key"]:
            return 1, answer["test"]
        if cmd[:2] == ["mokutil", "--list-new"]:
            return 1, "MokNew is empty"
        if cmd[1].startswith("--generate-hash="):
            return 0, "$6$salt$hashed"
        if cmd[:2] == ["mokutil", "--import"]:
            return answer["import"], ""
        return 0, ""

    assert secure_boot.settle(run) is False
    written = code.read_text().strip()
    assert len(written) == 8 and written.isdigit() and written in issue.read_text()
    assert secure_boot.status() == "waiting"
    code.unlink()
    issue.unlink()
    answer["import"] = 1  # the firmware refused it: no code is left saying "waiting"
    assert secure_boot.start_enrolling(run) is False and not code.exists() and not issue.exists()
    answer["test"] = "SHA1 already enrolled"
    assert secure_boot.start_enrolling(run) is False and not code.exists()
