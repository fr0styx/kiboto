"""Activity log: syslog forwarding (RFC 5424 over UDP, TCP or TLS; off by default; bounded buffer
in memory, errors shown and retried) and activity alerts through the notification channels (off
by default). No real network: the sockets are stand-ins."""

import json
import ssl
import time

import pytest

from backend import db
from backend.services import activity_watch, change_record, syslog_forward
from backend.services.syslog_forward import Sender, format_5424
from backend.users_db import users_db_session


class FakeSock:
    def __init__(self, fail=None):
        self.sent: list[bytes] = []
        self.fail = fail
        self.closed = False

    def send(self, data):
        if self.fail:
            raise self.fail
        self.sent.append(data)
        return len(data)

    def sendall(self, data):
        self.send(data)

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    db.init_db()
    change_record._reset_for_tests()
    monkeypatch.setattr(change_record, "_ensure_writer", lambda: None)
    monkeypatch.setattr(Sender, "_ensure_thread", lambda self: None)  # the test drains itself
    monkeypatch.setattr(activity_watch, "_spawn", lambda stop_event: _NoThread())
    monkeypatch.setattr("backend.services.user_spaces.homes_root", lambda: "/mnt/user/homes")
    fresh = Sender()
    monkeypatch.setattr(activity_watch, "SENDER", fresh)
    monkeypatch.setattr(syslog_forward, "SENDER", fresh)
    activity_watch._state.update(thread=None, last={}, polls=0)
    yield
    activity_watch._state.update(thread=None, last={})


class _NoThread:
    def __init__(self, *a, **k):
        pass

    def start(self):
        pass

    def is_alive(self):
        return True


ROW = {
    "source": "change",
    "ts": 1_765_000_000.25,
    "category": "settings",
    "kind": "firewall",
    "person": 'kim "the admin"',
    "address": "192.0.2.21",
    "device": "Firefox on Windows",
    "trigger": "person",
    "result": "refused",
    "text": "Changed the firewall",
    "fields": {"route": "/api/security/firewall", "path": "/x]y\\z"},
}


def test_an_entry_in_rfc_5424_with_escaped_structured_data():
    msg = format_5424(ROW, "nas-one")
    head, _, text = msg.partition(b"\xef\xbb\xbf")
    line = head.decode()
    assert line.startswith("<108>1 2025-12-06T05:46:40.250000Z nas-one kiboto - settings [kiboto@32473 ")  # 13*8+4
    assert 'person="kim \\"the admin\\""' in line and 'path="/x\\]y\\\\z"' in line
    assert 'route="/api/security/firewall"' in line and text == b"Changed the firewall"


def test_tcp_frames_each_message_with_its_length(monkeypatch):
    sock = FakeSock()
    s = Sender()
    monkeypatch.setattr(s, "_connect", lambda cfg: sock)
    s.configure({"enabled": True, "host": "logs.example.net", "port": 6514, "transport": "tcp", "tls": True})
    s.put(b"hello")
    assert s.drain() == 1
    assert sock.sent == [b"5 hello"] and s.status()["sent"] == 1


def test_udp_sends_the_bare_message(monkeypatch):
    sock = FakeSock()
    s = Sender()
    monkeypatch.setattr(s, "_connect", lambda cfg: sock)
    s.configure({"enabled": True, "host": "192.168.1.20", "port": 514, "transport": "udp"})
    s.put(b"one")
    s.put(b"two")
    assert s.drain() == 2 and sock.sent == [b"one", b"two"]


def test_a_failure_is_shown_kept_and_retried_later(monkeypatch):
    s = Sender()
    socks = [FakeSock(fail=ConnectionRefusedError("Connection refused"))]
    monkeypatch.setattr(s, "_connect", lambda cfg: socks[-1])
    s.configure({"enabled": True, "host": "192.168.1.20", "port": 514, "transport": "tcp"})
    s.put(b"keep me")
    assert s.drain() == 0
    st = s.status()
    assert "refused" in st["last_error"] and st["queued"] == 1 and st["retry_at"] > time.time()
    assert st["last_error_kind"] == "refused"  # the card's words come from the kind (OS9-UI-23f)
    assert s.drain() == 0  # not before the retry time
    s.retry_at = 0.0
    socks.append(FakeSock())
    assert s.drain() == 1 and socks[-1].sent == [b"7 keep me"] and s.status()["last_error"] == ""
    assert s.status()["last_error_kind"] == ""


