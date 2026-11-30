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
    assert rx.validate({**GOOD, "schema": 2})[1] == "unknown schema"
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
    assert len(summary["weeks"]) == rx.KEEP_WEEKS and summary["weeks"][-1] == {
        "week": "2026-W49",
        "installs": 1,
        "new": 1,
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
