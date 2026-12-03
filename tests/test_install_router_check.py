"""install.sh's move to systemd-networkd keeps the new network when the port has an address (the DHCP
lease, or the static one) and the router answers ARP. Some routers drop ping: with only a ping the
move always went back. A ping answer still counts, but is not needed."""

import os
import subprocess
from pathlib import Path

INSTALL = (Path(__file__).resolve().parents[1] / "packaging" / "install.sh").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    start = INSTALL.index(f"{name}() {{")
    return INSTALL[start : INSTALL.index("\n}\n", start) + 3]


def _answers(tmp_path, *, addr="", route="", ping_ok=False, has_ping=True, neigh="", gw="192.168.1.1"):
    """router_answers on a pretend machine: `ip` answers from these, every command is logged."""
    bin_ = tmp_path / "bin"
    bin_.mkdir(parents=True)
    log = tmp_path / "log"
    (tmp_path / "addr").write_text(addr)
    (tmp_path / "route").write_text(route)
    (tmp_path / "neigh").write_text(neigh)
    (bin_ / "ip").write_text(
        f"""#!/bin/sh
echo "ip $*" >> {log}
case "$*" in
  "-4 -o addr show dev "*) cat {tmp_path / "addr"} ;;
  "-4 route show default dev "*) cat {tmp_path / "route"} ;;
  "neigh show "*) cat {tmp_path / "neigh"} ;;
esac
"""
    )
    tools = {"ip": None, "python3": f'#!/bin/sh\necho "python3 $*" >> {log}\n'}
    if has_ping:
        tools["ping"] = f'#!/bin/sh\necho "ping $*" >> {log}\nexit {0 if ping_ok else 1}\n'
    for name, text in tools.items():
        if text is not None:
            (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    # the commands the function uses besides those: from the system, but no system ping
    for tool in ("sed", "head", "grep", "cat"):
        found = next((d for d in ("/usr/bin", "/bin") if os.path.exists(f"{d}/{tool}")), None)
        if found:
            os.symlink(f"{found}/{tool}", bin_ / tool)
    script = "sleep() { :; }\n" + _fn("router_answers") + f'router_answers enp1s0 "{gw}" && echo yes || echo no\n'
    env = {**os.environ, "PATH": str(bin_)}
    out = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, env=env).stdout.strip()
    return out, log.read_text() if log.exists() else ""


ADDR = "2: enp1s0    inet 192.168.1.20/24 metric 1024 brd 192.168.1.255 scope global dynamic enp1s0\n"
ROUTE = "default via 192.168.1.254 proto dhcp src 192.168.1.20 metric 1024\n"


def test_a_router_that_drops_ping_but_answers_arp_keeps_the_new_network(tmp_path):
    out, log = _answers(tmp_path, addr=ADDR, neigh="192.168.1.1 lladdr 00:11:22:33:44:55 REACHABLE\n")
    assert out == "yes"
    assert "ping -c1 -W2 192.168.1.1" in log  # sent anyway: it makes the kernel ask by ARP
    assert "ip neigh show 192.168.1.1 dev enp1s0" in log


def test_an_answer_learned_a_while_ago_still_counts(tmp_path):
    assert _answers(tmp_path / "a", addr=ADDR, neigh="192.168.1.1 lladdr 00:11:22:33:44:55 STALE\n")[0] == "yes"
    assert _answers(tmp_path / "b", addr=ADDR, neigh="192.168.1.1 lladdr 00:11:22:33:44:55 router DELAY\n")[0] == "yes"


def test_no_arp_answer_and_no_ping_answer_goes_back(tmp_path):
    assert _answers(tmp_path / "a", addr=ADDR, neigh="192.168.1.1 INCOMPLETE\n")[0] == "no"
    assert _answers(tmp_path / "b", addr=ADDR, neigh="192.168.1.1 FAILED\n")[0] == "no"
    assert _answers(tmp_path / "c", addr=ADDR, neigh="")[0] == "no"


def test_a_ping_answer_is_enough(tmp_path):
    out, log = _answers(tmp_path, addr=ADDR, ping_ok=True)
    assert out == "yes" and "neigh show" not in log


def test_no_address_on_the_port_goes_back_whatever_answers(tmp_path):
    out, log = _answers(tmp_path, addr="", ping_ok=True, neigh="192.168.1.1 lladdr 00:11:22:33:44:55 REACHABLE\n")
    assert out == "no" and "ping" not in log


def test_the_router_the_lease_names_is_asked(tmp_path):
    out, log = _answers(
        tmp_path, addr=ADDR, route=ROUTE, neigh="192.168.1.254 lladdr 00:11:22:33:44:66 REACHABLE\n", gw=""
    )
    assert out == "yes" and "ping -c1 -W2 192.168.1.254" in log
    # (a static setup asks the gateway it was given, as in the tests above); none known at all: no
    assert _answers(tmp_path / "s", addr=ADDR, gw="", neigh="")[0] == "no"  # no router known at all


def test_without_ping_a_udp_packet_asks_by_arp(tmp_path):
    out, log = _answers(tmp_path, addr=ADDR, has_ping=False, neigh="192.168.1.1 lladdr 00:11:22:33:44:55 REACHABLE\n")
    assert out == "yes" and "python3 -c" in log and "192.168.1.1" in log.split("python3", 1)[1]


def test_the_move_flushes_what_ifupdown_learned_and_waits_on_this_check():
    step = _fn("network_to_networkd")
    flush = step.index('ip neigh flush dev "$iface"')
    assert (
        step.index('ip addr flush dev "$iface" scope global')
        < flush
        < step.index("systemctl enable -q --now systemd-networkd")
    )
    assert 'until router_answers "$iface" "$gw"; do' in step
    assert "ping -c1" not in step  # only through router_answers
