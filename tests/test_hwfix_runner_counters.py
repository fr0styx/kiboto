"""The nightly hardware run's counters against a fake /proc and cgroup tree (hwfix-1).

- A program on the machine itself reaches the app through Docker's port proxy from the bridge
  gateway, one of the machine's own addresses: that is not someone using the app. A client from
  another machine counts, also when the proxy relays it.
- ai-memory counts the model servers the app uses, not other programs' model servers.
- The spin-down watch reads Kiboto's storage I/O from its container's cgroup, which an
  unprivileged runner can read (it can't read /proc/<pid>/io of a root process).
"""

import ipaddress

import pytest

from scripts import hardware_budgets as hb
from scripts import hardware_spindown as spin

HEAD = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"


def _sock(n, local, remote, state="01", inode=0):
    return f"   {n}: {local} {remote} {state} 00000000:00000000 00:00000000 00000000     0        0 {inode}\n"


def _host_net(root, tcp_lines=(), tcp6_lines=()):
    """pid 1: the host's namespace with its own addresses (a LAN one, loopback, a bridge gateway)."""
    net = root / "1" / "net"
    net.mkdir(parents=True)
    (net / "fib_trie").write_text(
        "Main:\n"
        "  +-- 0.0.0.0/0 3 0 5\n"
        "     |-- 0.0.0.0\n"
        "        /0 universe UNICAST\n"
        "     +-- 127.0.0.0/8 2 0 2\n"
        "        |-- 127.0.0.1\n"
        "           /32 host LOCAL\n"
        "     |-- 172.17.0.1\n"
        "        /32 host LOCAL\n"
        "     |-- 172.17.255.255\n"
        "        /32 link BROADCAST\n"
        "     |-- 192.0.2.10\n"
        "        /32 host LOCAL\n"
    )
    (net / "if_inet6").write_text("20010db8000000000000000000000010 02 40 00 80 br0\n")
    (net / "tcp").write_text(HEAD + "".join(tcp_lines))
    (net / "tcp6").write_text(HEAD + "".join(tcp6_lines))


def _app_net(root, pid, tcp_lines=(), tcp6_lines=()):
    net = root / str(pid) / "net"
    net.mkdir(parents=True)
    (net / "tcp").write_text(HEAD + "".join(tcp_lines))
    (net / "tcp6").write_text(HEAD + "".join(tcp6_lines))


APP = "040011AC:1F92"  # 172.17.0.4:8082, the app in its container
GATEWAY = "010011AC"  # 172.17.0.1: the bridge gateway, the machine itself
LAN_PC = "2A0200C0"  # 192.0.2.42: another machine


def test_a_probe_through_dockers_proxy_is_not_someone_using_the_app(tmp_path):
    # a program on the machine curls 127.0.0.1:8082; Docker's proxy relays it from the gateway
    _host_net(tmp_path, [_sock(0, "0100007F:1F92", "0100007F:C000", inode=11)])
    _app_net(tmp_path, 9, [_sock(0, APP, f"{GATEWAY}:B000", inode=12)])
    assert hb.viewers("9", proc=str(tmp_path), port=8082, published=8082) == 0


def test_a_client_from_another_machine_counts_once_however_it_arrives(tmp_path):
    # through the proxy (seen from the gateway in the app, from its own address on the host) ...
    _host_net(tmp_path, [_sock(0, "0A0200C0:1F92", f"{LAN_PC}:C001", inode=21)])
    # ... and one forwarded straight to the container
    _app_net(tmp_path, 9, [_sock(0, APP, f"{GATEWAY}:B001", inode=22), _sock(1, APP, f"{LAN_PC}:C002", inode=23)])
    assert hb.viewers("9", proc=str(tmp_path), port=8082, published=8082) == 2


def test_an_app_in_the_hosts_namespace_is_not_counted_twice(tmp_path):
    lines = [_sock(0, "0A0200C0:1F92", f"{LAN_PC}:C003", inode=31)]
    _host_net(tmp_path, lines)
    _app_net(tmp_path, 9, lines)  # the same socket, seen from both
    assert hb.viewers("9", proc=str(tmp_path), port=8082, published=8082) == 1