def test_the_buffer_is_bounded_and_counts_what_it_drops(monkeypatch):
    monkeypatch.setattr(syslog_forward, "BUFFER", 3)
    s = Sender()
    for n in range(5):
        s.put(str(n).encode())
    assert list(s.queue) == [b"2", b"3", b"4"] and s.status()["dropped"] == 2


def test_tls_checks_the_certificate_unless_turned_off(monkeypatch):
    made = {}

    class Ctx:
        check_hostname = True
        verify_mode = ssl.CERT_REQUIRED

        def wrap_socket(self, raw, server_hostname):
            made["ctx"], made["name"] = self, server_hostname
            return raw

    monkeypatch.setattr(syslog_forward.ssl, "create_default_context", lambda: Ctx())
    monkeypatch.setattr(syslog_forward.socket, "create_connection", lambda addr, timeout: FakeSock())
    Sender()._connect({"host": "logs.example.net", "port": 6514, "transport": "tcp", "tls": True})
    assert made["ctx"].verify_mode == ssl.CERT_REQUIRED and made["name"] == "logs.example.net"
    Sender()._connect({"host": "logs.example.net", "port": 6514, "transport": "tcp", "tls": True, "verify": False})
    assert made["ctx"].verify_mode == ssl.CERT_NONE and made["ctx"].check_hostname is False


def test_a_test_entry_uses_a_connection_of_its_own(monkeypatch):
    sock = FakeSock()
    monkeypatch.setattr(Sender, "_connect", lambda self, cfg: sock)
    ok, err, kind = activity_watch.test_message({"host": "192.168.1.20", "port": 514, "transport": "udp"}, by="kim")
    assert ok and err == "" and kind == "" and b"Kiboto test entry" in sock.sent[0] and sock.closed
    monkeypatch.setattr(Sender, "_connect", lambda self, cfg: FakeSock(fail=OSError("No route to host")))
    assert activity_watch.test_message({"host": "192.168.1.20", "port": 514, "transport": "udp"}) == (
        False,
        "No route to host",
        "failed",
    )


def test_errors_get_a_kind_the_card_has_words_for():
    """OS9-UI-23f: the settings card says what went wrong in words, not the system's error text."""
    import errno
    import socket

    kind = syslog_forward.error_kind
    assert kind(ssl.SSLCertVerificationError("bad cert")) == "certificate"
    assert kind(ssl.SSLError("handshake")) == "tls"
    assert kind(socket.gaierror("no such name")) == "no_host"
    assert kind(ConnectionRefusedError()) == "refused" and kind(TimeoutError()) == "timeout"
    assert kind(OSError(errno.EHOSTUNREACH, "No route to host")) == "unreachable"
    assert kind(ConnectionResetError()) == "dropped" and kind(ValueError("x")) == "failed"


# ---- settings through the API


def _no_dns(monkeypatch):
    import ipaddress

    def resolve(host):
        try:
            return [ipaddress.ip_address(host)]
        except ValueError:
            return [ipaddress.ip_address("192.168.1.20")]

    monkeypatch.setattr("backend.services.ssrf_guard._resolve_host_ips", resolve)


