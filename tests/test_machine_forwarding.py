"""Machines on Kiboto's bridges keep their network beside Docker (machine_forwarding).

Docker drops forwarded frames by policy and br_netfilter sends bridged frames through that chain,
so Kiboto keeps its own lines in DOCKER-USER: same-bridge frames for the bridges machines are on,
and light machines (lxcbr0) out with their answers. Only those, never a way in from outside; other
lines in the chain stay; the lines follow the bridges and come back after the chain was emptied.
Also here: Kiboto's own link names are never a machine's network, and a preset's sizes are where
the page starts, not limits."""

import os
import shlex

import pytest

from backend import runtime
from backend.services import host_door, lxc_host, lxc_rules, machine_forwarding, vm_net, vm_nics, vm_presets

MARK = "-m comment --comment kiboto-machines"


class Chain:
    """DOCKER-USER as iptables keeps it: -S lists it, -I CHAIN 1 adds at the top, -D CHAIN n removes."""

    def __init__(self, rules=None, present=True, fail_on=None):
        self.rules = list(rules if rules is not None else ["-j RETURN"])
        self.present = present
        self.fail_on = fail_on
        self.calls = []

    def __call__(self, cmd):
        self.calls.append(cmd)
        assert cmd[1:3] == ["-w", "5"]
        verb, chain = cmd[3], cmd[4]
        assert chain == "DOCKER-USER"
        if not self.present:
            return 1, "iptables: No chain/target/match by that name."
        if verb == "-S":
            return 0, "\n".join(["-N DOCKER-USER", *(f"-A DOCKER-USER {r}" for r in self.rules)])
        if verb == "-I":
            line = shlex.join(cmd[6:])
            if self.fail_on and self.fail_on in line:
                return 2, "iptables: Couldn't load match `comment'"
            self.rules.insert(int(cmd[5]) - 1, line)
            return 0, ""
        if verb == "-D":
            del self.rules[int(cmd[5]) - 1]
            return 0, ""
        raise AssertionError(cmd)


def _net(tmp_path, links):
    """A sysfs net folder: {name: members} for bridges, None for a plain link."""
    for name, members in links.items():
        os.makedirs(tmp_path / name)
        if members is not None:
            os.makedirs(tmp_path / name / "bridge")
            os.makedirs(tmp_path / name / "brif")
            for m in members:
                os.makedirs(tmp_path / name / "brif" / m)
    return str(tmp_path)


def test_the_bridges_machines_are_on_and_never_dockers(tmp_path):
    net = _net(
        tmp_path,
        {
            "eth0": None,
            "lxcbr0": ["vethL1"],
            "br0": ["eth0", "kbt0123abcd"],  # the household bridge with a machine's tap
            "kbtlan0": ["kbt89abcdefn1"],  # an owner's bridge with a machine's second adapter
            "kbb1a2bv20": ["kbv1a2bv20"],  # a VLAN bridge Kiboto made
            "lanx": ["vethA1"],  # a light machine's bridge
            "lany": ["vethB1"],  # someone else's containers: not a light machine's
            "br9": ["eth1"],  # no machine on it
            "docker0": ["kbt0123abce", "vethD"],  # Docker's own, whatever is on it
            "br-0123456789ab": ["vethE"],
        },
    )
    lxc, same = machine_forwarding.bridges(net, light={"lanx", ""})
    assert lxc is True and same == ["br0", "kbb1a2bv20", "kbtlan0", "lanx"]
    assert machine_forwarding.bridges(net, also=("br9",), light=set())[1] == ["br0", "br9", "kbb1a2bv20", "kbtlan0"]
    assert machine_forwarding.bridges(str(tmp_path / "missing")) == (False, [])
    assert machine_forwarding.bridges(_net(tmp_path / "plain", {"br0": ["eth0"]}), light=set()) == (False, [])