def test_ipv6_and_mapped_addresses_are_read(tmp_path):
    assert hb._address("0000000000000000FFFF00000100007F") == ipaddress.ip_address("127.0.0.1")
    assert hb._address("B80D0120000000000000000010000000") == ipaddress.ip_address("2001:db8::10")
    assert hb._address("zz") is None
    own = hb.own_addresses(1, str(_host_dir(tmp_path)))
    assert {str(a) for a in own} == {"127.0.0.1", "172.17.0.1", "192.0.2.10", "2001:db8::10"}


def _host_dir(root):
    _host_net(root)
    return root


def _model(root, pid, cmd, rss_kb, addr):
    d = root / str(pid)
    (d / "net").mkdir(parents=True)
    (d / "cmdline").write_bytes(cmd.replace(" ", "\0").encode())
    (d / "status").write_text(f"VmRSS:\t{rss_kb} kB\n")
    (d / "net" / "fib_trie").write_text(f"Main:\n  +-- 0.0.0.0/0\n     |-- {addr}\n        /32 host LOCAL\n")


def test_ai_memory_counts_only_the_model_servers_the_app_uses(tmp_path):
    _model(tmp_path, 3, "/ovms/bin/ovms --model_name chat", 100 * 1024, "198.51.100.2")
    _model(tmp_path, 4, "/bin/ollama serve", 50 * 1024, "198.51.100.4")
    _model(tmp_path, 5, "/ovms/bin/ovms --model_name another-project", 3000 * 1024, "203.0.113.9")
    procs = hb.processes(str(tmp_path))
    names = {"chat-server": ["198.51.100.2"], "fallback": ["198.51.100.4"]}

    def resolve(name):
        if name not in names:
            raise OSError("no such host")  # socket.gaierror is an OSError
        return names[name]

    servers = hb.resolved(["chat-server", "fallback", "gone"], resolve=resolve)
    assert hb.chat_server_mb(procs, str(tmp_path), servers) == 150.0
    assert hb.chat_server_mb(procs, str(tmp_path)) == 3150.0  # nothing named: the whole machine


def test_measure_says_which_model_servers_it_counted(tmp_path, monkeypatch):
    from tests.test_hardware_budgets import _proc

    _proc(tmp_path, 1, "python3 -m backend.main", 0, 0, 1024)
    monkeypatch.setattr(hb, "resolved", lambda names, resolve=None: set())
    v = hb.measure(0, str(tmp_path), lambda s: None, lambda: 0.0, interval=1, spawn_count=lambda: 0)
    assert v["ai_scope"] == "machine"
    monkeypatch.setattr(hb, "resolved", lambda names, resolve=None: {ipaddress.ip_address("198.51.100.2")})
    v = hb.measure(0, str(tmp_path), lambda s: None, lambda: 0.0, interval=1, spawn_count=lambda: 0)
    assert v["ai_scope"] == "named" and v["ai-memory"] == 0.0


# --- spin-down: Kiboto's storage I/O from its cgroup ---


def _spin_proc(root, pid, cgroup_line, start="77", io=None):
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "cmdline").write_bytes(b"python3\0-m\0backend.main")
    (d / "status").write_text("VmRSS:\t1000 kB\n")
    (d / "cgroup").write_text(cgroup_line + "\n")
    (d / "stat").write_text(f"{pid} (python3) S " + " ".join(["0"] * 18 + [start] + ["0"] * 10))
    if io is not None:
        (d / "io").write_text(io)


def _cgroup(root, rel, text):
    d = root.joinpath(*rel.split("/"))
    d.mkdir(parents=True)
    (d / "io.stat").write_text(text)
    return d


@pytest.mark.parametrize("line", ["0::/docker/abc123", "0::/../abc123", "0::/../../docker/abc123"])
def test_the_containers_cgroup_is_found_from_the_runners_namespace(tmp_path, line):
    proc, cg = tmp_path / "proc", tmp_path / "cgroup"
    _spin_proc(proc, 7, line)
    _cgroup(cg, "docker/other", "8:0 rbytes=1 wbytes=1\n")
    want = _cgroup(
        cg, "docker/abc123", "259:0 rbytes=4096 wbytes=8192 rios=1 wios=2 dbytes=0 dios=0\n8:16 rbytes=512 wbytes=0\n"
    )
    assert spin.cgroup_dir("7", str(proc), (str(tmp_path / "none"), str(cg))) == str(want)
    assert spin.cgroup_io(str(want)) == 4096 + 8192 + 512
    source, counter = spin.io_counter("7", str(proc), (str(cg),))
    assert source == "cgroup" and counter() == 12800


