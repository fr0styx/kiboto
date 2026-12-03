"""The weekly report's receiver (tools/health-signal-receiver): what it keeps and what it shows."""

import datetime as dt
import importlib.util
import json
import os
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

HERE = os.path.join(os.path.dirname(__file__), "..", "tools", "health-signal-receiver", "receiver.py")
spec = importlib.util.spec_from_file_location("health_receiver", HERE)
rx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rx)

GOOD = {
    "schema": 1,
    "id": "a" * 32,
    "version": "2.1.0",
    "platform": "unraid",
    "arch": "x86_64",
    "variant": "full",
    "edition": "companion",
    "drives": "5-8",
    "features": ["ups", "containers", "ups"],
}
MON = dt.date(2026, 11, 30)


def test_a_good_report_becomes_a_row_and_anything_else_is_refused():
    row, err = rx.validate(GOOD)
    assert err is None and row["features"] == "containers,ups" and row["edition"] == "companion"
    assert rx.validate({**GOOD, "hostname": "nas"})[1] == "unknown field hostname"
    assert rx.validate({**GOOD, "schema": 3})[1] == "unknown schema"
    assert rx.validate({**GOOD, "schema": 2})[1] == "bad channel"  # schema 2 says what the build is
    assert rx.validate({**GOOD, "channel": "release"})[1] == "unknown field channel"  # not in schema 1
    assert rx.validate({**GOOD, "id": "../etc"})[1] == "bad id"
    assert rx.validate({**GOOD, "features": ["telemetry"]})[1] == "bad features"
    assert rx.validate({**GOOD, "edition": "server"})[1] == "bad edition"
    no_edition = {k: v for k, v in GOOD.items() if k != "edition"}
    assert rx.validate(no_edition)[0]["edition"] == "unknown"
    assert rx.validate([GOOD])[1] == "not an object"


def test_one_row_per_install_per_week_and_old_weeks_go(tmp_path):
    store = rx.Store(str(tmp_path / "r.db"))
    row, _ = rx.validate(GOOD)
    assert store.add(row, MON, 0) and store.add(row, MON + dt.timedelta(days=2), 0)
    assert store.week_totals(rx.iso_week(MON))["installs"] == 1
    assert store.add(row, MON - dt.timedelta(weeks=30), 0)  # a report from long ago
    assert store.prune(MON) == 1
    summary = store.summary(MON)
    assert len(summary["weeks"]) == rx.KEEP_WEEKS
    assert {k: summary["weeks"][-1][k] for k in ("week", "installs", "new", "returning")} == {
        "week": "2026-W49",
        "installs": 1,
        "new": 1,
        "returning": 0,
    }
    assert summary["installs_ever"] == 1
    totals = summary["this_week"]
    assert totals["platform"] == {"unraid": 1} and totals["features"] == {"containers": 1, "ups": 1}


def test_a_flood_of_new_installs_is_capped_but_known_ones_still_report(tmp_path, monkeypatch):
    monkeypatch.setattr(rx, "NEW_INSTALLS_PER_HOUR", 2)
    store = rx.Store(str(tmp_path / "r.db"))
    rows = [rx.validate({**GOOD, "id": f"{i:032x}"})[0] for i in range(3)]
    assert store.add(rows[0], MON, 10) and store.add(rows[1], MON, 20)
    assert not store.add(rows[2], MON, 30)  # third new one this hour
    assert store.add(rows[0], MON, 40)  # a known install is never capped
    assert store.add(rows[2], MON, 3700)  # the next hour


@pytest.fixture
def servers(tmp_path):
    store = rx.Store(str(tmp_path / "r.db"))
    pub = ThreadingHTTPServer(("127.0.0.1", 0), type("P", (rx.PublicHandler,), {"store": store}))
    adm = ThreadingHTTPServer(("127.0.0.1", 0), type("A", (rx.AdminHandler,), {"store": store}))
    for s in (pub, adm):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{pub.server_port}", f"http://127.0.0.1:{adm.server_port}"
    for s in (pub, adm):
        s.shutdown()