def test_light_machines_bridges_come_from_roots_own_records(tmp_path, monkeypatch):
    monkeypatch.setattr(lxc_host, "records", lambda: [{"link": "lanx"}, {"link": None}, {}])
    net = _net(tmp_path, {"lanx": ["vethA1"], "lany": ["vethB1"]})
    assert machine_forwarding.bridges(net)[1] == ["lanx"]

    def broken():
        raise OSError("unreadable")

    monkeypatch.setattr(lxc_host, "records", broken)
    assert machine_forwarding.bridges(net)[1] == []


def test_only_same_bridge_frames_and_light_machines_out_are_let_through():
    lines = machine_forwarding.wanted(True, ["br0", "kbb1a2bv20", "bad;name"])
    assert lines == [
        f"-i lxcbr0 -o docker0 {MARK} -j RETURN",
        f"-i lxcbr0 -o br-+ {MARK} -j RETURN",
        f"-i lxcbr0 {MARK} -j ACCEPT",
        f"-o lxcbr0 -m conntrack --ctstate RELATED,ESTABLISHED {MARK} -j ACCEPT",
        f"-o lxcbr0 {MARK} -j DROP",
        f"-i br0 -o br0 {MARK} -j ACCEPT",
        f"-i kbb1a2bv20 -o kbb1a2bv20 {MARK} -j ACCEPT",
    ]
    for line in lines:  # never a way in: into a bridge only from that same bridge, into lxcbr0 only answers
        w = line.split()
        if "-o" in w and w[w.index("-o") + 1] not in ("docker0", "br-+"):
            out = w[w.index("-o") + 1]
            ok = ("-i" in w and w[w.index("-i") + 1] == out) or "RELATED,ESTABLISHED" in w or w[-1] == "DROP"
            assert ok, line
    # a new connection into lxcbr0 from anywhere else (outside, app containers) ends at the DROP line,
    # which comes after every line that lets something into lxcbr0
    drop = lines.index(f"-o lxcbr0 {MARK} -j DROP")
    assert lines.index(f"-i lxcbr0 {MARK} -j ACCEPT") < drop
    assert machine_forwarding.wanted(False, []) == []


def test_the_lines_go_in_at_the_top_and_other_lines_stay():
    chain = Chain(["-s 192.0.2.9/32 -j DROP", "-j RETURN"])
    want = machine_forwarding.wanted(True, ["br0"])
    assert machine_forwarding.apply_family("iptables", want, chain) is True
    assert chain.rules == [*want, "-s 192.0.2.9/32 -j DROP", "-j RETURN"]
    chain.calls.clear()
    assert machine_forwarding.apply_family("iptables", want, chain) is False  # as wanted: only a look
    assert [c[3] for c in chain.calls] == ["-S"]
    # the machine left br0, another joined a VLAN bridge: new lines first, then the old ones go
    later = machine_forwarding.wanted(True, ["kbb1a2bv20"])
    chain.calls.clear()
    assert machine_forwarding.apply_family("iptables", later, chain) is True
    assert chain.rules == [*later, "-s 192.0.2.9/32 -j DROP", "-j RETURN"]
    assert [c[3] for c in chain.calls] == ["-S"] + ["-I"] * 6 + ["-D"] * 6
    assert machine_forwarding.apply_family("iptables", [], chain) is True  # no machine left
    assert chain.rules == ["-s 192.0.2.9/32 -j DROP", "-j RETURN"]


def test_a_line_printed_another_way_is_the_same_line():
    printed = '-o br0 -i br0 -m comment --comment "kiboto-machines" -j ACCEPT'
    chain = Chain([printed, "-j RETURN"])
    want = machine_forwarding.wanted(False, ["br0"])
    assert machine_forwarding.apply_family("iptables", want, chain) is False
    assert chain.rules == [printed, "-j RETURN"]
    assert not machine_forwarding.same_rule(f"-i br0 -o br1 {MARK} -j ACCEPT", f"-i br1 -o br0 {MARK} -j ACCEPT")
    assert machine_forwarding.same_rule("-A X -m comment --comment 'a b", "-A X -m comment --comment 'a b")


