"""later-security: suggested fixes from the app image scan. What a newer image can fix (with the update
check's last answer, never a registry call), what the scanner says does not affect the app, what has no
fix yet and since when, grouped by app worst first; one finding set aside for 90 days with a reason,
written in the security log. Administrators only; nothing changes an app."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import app_scan_fixes as api
from backend.auth import AuthenticatedPrincipal, get_current_principal
from backend.services import app_scan as sc
from backend.services import app_scan_fixes as fx
from backend.services import app_scan_trivy as tv
from backend.services import docker_updates

A = "sha256:" + "a" * 64
B = "sha256:" + "b" * 64
C = "sha256:" + "c" * 64
DAY = 86400.0


def vuln(cve, sev, pkg="openssl", fixed="3.0.15", status=""):
    v = {"VulnerabilityID": cve, "PkgName": pkg, "InstalledVersion": "1", "FixedVersion": fixed, "Severity": sev}
    if status:
        v["Status"] = status
    return v


WEB = {
    "Results": [
        {
            "Vulnerabilities": [
                vuln("CVE-2026-0001", "HIGH"),
                vuln("CVE-2026-0002", "CRITICAL", fixed=""),
                vuln("CVE-2026-0003", "LOW", pkg="zlib"),
                vuln("CVE-2026-0004", "CRITICAL", pkg="curl"),
                vuln("CVE-2026-0005", "MEDIUM", pkg="perl", fixed="", status="not_affected"),
            ]
        }
    ]
}
DB = {"Results": [{"Vulnerabilities": [vuln("CVE-2026-0101", "MEDIUM", pkg="libxml2")]}]}


@pytest.fixture
def scan(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "CONFIG_FILE", str(tmp_path / "app_scan.json"))
    monkeypatch.setattr(tv, "DIR", str(tmp_path / "trivy"))
    monkeypatch.setattr(fx, "DISMISS_FILE", str(tmp_path / "app_scan_dismissed.json"))
    monkeypatch.setattr(sc, "_STATE", {"job": None, "watch_at": 0.0, "waiting": False})
    monkeypatch.setattr(sc, "_BADGES", {"at": 0.0, "data": {}})
    monkeypatch.setattr(sc, "kev_ids", lambda: set())
    monkeypatch.setattr(sc, "audit", lambda *a: None)
    apps = {A: {"names": ["web"], "image": "web:1"}, B: {"names": ["db"], "image": "db:16"}}
    monkeypatch.setattr(sc, "apps_by_image", lambda force=False: apps)
    monkeypatch.setattr(docker_updates, "get_cached_update_status", lambda: {"containers": {}})
    sc._store(on=True)
    return apps


def matched(monkeypatch, image_id, report, when=None):
    """match_image for real, with Trivy's report given."""
    monkeypatch.setattr(tv, "match", lambda i: report)
    monkeypatch.setattr(tv, "db_built_at", lambda: 1.0)
    sc._write(image_id, image="x", sbom_at=1.0)
    if when is not None:
        monkeypatch.setattr(sc.time, "time", lambda: when)
    return sc.match_image(image_id)


def updates(monkeypatch, **by_name):
    monkeypatch.setattr(docker_updates, "get_cached_update_status", lambda: {"containers": by_name})


def row(name):
    return next(r for r in fx.suggestions()["apps"] if r["name"] == name)


# --- what the scan keeps --------------------------------------------------------------------------


def test_the_scanners_own_status_is_kept_and_each_finding_has_a_first_seen_time(scan, monkeypatch):
    rec = matched(monkeypatch, A, WEB, when=1000.0)
    by_id = {f["id"]: f for f in rec["findings"]}
    assert by_id["CVE-2026-0005"]["status"] == "not_affected" and by_id["CVE-2026-0001"]["status"] == ""
    assert {f["first_seen"] for f in rec["findings"]} == {1000.0}
    # matched again later (the daily update): the first time stays, a new finding gets its own
    later = {"Results": [{"Vulnerabilities": [*WEB["Results"][0]["Vulnerabilities"], vuln("CVE-2026-0009", "LOW")]}]}
    rec = matched(monkeypatch, A, later, when=5000.0)
    by_id = {f["id"]: f["first_seen"] for f in rec["findings"]}
    assert by_id["CVE-2026-0002"] == 1000.0 and by_id["CVE-2026-0009"] == 5000.0
    # the same weakness in the same package in another app's image was seen at that first time too
    rec = matched(monkeypatch, B, {"Results": [{"Vulnerabilities": [vuln("CVE-2026-0002", "CRITICAL", fixed="")]}]})
    assert rec["findings"][0]["first_seen"] == 1000.0