def test_no_cgroup_and_no_readable_process_counter_is_said_plainly(tmp_path):
    proc = tmp_path / "proc"
    _spin_proc(proc, 7, "0::/../abc123")
    assert spin.cgroup_dir("7", str(proc), (str(tmp_path / "missing"),)) is None
    assert spin.io_counter("7", str(proc), (str(tmp_path / "missing"),))[0] is None
    _spin_proc(proc, 8, "0::/x", io="read_bytes: 10\nwrite_bytes: 5\n")
    source, counter = spin.io_counter("8", str(proc), ())
    assert source == "process" and counter() == 15


def _sys_with_disk(root):
    q = root / "block" / "sda" / "queue"
    q.mkdir(parents=True)
    (q / "rotational").write_text("1\n")
    return root


def test_the_watch_passes_on_cgroup_counters_without_proc_io(tmp_path, monkeypatch, capsys):
    proc, cg, sysr = tmp_path / "proc", tmp_path / "cgroup", _sys_with_disk(tmp_path / "sys")
    _spin_proc(proc, 7, "0::/../abc123")  # no /proc/7/io: root's, unreadable to the runner
    (proc / "diskstats").write_text("   8       0 sda 1 0 100 0 1 0 200 0 0 0 0\n")
    _cgroup(cg, "docker/abc123", "259:0 rbytes=10 wbytes=20\n")
    monkeypatch.setattr(spin, "CGROUP_ROOTS", (str(cg),))
    clock = {"t": 0.0}

    def sleep(s):
        clock["t"] += s

    real = spin.measure
    monkeypatch.setattr(
        spin,
        "measure",
        lambda minutes, interval: real(minutes, interval, str(proc), str(sysr), sleep, lambda: clock["t"]),
    )
    assert spin.main(["--minutes", "2", "--interval", "30", "--require-sample", "--results", str(tmp_path / "r")]) == 0
    assert "PASS spindown" in capsys.readouterr().out
    saved = next((tmp_path / "r" / "spindown").glob("*.json")).read_text()
    assert '"kiboto_io": "cgroup"' in saved


def test_unreadable_counters_and_a_restart_are_named(tmp_path, monkeypatch, capsys):
    samples = [(0, {"d": 1}, None), (30, {"d": 1}, None)]
    monkeypatch.setattr(spin, "measure", lambda *a: (["d"], "5", samples, {"source": None, "restarted": False}))
    assert spin.main(["--require-sample", "--results", str(tmp_path)]) == 2
    assert "mount the host's cgroup folder" in capsys.readouterr().out
    monkeypatch.setattr(spin, "measure", lambda *a: (["d"], "5", samples, {"source": "cgroup", "restarted": True}))
    assert spin.main(["--require-sample", "--results", str(tmp_path)]) == 2
    assert "restarted during the watch" in capsys.readouterr().out


def test_a_backend_restart_mid_watch_is_seen(tmp_path):
    proc, cg, sysr = tmp_path / "proc", tmp_path / "cgroup", _sys_with_disk(tmp_path / "sys")
    _spin_proc(proc, 7, "0::/docker/abc123", start="77")
    (proc / "diskstats").write_text("   8       0 sda 1 0 100 0 1 0 200 0 0 0 0\n")
    _cgroup(cg, "docker/abc123", "259:0 rbytes=10 wbytes=20\n")

    def sleep(s):  # a deploy: the same pid number, another process
        (proc / "7" / "stat").write_text("7 (python3) S " + " ".join(["0"] * 18 + ["99"] + ["0"] * 10))

    _d, _p, _s, how = spin.measure(
        0.5, 30, str(proc), str(sysr), sleep, iter([0.0, 0.0, 0.0, 31.0, 31.0]).__next__, (str(cg),)
    )
    assert how == {"source": "cgroup", "restarted": True}