def test_no_chain_no_docker_nothing_is_done():
    chain = Chain(present=False)
    assert machine_forwarding.apply_family("ip6tables", machine_forwarding.wanted(True, []), chain) is False
    assert [c[3] for c in chain.calls] == ["-S"]


def test_a_line_that_cannot_be_added_leaves_the_chain_as_it_was():
    old = [f"-i br7 -o br7 {MARK} -j ACCEPT", "-j RETURN"]
    chain = Chain(list(old), fail_on="RETURN")
    with pytest.raises(RuntimeError, match="could not add"):
        machine_forwarding.apply_family("iptables", machine_forwarding.wanted(True, ["br0"]), chain)
    assert chain.rules == old


def test_sync_runs_only_where_kiboto_owns_the_firewall(tmp_path, monkeypatch):
    chains = {"iptables": Chain(), "ip6tables": Chain(present=False)}
    monkeypatch.setattr(machine_forwarding, "_tool", lambda name, places: name)
    monkeypatch.setattr(machine_forwarding, "_last", {"wanted": None})

    def run(cmd):
        return chains[cmd[0]](cmd)

    net = _net(tmp_path, {"br0": ["eth0", "kbt0123abcd"]})
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert machine_forwarding.sync(run=run, net=net) is None  # Companion: the host's firewall
    assert not chains["iptables"].calls
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    assert machine_forwarding.sync(run=run, net=net) is True
    assert chains["iptables"].rules == [f"-i br0 -o br0 {MARK} -j ACCEPT", "-j RETURN"]
    assert machine_forwarding.sync(run=run, net=net) is False
    empty = _net(tmp_path / "later", {"br0": ["eth0"]})
    assert machine_forwarding.sync(run=run, net=empty) is True  # the machine stopped: its line goes
    assert chains["iptables"].rules == ["-j RETURN"]
    chains["iptables"].calls.clear()
    assert machine_forwarding.sync(run=run, net=empty) is False
    assert not chains["iptables"].calls  # nothing wanted now nor before: nothing is run
    chains["iptables"].rules.insert(0, f"-i br3 -o br3 {MARK} -j ACCEPT")  # left by an earlier door
    assert machine_forwarding.sync(run=run, net=empty, force=True) is True
    assert chains["iptables"].rules == ["-j RETURN"]


def test_the_lines_come_back_after_the_chain_was_emptied(tmp_path, monkeypatch):
    chain = Chain()
    monkeypatch.setattr(machine_forwarding, "_tool", lambda name, places: name if name == "iptables" else "")
    monkeypatch.setattr(machine_forwarding, "_last", {"wanted": None})
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    net = _net(tmp_path, {"lxcbr0": [], "kbb1a2bv20": ["kbv1a2bv20"]})
    machine_forwarding.sync(run=chain, net=net)
    chain.rules = ["-j RETURN"]  # Docker came up again with an empty chain, or a tool flushed it
    assert machine_forwarding.sync(run=chain, net=net) is True
    assert chain.rules[:-1] == machine_forwarding.wanted(True, ["kbb1a2bv20"])


def test_the_watch_looks_at_once_then_every_minute_and_survives_a_failure(monkeypatch):
    seen, slept = [], []

    def sync(also=(), force=False):
        seen.append(force)
        if len(seen) == 2:
            raise RuntimeError("xtables lock")
        return len(seen) == 3

    monkeypatch.setattr(machine_forwarding, "sync", sync)
    machine_forwarding.watch(sleep=slept.append, rounds=3)
    assert seen == [True, False, False] and slept == [60, 60, 60]
    monkeypatch.setattr(machine_forwarding, "sync", lambda also=(): (_ for _ in ()).throw(OSError("gone")))
    machine_forwarding.keep(("br0",))  # said in the log; the machine goes on