def test_first_seen_times_go_with_the_images_no_app_uses(scan, monkeypatch):
    matched(monkeypatch, A, WEB, when=1000.0)
    matched(monkeypatch, B, DB, when=1000.0)
    sc.prune({B: scan[B]})  # web was removed
    with open(tv.sub("seen.json"), encoding="utf-8") as fh:
        seen = json.load(fh)
    assert set(seen) == {"CVE-2026-0101|libxml2"}


# --- the suggestions ------------------------------------------------------------------------------


def test_off_means_nothing_to_suggest(scan, monkeypatch):
    matched(monkeypatch, A, WEB)
    sc._store(on=False)
    assert fx.suggestions() == {"on": False, "apps": [], "days": 90}


def test_a_newer_image_can_fix_what_has_a_fixed_version(scan, monkeypatch):
    matched(monkeypatch, A, WEB)
    facts = {"from_tag": "1", "to_tag": "2", "major_jump": False}
    updates(monkeypatch, web={"name": "web", "has_update": True, "status": "update_available", "update": facts})
    r = row("web")
    assert (r["total"], r["fixed"], r["worst"], r["serious"]) == (5, 3, "CRITICAL", 2)
    assert r["update"] == {"state": "ready", "facts": facts}
    update = r["suggestions"][0]
    assert update == {"kind": "update", "fixes": 3, "of": 5, "update": "ready"}


def test_without_a_newer_image_it_says_so_and_unknown_when_not_checked(scan, monkeypatch):
    matched(monkeypatch, A, WEB)
    updates(monkeypatch, web={"name": "web", "has_update": False, "status": "up_to_date"})
    assert row("web")["suggestions"][0]["update"] == "none"
    assert row("web")["update"] == {"state": "none", "facts": None}
    updates(monkeypatch, web={"name": "web", "has_update": False, "status": "policy_off"})
    assert row("web")["suggestions"][0]["update"] == "unknown"
    updates(monkeypatch)
    assert row("web")["suggestions"][0]["update"] == "unknown"
    # an update check that cannot be read is "unknown" too, not a failure of the list
    monkeypatch.setattr(docker_updates, "get_cached_update_status", lambda: (_ for _ in ()).throw(OSError("x")))
    assert row("web")["suggestions"][0]["update"] == "unknown"


def test_not_affecting_the_app_only_when_the_scanner_says_so_and_no_fix_with_the_day_first_seen(scan, monkeypatch):
    matched(monkeypatch, A, WEB, when=2000.0)
    kinds = {s["kind"]: s for s in row("web")["suggestions"]}
    assert kinds["unused"] == {"kind": "unused", "count": 1}
    # CVE-2026-0002 has no fix; CVE-2026-0005 has none either but the scanner says it does not affect the app
    assert kinds["nofix"] == {"kind": "nofix", "count": 1, "first_seen": 2000.0}
    matched(monkeypatch, B, DB)
    assert [s["kind"] for s in row("db")["suggestions"]] == ["update"]  # nothing the scanner did not say


def test_apps_are_grouped_worst_first(scan, monkeypatch):
    scan[C] = {"names": ["clean", "web-2"], "image": "c:1"}
    matched(monkeypatch, B, DB)
    matched(monkeypatch, A, WEB)
    matched(monkeypatch, C, {"Results": []})
    names = [r["name"] for r in fx.suggestions()["apps"]]
    assert names == ["web", "db"]  # an app with no findings is left out
    scan[C] = {"names": ["web-2"], "image": "c:1"}
    matched(monkeypatch, C, {"Results": [{"Vulnerabilities": [vuln("CVE-2026-0201", "CRITICAL", fixed="")]}]})
    # both Critical: the one with more fixable serious findings first
    assert [r["name"] for r in fx.suggestions()["apps"]] == ["web", "web-2", "db"]
    sc._write(C, matched_at=None)
    assert "web-2" not in [r["name"] for r in fx.suggestions()["apps"]]  # not matched yet


# --- setting one aside ----------------------------------------------------------------------------