def test_syslog_is_off_by_default_and_saved_by_an_admin_only(client, auth_headers, monkeypatch):
    _no_dns(monkeypatch)
    change_record.flush()
    with db.db_read_session() as conn:  # only this test's rows: earlier tests in the process record changes too
        before = conn.execute("SELECT COALESCE(MAX(id), 0) FROM change_record").fetchone()[0]
    st = client.get("/api/activity/settings", headers=auth_headers).json()
    assert st["syslog"]["enabled"] is False and not any(st["alerts"].values())
    assert st["syslog"]["verify"] is True and st["always_sent"] == ["new_device"]
    body = {
        "enabled": True,
        "host": "192.168.1.20",
        "port": 514,
        "transport": "tcp",
        "tls": True,
        "categories": ["signins"],
    }
    r = client.put("/api/activity/syslog", json=body, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["syslog"]["host"] == "192.168.1.20" and r.json()["syslog"]["categories"] == ["signins"]
    for bad in ({**body, "host": "127.0.0.1"}, {**body, "host": "169.254.169.254"}, {**body, "host": "a b"}):
        assert client.put("/api/activity/syslog", json=bad, headers=auth_headers).status_code == 400
    assert (
        client.put("/api/activity/syslog", json={**body, "transport": "udp"}, headers=auth_headers).status_code == 400
    )
    assert (
        client.put("/api/activity/syslog", json={**body, "categories": ["x"]}, headers=auth_headers).status_code == 400
    )
    change_record.flush()
    with db.db_read_session() as conn:
        labels = [r[0] for r in conn.execute("SELECT label FROM change_record WHERE id > ? ORDER BY id", (before,))]
    assert labels[0] == "syslog"  # the admin's own change is in the record


def test_the_test_button_reports_how_it_went(client, auth_headers, monkeypatch):
    _no_dns(monkeypatch)
    monkeypatch.setattr(activity_watch, "test_message", lambda cfg, by="": (False, "Connection refused", "refused"))
    body = {"enabled": False, "host": "syslog.home.arpa", "port": 514, "transport": "udp"}
    r = client.post("/api/activity/syslog/test", json=body, headers=auth_headers)
    assert r.json() == {"ok": False, "error": "Connection refused", "error_kind": "refused"}
    assert (
        client.post("/api/activity/syslog/test", json={**body, "host": "localhost"}, headers=auth_headers).status_code
        == 400
    )


def test_alert_choices_are_saved_and_unknown_ones_refused(client, auth_headers):
    r = client.put("/api/activity/alerts", json={"alerts": {"block_added": True}}, headers=auth_headers)
    assert r.json()["alerts"]["block_added"] is True and r.json()["alerts"]["signin_failed_outside"] is False
    assert client.put("/api/activity/alerts", json={"alerts": {"bogus": True}}, headers=auth_headers).status_code == 400


# ---- what new entries set off


def test_which_entries_are_which_alert(monkeypatch):
    monkeypatch.setattr(activity_watch, "_outside", lambda ip: ip == "203.0.113.9")
    sec = {"source": "security", "kind": "auth.login.failure", "address": "203.0.113.9"}
    assert activity_watch.alert_kind(sec) == "signin_failed_outside"
    assert activity_watch.alert_kind({**sec, "address": "192.168.1.4"}) == ""
    assert activity_watch.alert_kind({"source": "event", "kind": "ip_blocked"}) == "block_added"
    change = {
        "source": "change",
        "result": "ok",
        "trigger": "person",
        "category": "settings",
        "fields": {"role": "share_user"},
    }
    assert activity_watch.alert_kind(change) == "settings_by_non_admin"
    assert activity_watch.alert_kind({**change, "fields": {"role": "admin"}}) == ""
    assert activity_watch.alert_kind({**change, "category": "files"}) == ""
    assert activity_watch.alert_kind({**change, "trigger": "app"}) == "token_change"
    assert activity_watch.alert_kind({**change, "result": "refused"}) == ""


def test_alerts_go_out_only_for_the_kinds_chosen(monkeypatch):
    sent = []
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda *a, **k: sent.append((a, k)))
    row = {"source": "event", "kind": "ip_blocked", "text": "Address blocked", "category": "system"}
    cfg = activity_watch.settings()
    assert activity_watch.handle([row], cfg) == 0 and sent == []  # off by default
    cfg["alerts"]["block_added"] = True
    assert activity_watch.handle([row], cfg) == 1
    (args, kw) = sent[0]
    assert "An address was blocked" in args[0] and kw["text"]["title_key"] == "alert.activity.block_added"
    assert kw["record"] is False


def test_the_watcher_forwards_only_new_entries_of_the_chosen_categories(monkeypatch):
    activity_watch.save_syslog({"enabled": True, "host": "192.168.1.20", "categories": ["signins"]})
    assert activity_watch._state["last"]  # the starting point is set: nothing old is sent
    with users_db_session() as conn:
        for event in ("auth.login.success", "user.created"):
            conn.execute(
                "INSERT INTO security_audit_log (event_type, actor_username, status, details_json, timestamp)"
                " VALUES (?, 'kim', 'success', '{}', ?)",
                (event, time.time()),
            )
    assert activity_watch.poll_once() == 2
    queued = list(activity_watch.SENDER.queue)
    assert len(queued) == 1 and b"auth.login.success" in queued[0]
    assert activity_watch.poll_once() == 0
    st = activity_watch.public_state()
    assert st["syslog"]["status"]["queued"] == 1 and st["watching"] is True


def test_turning_everything_off_stops_the_watcher():
    activity_watch.save_alerts({"block_added": True})
    assert activity_watch._state["thread"] is not None
    activity_watch.save_alerts({"block_added": False})
    assert activity_watch._state["thread"] is None
    with open(activity_watch.STATE_FILE, encoding="utf-8") as fh:
        assert json.load(fh)["alerts"]["block_added"] is False
