"""install.sh, re-audit of 3 Dec: the network moves to networkd only from a plain wired port, the
move is said done only while its way back has not run, Kiboto counts as started when it answers
"degraded", and a second run in the same start keeps the Secure Boot code the firmware waits for."""

import os
import subprocess
from pathlib import Path

INSTALL = (Path(__file__).resolve().parents[1] / "packaging" / "install.sh").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    start = INSTALL.index(f"{name}() {{")
    return INSTALL[start : INSTALL.index("\n}\n", start) + 3]


def _port(tmp_path, iface, kinds=(), stanza=""):
    net = tmp_path / "net" / iface
    net.mkdir(parents=True)
    for k in kinds:
        (net / k).mkdir()
    ifs = tmp_path / "interfaces"
    ifs.write_text(stanza, encoding="utf-8")
    env = {**os.environ, "KIBOTO_SYS_NET": str(tmp_path / "net"), "KIBOTO_IFUPDOWN": str(ifs)}
    script = _fn("plain_wired_port") + f'\nplain_wired_port "{iface}" && echo plain || echo not\n'
    return subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=env).stdout.strip()


def test_only_a_plain_wired_port_is_moved(tmp_path):
    assert _port(tmp_path / "a", "enp1s0", ["device"], "iface enp1s0 inet dhcp\n") == "plain"
    assert _port(tmp_path / "b", "wlp2s0", ["device", "wireless"], "iface wlp2s0 inet dhcp\n") == "not"
    assert _port(tmp_path / "c", "bond0", ["bonding"], "iface bond0 inet dhcp\n") == "not"
    assert _port(tmp_path / "d", "br0", ["bridge"], "iface br0 inet dhcp\n") == "not"
    assert _port(tmp_path / "e", "enp1s0.10", ["device"], "") == "not"  # a VLAN
    assert _port(tmp_path / "f", "veth0", [], "") == "not"  # no card behind it


def test_a_stanza_with_wifi_bond_or_bridge_options_keeps_ifupdown(tmp_path):
    wifi = "auto enp1s0\niface enp1s0 inet dhcp\n    wpa-ssid home\n"
    slave = "iface enp1s0 inet manual\n    bond-master bond0\n"
    assert _port(tmp_path / "a", "enp1s0", ["device"], wifi) == "not"
    assert _port(tmp_path / "b", "enp1s0", ["device"], slave) == "not"
    # another port's options don't count
    other = "iface enp1s0 inet dhcp\n\niface wlp2s0 inet dhcp\n    wpa-ssid home\n"
    assert _port(tmp_path / "c", "enp1s0", ["device"], other) == "plain"


def test_the_move_checks_the_port_first_and_says_done_only_before_the_way_back():
    step = _fn("network_to_networkd")
    assert step.index('plain_wired_port "$iface"') < step.index("apt_get install")
    assert "--on-active=120" in step and "-ge 60 ]" in step  # a minute of trying, inside two minutes
    done = step.index("  Done:")
    assert step.index("systemctl is-active -q kiboto-network-back.timer") < done


def _wait_up(tmp_path, code):
    bin_ = tmp_path / "bin"
    bin_.mkdir(parents=True)
    (bin_ / "curl").write_text(f"#!/bin/sh\nprintf '%s' '{code}'\n")
    (bin_ / "ip").write_text("#!/bin/sh\nexit 0\n")
    for f in ("curl", "ip"):
        (bin_ / f).chmod(0o755)
    script = (
        'say() { echo "$*"; }\ndie() { echo "die: $*"; exit 1; }\nsleep() { :; }\nDATA=/nonexistent\n'
        + _fn("wait_up")
        + "wait_up\n"
    )
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}
    return subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=env).stdout


def test_a_degraded_kiboto_counts_as_started_and_is_said(tmp_path):
    out = _wait_up(tmp_path / "a", "503")
    assert "die:" not in out and "reports a part that did not start" in out and "Kiboto is running." in out
    assert "reports a part" not in _wait_up(tmp_path / "b", "200")
    assert "die: Kiboto did not start" in _wait_up(tmp_path / "c", "000")


def _secure_boot(tmp_path, pending: bool, code: str | None):
    etc = tmp_path / "etc"
    etc.mkdir(parents=True)
    if code is not None:
        (etc / "secure-boot-code").write_text(code + "\n", encoding="utf-8")
    key = tmp_path / "mok.pub"
    key.write_text("k", encoding="utf-8")
    log = tmp_path / "mokutil.log"
    bin_ = tmp_path / "bin"
    bin_.mkdir(parents=True)
    said = "is already in the enrollment request" if pending else "is not enrolled"
    (bin_ / "mokutil").write_text(
        f'#!/bin/sh\necho "$*" >> {log}\ncase "$1" in --test-key) echo "{key} {said}" ;; esac\nexit 0\n'
    )
    (bin_ / "mokutil").chmod(0o755)
    fn = _fn("secure_boot_key")
    fn = (
        fn[: fn.index("  mkdir -p /etc/issue.d")] + '  echo "code=$sb_code"\n}\n'
    )  # the screen text is not written here
    script = (
        f'ETC={etc}\nSB_KEY={key}\nsay() {{ :; }}\ndie() {{ echo "die: $*"; exit 1; }}\n' + fn + "secure_boot_key\n"
    )
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}
    out = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=env).stdout
    calls = log.read_text(encoding="utf-8") if log.exists() else ""
    return (
        out,
        calls,
        (etc / "secure-boot-code").read_text(encoding="utf-8").strip() if (etc / "secure-boot-code").exists() else "",
    )


def test_a_second_run_keeps_the_code_the_firmware_is_waiting_for(tmp_path):
    out, calls, kept = _secure_boot(tmp_path / "a", pending=True, code="12345678")
    assert "code=12345678" in out and "--import" not in calls and kept == "12345678"


def test_a_first_run_queues_the_key_under_a_new_code(tmp_path):
    out, calls, kept = _secure_boot(tmp_path / "a", pending=False, code=None)
    assert "--import" in calls and len(kept) == 8 and f"code={kept}" in out


def test_a_request_under_a_lost_code_is_withdrawn_before_a_new_one(tmp_path):
    out, calls, kept = _secure_boot(tmp_path / "a", pending=True, code=None)
    assert "--revoke-import" in calls and "--import" in calls.split("--revoke-import", 1)[1] and len(kept) == 8