def test_a_dismissed_finding_leaves_the_counts_for_90_days(scan, monkeypatch):
    matched(monkeypatch, A, WEB)
    entry = fx.dismiss("web", "CVE-2026-0004", "curl", "  The app never runs curl\n ", by="sam", now=10.0)
    assert entry["reason"] == "The app never runs curl" and entry["until"] == 10.0 + 90 * DAY
    assert entry["severity"] == "CRITICAL" and entry["by"] == "sam"
    monkeypatch.setattr(fx.time, "time", lambda: 20.0)
    r = row("web")
    assert (r["total"], r["fixed"]) == (4, 2)
    assert "CVE-2026-0004" not in [f["id"] for f in r["findings"]]
    assert r["dismissed"] == [
        {
            "id": "CVE-2026-0004",
            "pkg": "curl",
            "severity": "CRITICAL",
            "reason": "The app never runs curl",
            "by": "sam",
            "until": entry["until"],
        }
    ]
    # another app with the same image keeps it
    scan[A]["names"].append("web-2")
    assert "CVE-2026-0004" in [f["id"] for f in row("web-2")["findings"]]
    # after 90 days it is back by itself
    monkeypatch.setattr(fx.time, "time", lambda: 11.0 + 90 * DAY)
    assert row("web")["total"] == 5 and row("web")["dismissed"] == []


def test_all_findings_dismissed_keeps_the_app_with_what_was_set_aside(scan, monkeypatch):
    matched(monkeypatch, B, DB)
    fx.dismiss("db", "CVE-2026-0101", "libxml2", "Only read at build time")
    r = row("db")
    assert (r["total"], r["worst"], r["suggestions"], len(r["dismissed"])) == (0, "", [], 1)


def test_show_again_and_what_a_dismissal_needs(scan, monkeypatch):
    matched(monkeypatch, A, WEB)
    with pytest.raises(ValueError):
        fx.dismiss("web", "CVE-2026-0004", "curl", " \n ")
    with pytest.raises(ValueError):
        fx.dismiss("web", "CVE-2026-0004", "curl", "x" * 201)
    with pytest.raises(KeyError):
        fx.dismiss("web", "CVE-2026-0004", "openssl", "wrong package")
    with pytest.raises(KeyError):
        fx.dismiss("nobody", "CVE-2026-0004", "curl", "no such app")
    fx.dismiss("web", "CVE-2026-0004", "curl", "Fine\x07 for now")
    assert fx.dismissed()[fx.key_of("web", "CVE-2026-0004", "curl")]["reason"] == "Fine  for now"
    assert fx.restore("web", "CVE-2026-0004", "curl") is True
    assert fx.restore("web", "CVE-2026-0004", "curl") is False
    assert "CVE-2026-0004" in [f["id"] for f in row("web")["findings"]]


def test_the_number_set_aside_is_limited(scan, monkeypatch):
    matched(monkeypatch, A, WEB)
    monkeypatch.setattr(fx, "MAX_DISMISSED", 1)
    fx.dismiss("web", "CVE-2026-0004", "curl", "one")
    fx.dismiss("web", "CVE-2026-0004", "curl", "the same one again")  # replacing is fine
    with pytest.raises(ValueError):
        fx.dismiss("web", "CVE-2026-0001", "openssl", "two")


# --- the routes -----------------------------------------------------------------------------------


def _client(*scopes, role="admin"):
    app = FastAPI()
    app.include_router(api.router, prefix="/api")
    who = AuthenticatedPrincipal({"user_id": f"u-{role}", "username": role, "role_id": role, "scopes": list(scopes)})
    app.dependency_overrides[get_current_principal] = lambda: who
    return TestClient(app)


def test_administrators_only(scan):
    for role in ("member", "kid", "guest"):
        c = _client("containers:read", "containers:manage", "shares:read", role=role)
        assert c.get("/api/security-hub/app-fixes").status_code == 403
        body = {"app": "web", "id": "CVE-2026-0004", "pkg": "curl", "reason": "x"}
        assert c.post("/api/security-hub/app-fixes/dismiss", json=body).status_code == 403
        assert c.post("/api/security-hub/app-fixes/restore", json=body).status_code == 403