def _post(url, data, raw=None):
    req = urllib.request.Request(
        url,
        data=raw if raw is not None else json.dumps(data).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_the_public_side_takes_reports_and_shows_only_totals(servers):
    public, admin = servers
    assert _post(f"{public}/v1/report", GOOD) == 204
    assert _post(f"{public}/v1/report", {**GOOD, "serial": "x"}) == 400
    assert _post(f"{public}/v1/report", None, raw=b"{" * (rx.MAX_BODY_BYTES + 1)) == 413
    assert _post(f"{public}/v1/report", None, raw=b"not json") == 400
    with urllib.request.urlopen(f"{public}/v1/stats", timeout=5) as r:
        stats = json.load(r)
        assert r.headers["Access-Control-Allow-Origin"] == "*"
    assert set(stats) >= {"week", "installs", "version", "features"}
    for path in ("/", "/api/summary", "/admin/"):  # the dashboard is never on the public side
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(f"{public}{path}", timeout=5)
        assert e.value.code == 404


def test_the_admin_side_has_the_dashboard_and_the_summary(servers):
    public, admin = servers
    _post(f"{public}/v1/report", GOOD)
    with urllib.request.urlopen(f"{admin}/api/summary", timeout=5) as r:
        summary = json.load(r)
    assert summary["this_week"]["installs"] == 1
    with urllib.request.urlopen(f"{admin}/", timeout=5) as r:
        page = r.read().decode()
        assert r.headers["X-Frame-Options"] == "DENY"
    assert "Kiboto installs" in page and "api/summary" in page
    assert _post(f"{admin}/v1/report", GOOD) in (404, 501)  # reports only on the public side


# --- schema 2: the build channel, the install's age and the usage details ---------------------------

V2 = {
    "schema": 2,
    "id": "b" * 32,
    "version": "2.1.2",
    "channel": "release",
    "platform": "generic_linux",
    "arch": "x86_64",
    "variant": "full",
    "edition": "os",
    "age": "1-4w",
    "drives": "3-4",
}
DETAILS = {
    "features": ["containers", "backups"],
    "from_version": "2.1.1",
    "language": "de",
    "ram": "16-32",
    "cpu_cores": "5-8",
    "gpu": "intel",
    "npu": False,
    "pools": "1",
    "pool_fs": ["zfs"],
    "encrypted": True,
    "capacity": "4-16",
    "shares": ["smb", "nfs"],
    "apps": "1-5",
    "catalog": ["jellyfin", "immich"],
    "ai": "ollama",
    "users": "2-5",
    "secure_boot": "on",
    "tpm": True,
    "boot_copies": True,
}


def test_schema_2_basic_and_details_are_checked_field_by_field():
    row, err = rx.validate(V2)
    assert err is None and row["channel"] == "release" and row["age"] == "1-4w" and row["details"] == ""
    row, err = rx.validate({**V2, **DETAILS})
    assert err is None and row["features"] == "backups,containers"
    stored = json.loads(row["details"])
    assert stored["catalog"] == ["immich", "jellyfin"] and stored["tpm"] is True and "features" not in stored
    for bad in (
        {"channel": "nightly"},
        {"age": "2y"},
        {"ram": "64"},
        {"gpu": "voodoo"},
        {"npu": "yes"},
        {"pool_fs": ["ntfs"]},
        {"shares": ["smb", "afp"]},
        {"catalog": ["../x"]},
        {"catalog": [f"app{i}" for i in range(rx.MAX_CATALOG_IDS + 1)]},
        {"from_version": "2.1.1; rm"},
        {"secure_boot": True},
        {"hostname": "nas"},
    ):
        assert rx.validate({**V2, **bad})[1] is not None, bad


def test_an_old_database_gets_the_new_columns_in_place(tmp_path):
    import sqlite3

    path = str(tmp_path / "r.db")
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE reports (id TEXT NOT NULL, week TEXT NOT NULL, version TEXT NOT NULL, platform TEXT NOT NULL,"
        " arch TEXT NOT NULL, variant TEXT NOT NULL, drives TEXT NOT NULL, features TEXT NOT NULL,"
        " edition TEXT NOT NULL DEFAULT 'unknown', PRIMARY KEY (id, week));"
        f"INSERT INTO reports VALUES ('{'c' * 32}', '2026-W48', '2.1.1', 'unraid', 'x86_64', 'full', '5-8', 'ups', 'companion');"
    )
    old.commit()
    old.close()
    store = rx.Store(path)
    assert store.week_totals("2026-W48")["channel"] == {"unknown": 1}
    row, _ = rx.validate({**V2, **DETAILS})
    assert store.add(row, MON, 0)
    summary = store.summary(MON, channel="all")
    assert summary["weeks"][-2]["installs"] == 1 and summary["weeks"][-1]["new"] == 1
    # the old install reports again: returning, not new (its first week came from the old rows)
    again, _ = rx.validate({**GOOD, "id": "c" * 32})
    store.add(again, MON, 0)
    w = store.summary(MON, channel="all")["weeks"][-1]
    assert (w["installs"], w["new"], w["returning"], w["kept_from_last_week"]) == (2, 1, 1, 1)


def test_main_builds_are_left_out_unless_asked_for_and_filters_work(tmp_path):
    store = rx.Store(str(tmp_path / "r.db"))
    for i, (channel, edition) in enumerate([("release", "os"), ("main", "os"), ("release", "companion")]):
        row, _ = rx.validate({**V2, "id": f"{i:032x}", "channel": channel, "edition": edition})
        store.add(row, MON, 0)
    week = rx.iso_week(MON)
    assert store.summary(MON)["this_week"]["installs"] == 2  # releases by default
    assert store.summary(MON, channel="main")["this_week"]["installs"] == 1
    assert store.summary(MON, channel="all", edition="os")["this_week"]["installs"] == 2
    assert store.week_totals(week, channel="release", edition="companion")["installs"] == 1
    assert set(store.summary(MON)["filters"]["channels"]) == {"release", "main"}


def test_the_public_totals_hide_small_groups_and_main_builds(tmp_path):
    store = rx.Store(str(tmp_path / "r.db"))
    last = MON - dt.timedelta(weeks=1)
    for i in range(6):
        row, _ = rx.validate({**V2, "id": f"{i:032x}", "platform": "unraid" if i == 0 else "generic_linux"})
        store.add(row, last, 0)
    row, _ = rx.validate({**V2, "id": "f" * 32, "channel": "main"})
    store.add(row, last, 0)
    pub = store.public_totals(rx.iso_week(last))
    assert pub["installs"] == 6 and "channel" not in pub
    assert pub["platform"] == {"generic_linux": 5} and pub["hidden"]["platform"] == 1


def test_refusals_are_counted_by_a_fixed_reason_never_the_senders_text(tmp_path):
    store = rx.Store(str(tmp_path / "r.db"))
    for err in ("unknown field my-secret-hostname", "bad version", "not JSON", "too large"):
        store.count(rx.reason_of(err), MON)
    store.count("accepted", MON, now=0)
    day = store.summary(MON)["health"]["days"][-1]
    assert day == {
        "day": MON.isoformat(),
        "unknown field": 1,
        "bad field": 1,
        "not JSON": 1,
        "too large": 1,
        "accepted": 1,
    }
    assert "my-secret-hostname" not in json.dumps(store.summary(MON))
    assert store.summary(MON)["health"]["last_report"] == "1970-01-01 00:00 UTC"


def test_versions_behind_the_newest_and_adoption_per_week(tmp_path):
    store = rx.Store(str(tmp_path / "r.db"))
    for i, v in enumerate(["2.1.2", "2.1.2", "2.1.1", "2.0.8", "2.0.6"]):
        row, _ = rx.validate({**V2, "id": f"{i:032x}", "version": v})
        store.add(row, MON, 0)
    s = store.summary(MON)
    assert s["latest_version"] == "2.1.2"
    assert s["behind_latest"] == {"latest": 2, "1": 1, "2": 1, "3+": 1}
    assert s["adoption"]["weeks"][-1]["versions"]["2.1.2"] == 2


def test_the_admin_summary_takes_filters_from_the_query(servers):
    public, admin = servers
    assert _post(f"{public}/v1/report", {**V2, **DETAILS}) == 204
    assert _post(f"{public}/v1/report", {**V2, "id": "e" * 32, "channel": "main"}) == 204
    with urllib.request.urlopen(f"{admin}/api/summary?channel=main", timeout=5) as r:
        assert json.load(r)["this_week"]["installs"] == 1
    with urllib.request.urlopen(f"{admin}/api/summary?channel=bogus", timeout=5) as r:
        s = json.load(r)
    assert s["filters"]["channel"] == "release" and s["this_week"]["details"]["catalog"] == {"immich": 1, "jellyfin": 1}
    assert _post(f"{public}/v1/report", {**V2, "serial": "x"}) == 400
    with urllib.request.urlopen(f"{admin}/api/summary", timeout=5) as r:
        assert json.load(r)["health"]["days"][-1]["unknown field"] == 1


def test_a_negative_length_or_a_stalled_sender_holds_nothing(servers):
    """Content-Length: -1 passed the size check, and rfile.read(-1) read until the sender closed: no
    limit at all. A sender that stalls gives its thread back after the handler's timeout."""
    import socket

    public, _admin = servers
    host, port = public.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=5) as s:
        s.sendall(
            b"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: -1\r\n\r\n"
        )
        answer = s.recv(200).decode("latin-1")
    assert answer.startswith("HTTP/1.0 413") or answer.startswith("HTTP/1.1 413")
    assert rx.PublicHandler.timeout == 15 and rx.AdminHandler.timeout == 15