def test_the_door_keeps_the_lines_when_machines_join_or_leave_and_the_firewall_loads(monkeypatch):
    from backend.services import firewall, vm_tap

    kept = []
    monkeypatch.setattr(machine_forwarding, "keep", lambda also=(): kept.append(tuple(also)))
    monkeypatch.setattr(vm_tap, "remove", lambda name: None)
    assert host_door.handle({"op": "vm.tap_remove", "args": {"name": "kbt0123abcd"}}, 0)["ok"]
    monkeypatch.setattr(vm_tap, "make", lambda *a: a[1])
    monkeypatch.setattr(vm_net, "bridges_in", lambda nd: ["br0"])
    monkeypatch.setattr(host_door.os.path, "isdir", lambda p: p.endswith("/bridge"))
    monkeypatch.setattr(host_door, "_tap_owner", lambda: "kiboto-vm")
    args = {"name": "kbt0123abcd", "bridge": "br0", "index": 0, "vlan": 0}
    assert host_door.handle({"op": "vm.tap_at", "args": args}, 0)["ok"]
    monkeypatch.setattr(lxc_host, "start_here", lambda name: {"name": name, "link": "lanx"})
    monkeypatch.setattr(lxc_host, "stop_here", lambda name, force: {"name": name, "link": "lanx"})
    monkeypatch.setattr(lxc_host, "list_here", lambda: [])
    assert host_door.handle({"op": "lxc.start", "args": {"name": "web"}}, 0)["ok"]
    assert host_door.handle({"op": "lxc.stop", "args": {"name": "web", "force": False}}, 0)["ok"]
    assert host_door.handle({"op": "lxc.list", "args": {}}, 0)["ok"]
    monkeypatch.setattr(firewall, "apply", lambda st: None)
    host_door._firewall_apply({"enabled": True})
    assert kept == [(), (), ("lanx",), (), ()]


@pytest.fixture
def audit(tmp_path, monkeypatch):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))


@pytest.fixture(autouse=True)
def _door_audit(audit):
    return audit


# ---- Kiboto's own links are never a machine's network --------------------------------------------


@pytest.mark.parametrize("name", ["kbvabcdv20", "kbb1a2bv20", "kbt0123abcd", "kbt0123abcdn3"])
def test_kibotos_own_link_shapes_are_refused_as_a_machines_bridge(name):
    assert vm_net.own_link(name)
    with pytest.raises(vm_nics.NicRefused, match="not a network"):
        vm_nics.apply({"bridge": "nat", "mac": "52:54:00:00:00:01"}, [{"bridge": name}])
    with pytest.raises(lxc_rules.Refused):
        lxc_rules.check_network(name)
    from fastapi import HTTPException

    from backend.api import vms

    with pytest.raises(HTTPException) as e:
        vms._bridge_allowed(name)
    assert e.value.status_code == 400 and name in str(e.value.detail)


@pytest.mark.parametrize("name", ["br0", "kbtlan0", "kbvlan", "kbb0", "virbr0"])
def test_an_owners_bridge_that_only_starts_alike_is_a_network(name):
    assert not vm_net.own_link(name)
    assert lxc_rules.check_network(name) == name
    from backend.api import vms

    vms._bridge_allowed(name)
    vm = {"bridge": "nat", "mac": "52:54:00:00:00:01"}
    vm_nics.apply(vm, [{"bridge": name}])
    assert vm["bridge"] == name


def test_a_presets_sizes_are_where_it_starts_and_a_size_sent_is_kept():
    disc = [{"name": "OPNsense-26.7-dvd-amd64.iso", "path": "/isos/OPNsense-26.7-dvd-amd64.iso", "mtime": 1}]
    fields = {"bridge": "br0", "more_nics": [{"bridge": "nat"}]}
    filled = vm_presets.apply("router", dict(fields), set(), disc, [])
    assert filled["ram_gb"] == 4.0 and filled["vcpus"] == 2
    chosen = vm_presets.apply("router", {**fields, "ram_gb": 3.0}, {"ram_gb"}, disc, [])
    assert chosen["ram_gb"] == 3.0  # the person's own choice, as every setting they send