def test_the_routes_dismiss_and_show_again_and_write_the_security_log(scan, monkeypatch):
    logged = []
    monkeypatch.setattr(api.users_db, "log_security_event", lambda ev, st, **kw: logged.append((ev, st, kw)))
    matched(monkeypatch, A, WEB)
    c = _client("system:config")
    got = c.get("/api/security-hub/app-fixes").json()
    assert got["on"] is True and got["days"] == 90 and got["apps"][0]["name"] == "web"
    body = {"app": "web", "id": "CVE-2026-0004", "pkg": "curl", "reason": "Not reachable from outside"}
    r = c.post("/api/security-hub/app-fixes/dismiss", json=body)
    assert r.status_code == 200 and r.json()["dismissed"]["reason"] == "Not reachable from outside"
    ev, status, kw = logged[-1]
    assert (ev, status, kw["actor_username"]) == ("app_scan.finding.dismissed", "success", "admin")
    assert kw["details"] == {
        "app": "web",
        "finding": "CVE-2026-0004",
        "pkg": "curl",
        "days": 90,
        "reason": "Not reachable from outside",
    }
    assert c.get("/api/security-hub/app-fixes").json()["apps"][0]["dismissed"][0]["id"] == "CVE-2026-0004"
    assert c.post("/api/security-hub/app-fixes/restore", json=body).json() == {"status": "ok", "removed": True}
    assert logged[-1][0] == "app_scan.finding.restored"
    n = len(logged)
    assert c.post("/api/security-hub/app-fixes/restore", json=body).json()["removed"] is False
    assert len(logged) == n  # nothing shown again, nothing written


def test_the_routes_refuse_what_cannot_be_set_aside(scan, monkeypatch):
    monkeypatch.setattr(api.users_db, "log_security_event", lambda *a, **k: pytest.fail("logged"))
    matched(monkeypatch, A, WEB)
    c = _client("system:config")
    base = {"app": "web", "id": "CVE-2026-0004", "pkg": "curl"}
    assert c.post("/api/security-hub/app-fixes/dismiss", json={**base, "reason": ""}).status_code == 422
    assert c.post("/api/security-hub/app-fixes/dismiss", json={**base, "reason": "   "}).status_code == 400
    assert c.post("/api/security-hub/app-fixes/dismiss", json={**base, "pkg": "x", "reason": "r"}).status_code == 404
    assert c.post("/api/security-hub/app-fixes/dismiss", json={**base, "reason": "r" * 201}).status_code == 422


def test_nothing_here_updates_an_app(scan, monkeypatch):
    monkeypatch.setattr(api.users_db, "log_security_event", lambda *a, **k: None)
    for name in ("update_single_container", "update_all_containers", "check_all_container_updates"):
        monkeypatch.setattr(docker_updates, name, lambda *a, **k: pytest.fail("an update ran"))
    matched(monkeypatch, A, WEB)
    updates(monkeypatch, web={"name": "web", "has_update": True, "status": "update_available", "update": {}})
    c = _client("system:config")
    assert c.get("/api/security-hub/app-fixes").status_code == 200
    body = {"app": "web", "id": "CVE-2026-0004", "pkg": "curl", "reason": "later"}
    assert c.post("/api/security-hub/app-fixes/dismiss", json=body).status_code == 200


def test_dismissing_all_serious_cves_clears_apps_badges_and_advisor(scan, monkeypatch):
    from backend.services import security_advisor

    matched(monkeypatch, A, WEB)
    scan[A]["names"].append("web-2")
    assert set(sc.serious_apps()) == {"web", "web-2"}
    assert "web" in sc.badges()

    fx.dismiss("web", "CVE-2026-0001", "openssl", "Not exposed")
    fx.dismiss("web", "CVE-2026-0004", "curl", "Not used at runtime")

    # web is now clear across apps(), badges(), serious_apps(), and advisor; web-2 stays flagged
    web_row = next(r for r in sc.apps() if r["name"] == "web")
    web2_row = next(r for r in sc.apps() if r["name"] == "web-2")
    assert web_row["serious"] == 0 and web_row["look"] == ""
    assert web2_row["serious"] == 2
    assert sc.serious_apps() == ["web-2"]
    assert "web" not in sc.badges()
    assert row("web")["serious"] == 0

    checks: list = []
    issues: list = []
    security_advisor._check_app_scan(checks, issues)
    assert checks[0]["params"]["apps"] == "web-2"

    # Restoring one serious CVE immediately brings web back
    fx.restore("web", "CVE-2026-0004", "curl")
    assert set(sc.serious_apps()) == {"web", "web-2"}
