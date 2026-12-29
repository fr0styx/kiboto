"""Tests for backend.api.security_hub (Wave 2: Security Hub app)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import helper_access
from backend.api import security_hub
from backend.auth import AuthenticatedPrincipal, get_current_principal


@pytest.fixture(autouse=True)
def _fresh_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    # A check without a request uses the last request's scheme. The HTTPS summary
    # test otherwise changes the baseline of a later test (random order 411532).
    from backend.services import security_advisor

    monkeypatch.setattr(security_advisor, "_last_https", {"seen": False})


def _principal(*scopes: str, username: str = "admin", role: str = "admin") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {"user_id": f"u-{username}", "username": username, "role_id": role, "scopes": list(scopes)}
    )


def _make_client(principal: AuthenticatedPrincipal) -> TestClient:
    app = FastAPI()
    app.include_router(security_hub.router, prefix="/api")
    app.dependency_overrides[get_current_principal] = lambda: principal
    return TestClient(app)


def _stub_all_green(monkeypatch: pytest.MonkeyPatch) -> None:
    now = time.time()
    monkeypatch.setattr(
        security_hub.security_advisor,
        "evaluate_security_posture",
        lambda req=None: {
            "score": 96,
            "grade": "A",
            "status": "secure",
            "checks": [
                {
                    "id": "https",
                    "name": "HTTPS enabled",
                    "category": "Network",
                    "passed": True,
                    "penalty": 0,
                    "severity": "info",
                    "details": "TLS is active.",
                }
            ],
            "issues": [],
            "evaluated_at": now,
        },
    )
    monkeypatch.setattr(
        security_hub.security_advisor,
        "exposed_ai_runtimes",
        lambda: [],
    )
    fake_guard = SimpleNamespace(
        status=lambda: {
            "enabled": True,
            "canaries": True,
            "rename_delete_limit": 25,
            "suspicious_limit": 3,
            "frozen": False,
            "frozen_at": None,
            "reason": "",
            "source": {},
            "snapshots": [],
            "canary_count": 4,
            "watch_mode": "inotify",
        }
    )
    monkeypatch.setattr(security_hub.ransomware_guard, "get_guard", lambda: fake_guard)
    monkeypatch.setattr(security_hub.malware_scan, "quarantined", lambda: [])
    monkeypatch.setattr(
        security_hub.malware_scan,
        "status",
        lambda: {
            "enabled": True,
            "running": True,
            "ready": True,
            "signatures": "ClamAV 1.4.0/27400",
            "kinds": {"upload_link": True, "inbox": True, "upload": False},
            "scanned": 120,
            "found": 0,
            "skipped": 2,
            "limit_mb": 25,
            "quarantine": [],
        },
    )
    monkeypatch.setattr(security_hub.firewall, "state", lambda: {"enabled": True, "outside": {"web": False}})
    monkeypatch.setattr(security_hub.firewall, "capability", lambda: (True, ""))
    monkeypatch.setattr(security_hub.firewall, "home", lambda: (("192.168.1.0/24",), ("fe80::/10",)))
    monkeypatch.setattr(security_hub.firewall, "ruleset", lambda st: "table inet kiboto {}")
    monkeypatch.setattr(security_hub.firewall, "trial", lambda: None)
    monkeypatch.setattr(
        security_hub.firewall,
        "home_question",
        lambda st=None: {"ask": False, "seen": [], "public_home": [], "chosen": True, "home": []},
    )
    monkeypatch.setattr(security_hub.ip_block, "list_blocks", lambda: [])
    monkeypatch.setattr(
        security_hub.listening_ports,
        "list_ports",
        lambda: {
            "supported": True,
            "total_count": 2,
            "exposed_count": 1,
            "ports": [
                {
                    "protocol": "tcp",
                    "address": "0.0.0.0",
                    "port": 443,
                    "exposure": "all_interfaces",
                    "process": "kiboto",
                    "pid": 100,
                },
                {
                    "protocol": "tcp",
                    "address": "127.0.0.1",
                    "port": 8082,
                    "exposure": "loopback",
                    "process": "python",
                    "pid": 101,
                },
            ],
        },
    )
    monkeypatch.setattr(
        security_hub.host_security_hw,
        "collect",
        lambda: {
            "tpm_present": True,
            "tpm_version": "2.0",
            "tpm_devices": ["tpm0"],
            "secure_boot": "enabled",
            "entropy_bits": 256,
            "entropy_pool_bits": 256,
            "hw_rng": "tpm-rng-0",
            "aes_ni": True,
            "crypto_flags": ["aes", "sha_ni", "avx2"],
        },
    )
    monkeypatch.setattr(security_hub.secure_boot, "status", lambda: "on")
    monkeypatch.setattr(
        security_hub.app_scan,
        "status",
        lambda: {
            "on": True,
            "hour": 3,
            "java": False,
            "pinned": True,
            "job": None,
            "waiting": False,
            "db_built_at": now - 3600,
            "db_updated_at": now - 1800,
            "last_error": "",
            "apps": [{"name": "jellyfin", "image_id": "img1", "serious": 0, "kev": 0, "look": "", "sbom_at": now}],
        },
    )
    monkeypatch.setattr(security_hub.app_scan, "serious_apps", lambda: [])
    monkeypatch.setattr(
        security_hub.security_updates,
        "status",
        lambda: {"on": True, "last": now - 600, "kernel_without_zfs": "", "failed": False, "from_copy": False},
    )
    monkeypatch.setattr(security_hub.security_updates, "restart_needs", lambda: None)
    monkeypatch.setattr(security_hub.mfa_policy, "required_roles", lambda: ["admin"])
    monkeypatch.setattr(security_hub.users_db, "query_security_audit_logs", lambda limit=80: [])
    monkeypatch.setattr(
        security_hub.app_state,
        "Z_STATE",
        SimpleNamespace(lock=threading.Lock(), event_log=[]),
    )


def test_helper_access_blocks_security_hub() -> None:
    assert "/api/security-hub" in helper_access.NEVER
    assert helper_access.refusal("GET", "/api/security-hub/summary") == "never"
    assert helper_access.refusal("GET", "/api/security-hub/badge") == "never"


def test_rbac_requires_system_config(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_all_green(monkeypatch)
    for role, scopes in (("kid", ["shares:read"]), ("guest", ["shares:read"]), ("share_user", ["shares:read"])):
        client = _make_client(_principal(*scopes, username=role, role=role))
        assert client.get("/api/security-hub/badge").status_code == 403
        assert client.get("/api/security-hub/summary").status_code == 403

    admin_client = _make_client(_principal("system:config"))
    assert admin_client.get("/api/security-hub/badge").status_code == 200
    assert admin_client.get("/api/security-hub/summary").status_code == 200


def test_badge_green_warn_and_attention_states(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_all_green(monkeypatch)
    client = _make_client(_principal("system:config"))

    res = client.get("/api/security-hub/badge")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["score"] == 96
    assert body["grade"] == "A"
    assert body["attention_count"] == 0
    assert body["ransomware_frozen"] is False
    assert body["quarantine_count"] == 0

    # Warning state: update failed + secure boot waiting + app serious not in advisor issues
    security_hub.invalidate_badge_cache()
    monkeypatch.setattr(
        security_hub.security_updates,
        "status",
        lambda: {"on": True, "last": None, "kernel_without_zfs": "", "failed": True, "from_copy": False},
    )
    monkeypatch.setattr(security_hub.secure_boot, "status", lambda: "waiting")
    monkeypatch.setattr(security_hub.app_scan, "serious_apps", lambda: ["old-app"])
    warn_body = client.get("/api/security-hub/badge").json()
    assert warn_body["status"] == "warn"
    assert warn_body["attention_count"] == 3

    # Advisor already flagged sec-issue-app-scan or sec-issue-app-weaknesses -> do not double count
    for issue_id in ("sec-issue-app-scan", "sec-issue-app-weaknesses"):
        monkeypatch.setattr(
            security_hub.security_advisor,
            "evaluate_security_posture",
            lambda req=None, iid=issue_id: {
                "score": 82,
                "grade": "B",
                "status": "good",
                "checks": [],
                "issues": [{"id": iid, "severity": "medium", "title": "App weaknesses"}],
                "evaluated_at": time.time(),
            },
        )
        security_hub.invalidate_badge_cache()
        dedup_body = client.get("/api/security-hub/badge").json()
        assert dedup_body["status"] == "warn"
        assert dedup_body["attention_count"] == 3  # 1 advisor + 1 update_failed + 1 sb_waiting

    # Attention state: ransomware frozen + quarantine file
    monkeypatch.setattr(
        security_hub.ransomware_guard,
        "get_guard",
        lambda: SimpleNamespace(status=lambda: {"enabled": True, "frozen": True, "reason": "canary modified"}),
    )
    monkeypatch.setattr(security_hub.malware_scan, "quarantined", lambda: [{"id": "q1", "name": "bad.exe"}])
    security_hub.invalidate_badge_cache()
    att_body = client.get("/api/security-hub/badge").json()
    assert att_body["status"] == "attention"
    assert att_body["ransomware_frozen"] is True
    assert att_body["quarantine_count"] == 1
    assert att_body["attention_count"] == 5


def test_summary_aggregates_all_five_tabs_and_partitions_events(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_all_green(monkeypatch)
    now = time.time()
    monkeypatch.setattr(security_hub.security_updates, "restart_needs", lambda: ["linux-image"])
    monkeypatch.setattr(
        security_hub.ip_block,
        "list_blocks",
        lambda: [{"ip": "203.0.113.9", "reason": "brute force", "since": now - 60, "until": now + 3600}],
    )
    monkeypatch.setattr(security_hub.security_advisor, "exposed_ai_runtimes", lambda: ["ollama:11434"])
    monkeypatch.setattr(
        security_hub.app_state,
        "Z_STATE",
        SimpleNamespace(
            lock=threading.Lock(),
            event_log=[
                {
                    "id": 99,
                    "ts": now - 5,
                    "level": "critical",
                    "title": "Ransomware guard: canary modified",
                    "message": "Canary touched on media",
                    "details": {"key": "guard_frozen", "params": {"reason": "canary modified"}},
                },
                {
                    "id": 98,
                    "ts": now - 15,
                    "level": "info",
                    "title": "Ransomware guard",
                    "message": "Freeze lifted by admin",
                    "details": {"key": "guard_lifted", "params": {"by": "admin"}},
                },
                {
                    "id": 97,
                    "ts": now - 25,
                    "level": "info",
                    "title": "Unrelated event",
                    "message": "Ignored",
                    "details": {"key": "other"},
                },
            ],
        ),
    )
    monkeypatch.setattr(
        security_hub.users_db,
        "query_security_audit_logs",
        lambda limit=80: [
            {
                "id": 1,
                "event_type": "auth.lockout",
                "status": "blocked",
                "actor_username": "alice",
                "actor_ip": "203.0.113.9",
                "timestamp": now - 10,
                "details": {"attempts": 5},
            },
            {
                "id": 2,
                "event_type": "ransomware.freeze",
                "status": "warning",
                "actor_username": "bob",
                "actor_ip": "192.168.1.44",
                "timestamp": now - 20,
                "details": {"share": "media"},
            },
            {
                "id": 3,
                "event_type": "auth.login.failed",
                "status": "failure",
                "actor_username": "eve",
                "actor_ip": "198.51.100.7",
                "timestamp": now - 30,
                "details": {},
            },
            {
                "id": 4,
                "event_type": "user.login.success",
                "status": "success",
                "actor_username": "admin",
                "actor_ip": "192.168.1.10",
                "timestamp": now - 40,
                "details": {},
            },
        ],
    )

    client = _make_client(_principal("system:config"))
    res = client.get("/api/security-hub/summary")
    assert res.status_code == 200
    data: dict[str, Any] = res.json()

    assert data["posture"]["status"] == "warn"
    assert data["posture"]["attention_count"] == 1
    assert data["overview"]["updates"]["restart_needed"] is True
    assert data["overview"]["updates"]["restart_packages"] == ["linux-image"]
    assert data["overview"]["mfa_required_roles"] == ["admin"]
    assert len(data["overview"]["alerts"]) == 3

    assert data["ransomware"]["guard"]["canary_count"] == 4
    rg_events = data["ransomware"]["events"]
    assert len(rg_events) == 3
    assert [e["event_type"] for e in rg_events] == ["guard_frozen", "guard_lifted", "ransomware.freeze"]

    assert data["malware"]["scanner"]["ready"] is True
    assert data["malware"]["scanner"]["scanned"] == 120

    assert data["network"]["firewall"]["enabled"] is True
    assert data["network"]["firewall"]["home"] == ["192.168.1.0/24", "fe80::/10"]
    assert len(data["network"]["ip_blocks"]) == 1
    assert data["network"]["listening_ports"]["total_count"] == 2
    assert len(data["network"]["failed_signins"]) == 2

    assert data["hardware"]["host"]["tpm_present"] is True
    assert data["hardware"]["host"]["aes_ni"] is True
    assert data["hardware"]["secure_boot_status"] == "on"
    assert data["hardware"]["app_scan"]["on"] is True
    assert data["hardware"]["exposed_ai_runtimes"] == ["ollama:11434"]


def test_summary_and_badge_degrade_gracefully_on_service_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(security_hub.security_advisor, "evaluate_security_posture", boom)
    monkeypatch.setattr(security_hub.security_advisor, "exposed_ai_runtimes", boom)
    monkeypatch.setattr(security_hub.ransomware_guard, "get_guard", boom)
    monkeypatch.setattr(security_hub.malware_scan, "quarantined", boom)
    monkeypatch.setattr(security_hub.malware_scan, "status", boom)
    monkeypatch.setattr(security_hub.firewall, "state", boom)
    monkeypatch.setattr(security_hub.firewall, "capability", boom)
    monkeypatch.setattr(security_hub.firewall, "home", boom)
    monkeypatch.setattr(security_hub.firewall, "ruleset", boom)
    monkeypatch.setattr(security_hub.firewall, "trial", boom)
    monkeypatch.setattr(security_hub.firewall, "home_question", boom)
    monkeypatch.setattr(security_hub.ip_block, "list_blocks", boom)
    monkeypatch.setattr(security_hub.listening_ports, "list_ports", boom)
    monkeypatch.setattr(security_hub.host_security_hw, "collect", boom)
    monkeypatch.setattr(security_hub.secure_boot, "status", boom)
    monkeypatch.setattr(security_hub.app_scan, "status", boom)
    monkeypatch.setattr(security_hub.app_scan, "serious_apps", boom)
    monkeypatch.setattr(security_hub.security_updates, "status", boom)
    monkeypatch.setattr(security_hub.security_updates, "restart_needs", boom)
    monkeypatch.setattr(security_hub.mfa_policy, "required_roles", boom)
    monkeypatch.setattr(security_hub.users_db, "query_security_audit_logs", boom)
    monkeypatch.setattr(security_hub.app_state, "Z_STATE", SimpleNamespace())

    client = _make_client(_principal("system:config"))
    badge = client.get("/api/security-hub/badge")
    assert badge.status_code == 200
    assert badge.json()["status"] == "ok"
    assert badge.json()["attention_count"] == 0

    summary = client.get("/api/security-hub/summary")
    assert summary.status_code == 200
    body = summary.json()
    assert body["posture"]["status"] == "ok"
    assert body["network"]["firewall"]["possible"] is False
    assert body["network"]["listening_ports"]["supported"] is False
    assert body["hardware"]["host"]["tpm_present"] is False
    assert body["overview"]["alerts"] == []


# ==============================================================================
# Wave 2 Security Hub Upgrades — Features 1 through 6
# ==============================================================================


def test_feature1_remediation_action_url_and_mfa_policy_fix(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    import backend.config as cfg
    from backend.api import system as system_api
    from backend.services import mfa_policy, passkeys, safe_defaults_advisor, security_advisor

    monkeypatch.setattr(cfg, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(security_advisor, "is_using_default_password", lambda: True)
    monkeypatch.setattr(security_advisor, "reachable_from_outside", lambda now=None: True)
    monkeypatch.setattr(security_advisor, "exposed_ai_runtimes", lambda: ["ollama:11434"])

    posture = security_advisor.evaluate_security_posture(None)
    by_id = {c["id"]: c for c in posture["checks"]}
    assert by_id["default_password"]["remediation"]
    assert by_id["default_password"]["action_url"] == "#action:open-setup-wizard"
    assert by_id["https_transport"]["remediation"]
    assert by_id["ai_runtime_exposure"]["remediation"]

    saved_roles: list[list[str]] = []
    monkeypatch.setattr(mfa_policy, "required_roles", lambda: [])
    monkeypatch.setattr(mfa_policy, "set_required_roles", lambda roles: saved_roles.append(list(roles)) or list(roles))
    monkeypatch.setattr(passkeys, "has_passkeys", lambda uid: False)

    # Default Kiboto install has superadmin role only (no 'admin' role): never poisons mfa_policy.json
    monkeypatch.setattr("backend.users_db.get_role", lambda r: {"id": "superadmin"} if r == "superadmin" else None)

    # Superadmin without TOTP / passkey / passwordless OIDC is refused with ValueError
    monkeypatch.setattr(
        "backend.users_db.get_user_by_id",
        lambda uid: {
            "id": uid,
            "role_id": "superadmin",
            "mfa_enabled": False,
            "idp_type": "local",
            "password_hash": "h",
        },
    )
    p_no_mfa = _principal("system:config", username="alice", role="superadmin")
    with pytest.raises(ValueError):
        safe_defaults_advisor.apply_fix("mfa_policy_admins", principal=p_no_mfa)

    # OIDC admin WITH a local password_hash is still refused (matches mfa_policy.py:67)
    monkeypatch.setattr(
        "backend.users_db.get_user_by_id",
        lambda uid: {
            "id": uid,
            "role_id": "superadmin",
            "mfa_enabled": False,
            "idp_type": "oidc",
            "password_hash": "h",
        },
    )
    with pytest.raises(ValueError):
        safe_defaults_advisor.apply_fix("mfa_policy_admins", principal=p_no_mfa)

    # Passwordless OIDC superadmin succeeds and writes only existing role ['superadmin']
    monkeypatch.setattr(
        "backend.users_db.get_user_by_id",
        lambda uid: {"id": uid, "role_id": "superadmin", "mfa_enabled": False, "idp_type": "oidc", "password_hash": ""},
    )
    msg = safe_defaults_advisor.apply_fix("mfa_policy_admins", principal=p_no_mfa)
    assert "administrators" in msg.lower()
    assert saved_roles[-1] == ["superadmin"]

    # System API route passes principal and maps ValueError -> 400
    monkeypatch.setattr(
        "backend.users_db.get_user_by_id",
        lambda uid: {
            "id": uid,
            "role_id": "superadmin",
            "mfa_enabled": False,
            "idp_type": "local",
            "password_hash": "h",
        },
    )
    app = FastAPI()
    app.include_router(system_api.router, prefix="/api")
    app.dependency_overrides[get_current_principal] = lambda: p_no_mfa
    # Override route dependencies cleanly
    for route in system_api.router.routes:
        if getattr(route, "path", "") == "/system/security-posture/fix/{fix_id}":
            for d in getattr(route, "dependencies", []):
                if getattr(d, "dependency", None) is not None and d.dependency is not get_current_principal:
                    app.dependency_overrides[d.dependency] = lambda: None
    c = TestClient(app)
    r400 = c.post("/api/system/security-posture/fix/mfa_policy_admins")
    assert r400.status_code == 400


def test_feature2_baseline_profiles_and_snooze_policy(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    import backend.config as cfg
    from backend.services import mfa_policy, ransomware_guard, security_advisor, security_policy

    monkeypatch.setattr(cfg, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(security_advisor, "is_using_default_password", lambda: False)
    monkeypatch.setattr(security_advisor, "reachable_from_outside", lambda now=None: False)
    monkeypatch.setattr(security_advisor, "exposed_ai_runtimes", lambda: [])
    monkeypatch.setattr(
        "backend.users_db.list_users",
        lambda: [{"id": "u1", "username": "admin", "role_id": "superadmin", "status": "active", "mfa_enabled": True}],
    )
    monkeypatch.setattr(ransomware_guard, "get_guard", lambda: SimpleNamespace(status=lambda: {"enabled": False}))
    monkeypatch.setattr(mfa_policy, "required_roles", lambda: [])

    # Home baseline: LAN HTTP, default admin, redundancy cost 0; strict checks absent
    home = security_advisor.evaluate_security_posture(None)
    assert home["baseline"] == "home"
    home_by_id = {c["id"]: c for c in home["checks"]}
    assert home_by_id["https_transport"]["penalty"] == 0
    assert home_by_id["sec_default_admin"]["penalty"] == 0
    assert home_by_id["sec_superadmin_redundancy"]["penalty"] == 0
    assert "ransomware_guard_off" not in home_by_id

    # Switch to strict via API
    logged: list[tuple[str, str]] = []
    monkeypatch.setattr(
        security_hub.users_db,
        "log_security_event",
        lambda ev, st, **_kw: logged.append((ev, st)),
    )
    client = _make_client(_principal("system:config"))
    r = client.put("/api/security-hub/policy", json={"baseline": "strict"})
    assert r.status_code == 200
    assert r.json()["baseline"] == "strict"

    strict = security_advisor.evaluate_security_posture(None)
    assert strict["baseline"] == "strict"
    s_by_id = {c["id"]: c for c in strict["checks"]}
    assert s_by_id["https_transport"]["penalty"] == 15
    assert s_by_id["sec_default_admin"]["penalty"] == 10
    assert s_by_id["sec_superadmin_redundancy"]["penalty"] == 5
    assert s_by_id["ransomware_guard_off"]["penalty"] == 15
    assert s_by_id["mfa_policy_unrequired"]["penalty"] == 10
    assert s_by_id["mfa_policy_unrequired"]["fix"] == "mfa_policy_admins"

    # Snoozing default_password is always refused with HTTP 400
    r_bad = client.post("/api/security-hub/checks/default_password/snooze", json={"days": 7, "reason": "later"})
    assert r_bad.status_code == 400

    # Snooze ransomware_guard_off: zeroes penalty & decrements issues
    before_issues = len(strict["issues"])
    before_score = strict["score"]
    r_sn = client.post(
        "/api/security-hub/checks/ransomware_guard_off/snooze",
        json={"days": 30, "reason": "Using ZFS replication"},
    )
    assert r_sn.status_code == 200
    after = security_advisor.evaluate_security_posture(None)
    a_by_id = {c["id"]: c for c in after["checks"]}
    assert a_by_id["ransomware_guard_off"]["suppressed"] is True
    assert a_by_id["ransomware_guard_off"]["penalty"] == 0
    assert after["suppressed_count"] == 1
    assert len(after["issues"]) == before_issues - 1
    assert after["score"] == min(100, before_score + 15)

    # Expired suppression is pruned automatically
    pruned = security_policy.load_policy(now=time.time() + 40 * 86400)
    assert "ransomware_guard_off" not in pruned["suppressions"]

    # Unsnooze via API
    r_un = client.delete("/api/security-hub/checks/ransomware_guard_off/snooze")
    assert r_un.status_code == 200
    assert r_un.json()["removed"] is True
    assert any(ev == "security.policy.updated" for ev, _ in logged)
    assert any(ev == "security.check.snoozed" for ev, _ in logged)
    assert any(ev == "security.check.unsnoozed" for ev, _ in logged)


def test_feature3_history_ring_buffer_schedule_and_degraded_alert(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    import backend.config as cfg
    from backend.services import security_alerts, security_policy, security_posture_history

    monkeypatch.setattr(cfg, "DATA_DIR", str(tmp_path))
    assert "security.posture.degraded" in security_alerts.ALERT_EVENTS

    # Same-day unchanged snapshot deduplicates unless force=True
    t0 = 1734400000.0
    security_posture_history.record_snapshot(
        score=92, grade="A", status="ok", attention_count=0, issues_count=0, force=False, now=t0
    )
    security_posture_history.record_snapshot(
        score=92, grade="A", status="ok", attention_count=0, issues_count=0, force=False, now=t0 + 60
    )
    assert len(security_posture_history.load_history(90)) == 1
    security_posture_history.record_snapshot(
        score=92, grade="A", status="ok", attention_count=0, issues_count=0, force=True, now=t0 + 120
    )
    assert len(security_posture_history.load_history(90)) == 2

    # Ring buffer caps at 90 entries
    for i in range(95):
        security_posture_history.record_snapshot(
            score=50 + (i % 40), grade="C", status="warn", attention_count=1, issues_count=1, force=True, now=t0 + i
        )
    assert len(security_posture_history.load_history(90)) == 90

    # Scheduled check emits security.posture.degraded when score drops
    degraded_events: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "backend.users_db.log_security_event",
        lambda ev, st, **kw: degraded_events.append({"ev": ev, "st": st, **kw}),
    )
    security_policy.update_schedule(enabled=True, interval_hours=6, notify_on_drop=True)
    security_policy.record_schedule_run(95, ran_at=t0)
    monkeypatch.setattr(
        "backend.services.security_advisor.evaluate_security_posture",
        lambda _req=None: {
            "score": 70,
            "grade": "C",
            "status": "warning",
            "baseline": "home",
            "issues": [{"id": "x", "severity": "high"}],
        },
    )
    # Not due yet
    assert security_posture_history.run_scheduled_check_once(now=t0 + 3600) is None
    # Due after 6h -> records and emits degraded event
    snap = security_posture_history.run_scheduled_check_once(now=t0 + 6 * 3600 + 10)
    assert snap is not None
    assert snap["score"] == 70
    assert any(e["ev"] == "security.posture.degraded" for e in degraded_events)

    # Daemon exits immediately in test mode
    security_posture_history.posture_schedule_daemon()
    # And runs one iteration cleanly when test_mode is False and stop_event stops it
    monkeypatch.setattr(security_posture_history, "test_mode", lambda: False)
    stop_ev = threading.Event()
    calls: list[int] = []

    def _fake_beat(_name: str) -> None:
        calls.append(1)
        stop_ev.set()

    monkeypatch.setattr("backend.services.supervisor.beat", _fake_beat)
    security_posture_history.posture_schedule_daemon(stop_event=stop_ev)
    assert len(calls) == 1

    # API routes: POST /scan and PUT /schedule
    _stub_all_green(monkeypatch)
    monkeypatch.setattr(security_hub.users_db, "log_security_event", lambda *_a, **_kw: None)
    client = _make_client(_principal("system:config"))
    r_sched = client.put(
        "/api/security-hub/schedule", json={"enabled": True, "interval_hours": 12, "notify_on_drop": False}
    )
    assert r_sched.status_code == 200
    assert r_sched.json()["schedule"]["interval_hours"] == 12
    assert r_sched.json()["schedule"]["notify_on_drop"] is False

    r_scan = client.post("/api/security-hub/scan")
    assert r_scan.status_code == 200
    assert r_scan.json()["snapshot"]["trigger"] == "manual"
    assert len(r_scan.json()["overview"]["history"]) >= 1


def test_feature4_ip_policy_allowlist_and_ransomware_test_alert(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    import backend.config as cfg
    from backend import ip_block
    from backend.api import security as security_api

    monkeypatch.setattr(cfg, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ip_block, "STORE", str(tmp_path / "ip_blocks.json"))
    monkeypatch.setattr(ip_block, "POLICY_STORE", str(tmp_path / "ip_block_policy.json"))
    ip_block._reset_for_tests()
    import dataclasses

    monkeypatch.setattr(cfg, "SETTINGS", dataclasses.replace(cfg.SETTINGS, trusted_ips=("10.99.0.0/24",)))
    monkeypatch.setattr(ip_block, "_bridge", lambda _ip: False)
    monkeypatch.setattr(ip_block, "_relay", lambda _ip: False)

    app = FastAPI()
    app.include_router(security_api.router, prefix="/api")
    app.dependency_overrides[get_current_principal] = lambda: _principal("system:config")
    client = TestClient(app)

    # Policy GET/PUT + enforcement in record_auth_failure
    r = client.put(
        "/api/security/ip-block-policy",
        json={"auto_block_enabled": True, "fail_limit": 3, "fail_window_minutes": 10, "block_hours": 0.5},
    )
    assert r.status_code == 200
    assert r.json()["fail_limit"] == 3
    assert client.get("/api/security/ip-block-policy").json()["block_hours"] == 0.5

    assert ip_block.record_auth_failure("203.0.113.44") is False
    assert ip_block.record_auth_failure("203.0.113.44") is False
    assert ip_block.record_auth_failure("203.0.113.44") is True
    assert ip_block.is_blocked("203.0.113.44") is True

    # Auto-block disabled stops blocking
    client.put("/api/security/ip-block-policy", json={"auto_block_enabled": False})
    for _ in range(5):
        assert ip_block.record_auth_failure("203.0.113.45") is False

    # Allowlist rejects wildcards 0.0.0.0/0 and ::/0 with 400
    assert client.post("/api/security/ip-allowlist", json={"cidr": "0.0.0.0/0"}).status_code == 400
    assert client.post("/api/security/ip-allowlist", json={"cidr": "::/0"}).status_code == 400

    # Add CIDR allowlist entry, verify _trusted() protects it, and DELETE supports CIDR with slash
    r_add = client.post("/api/security/ip-allowlist", json={"cidr": "198.51.100.0/24", "note": "Office"})
    assert r_add.status_code == 200
    assert ip_block._trusted("198.51.100.77") is True
    assert ip_block.block("198.51.100.77", "test") is False

    entries = client.get("/api/security/ip-allowlist").json()["entries"]
    assert any(e["cidr"] == "10.99.0.0/24" and e["readonly"] is True for e in entries)
    assert any(e["cidr"] == "198.51.100.0/24" and e["readonly"] is False for e in entries)

    # Reloading from disk after cache reset exercises _normalize_policy & mtime cache
    ip_block._reset_for_tests()
    assert ip_block.get_policy()["fail_limit"] == 3
    assert any(e["cidr"] == "198.51.100.0/24" for e in ip_block.list_allowlist())

    # Cannot delete env-only entry; missing entry returns 404
    assert client.delete("/api/security/ip-allowlist/10.99.0.0/24").status_code == 400
    assert client.delete("/api/security/ip-allowlist/198.51.100.99/32").status_code == 404
    # Can delete user entry
    assert client.delete("/api/security/ip-allowlist/198.51.100.0/24").status_code == 200
    assert ip_block._trusted("198.51.100.77") is False

    # Ransomware test alert sends notification without freezing shares
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "backend.services.notifications.send_notification",
        lambda title, msg, **kw: sent.append({"title": title, "msg": msg, **kw}) or {"ok": True},
    )
    r_test = client.post("/api/security/ransomware/test-alert")
    assert r_test.status_code == 200
    assert r_test.json()["sent"] is True
    assert len(sent) == 1
    assert "no shares were frozen" in sent[0]["msg"].lower()


def test_feature5_active_sessions_masking_and_role_hierarchy(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    import hashlib

    from backend import users_db

    db_file = str(tmp_path / "users.db")
    monkeypatch.setattr(users_db, "USERS_DB_PATH", db_file)
    monkeypatch.setattr("backend.config.USERS_DB_PATH", db_file)
    users_db.init_users_db(db_file)

    super_u = users_db.create_user("owner1", "Owner One", "StrongPass!1234", role_id="superadmin", db_path=db_file)
    admin_u = users_db.create_user("mod1", "Mod One", "StrongPass!1234", role_id="admin", db_path=db_file)
    member_u = users_db.create_user("kid1", "Kid One", "StrongPass!1234", role_id="kid", db_path=db_file)

    tok_super = users_db.create_user_session(
        super_u["id"], "owner1", ip="192.168.1.2", user_agent="Chrome/120 Macintosh", db_path=db_file
    )
    tok_admin_1 = users_db.create_user_session(
        admin_u["id"], "mod1", ip="192.168.1.3", user_agent="Firefox/120 Linux", db_path=db_file
    )
    tok_admin_2 = users_db.create_user_session(
        admin_u["id"], "mod1", ip="192.168.1.4", user_agent="Safari/17 iPhone", db_path=db_file
    )
    tok_member = users_db.create_user_session(
        member_u["id"], "kid1", ip="192.168.1.5", user_agent="Chrome/120 Windows", db_path=db_file
    )

    id_super = hashlib.sha256(tok_super.encode()).hexdigest()[:12]
    id_admin_1 = hashlib.sha256(tok_admin_1.encode()).hexdigest()[:12]
    id_admin_2 = hashlib.sha256(tok_admin_2.encode()).hexdigest()[:12]
    id_member = hashlib.sha256(tok_member.encode()).hexdigest()[:12]

    # list_all_active_sessions NEVER exposes full session_id_hash or raw token
    active = users_db.list_all_active_sessions(limit=50, db_path=db_file)
    assert len(active) == 4
    for row in active:
        assert len(row["id"]) == 12
        assert "session_id_hash" not in row
        assert tok_super not in str(row)

    _stub_all_green(monkeypatch)
    monkeypatch.setattr(security_hub.users_db, "log_security_event", lambda *_a, **_kw: None)
    monkeypatch.setattr(security_hub, "extract_token", lambda _req: tok_admin_1)

    # API token with system:config ONLY and role_id='superadmin' MUST get 403 on session revocation
    p_narrow_token = AuthenticatedPrincipal(
        {
            "user_id": admin_u["id"],
            "username": "mod1",
            "role_id": "superadmin",
            "scopes": ["system:config"],
            "is_api_token": True,
        }
    )
    narrow_client = _make_client(p_narrow_token)
    assert narrow_client.delete(f"/api/security-hub/sessions/{id_super}").status_code == 403
    assert narrow_client.delete(f"/api/security-hub/sessions/{id_member}").status_code == 403
    assert narrow_client.delete(f"/api/security-hub/sessions/{id_admin_2}").status_code == 403

    p_admin = AuthenticatedPrincipal(
        {
            "user_id": admin_u["id"],
            "username": "mod1",
            "role_id": "admin",
            "scopes": ["system:config", "users:write", "shares:*", "system:view", "ai:knowledge:read"],
        }
    )
    client = _make_client(p_admin)

    # Summary enriches device, is_current, can_revoke
    sess_list = client.get("/api/security-hub/summary").json()["network"]["active_sessions"]
    by_id = {s["id"]: s for s in sess_list}
    assert by_id[id_admin_1]["is_current"] is True
    assert by_id[id_admin_1]["can_revoke"] is False
    assert by_id[id_super]["can_revoke"] is False
    assert by_id[id_member]["can_revoke"] is True
    assert by_id[id_member]["device"] == "Chrome on Windows"

    # Refuses invalid session id (400) & current session (400)
    assert client.delete("/api/security-hub/sessions/not-hex").status_code == 400
    assert client.delete(f"/api/security-hub/sessions/{id_admin_1}").status_code == 400
    # Refuses revoking superadmin as admin (403)
    assert client.delete(f"/api/security-hub/sessions/{id_super}").status_code == 403
    # Allows revoking member session (200)
    assert client.delete(f"/api/security-hub/sessions/{id_member}").status_code == 200
    assert users_db.find_session_by_prefix(id_member, db_path=db_file) is None

    # Revoke other sessions for self (interactive person session)
    assert client.post("/api/security-hub/sessions/revoke-others").status_code == 200
    assert users_db.find_session_by_prefix(id_admin_2, db_path=db_file) is None
    assert users_db.find_session_by_prefix(id_admin_1, db_path=db_file) is not None

    # API token is refused on revoke-others (403)
    p_tok = AuthenticatedPrincipal(
        {
            "user_id": admin_u["id"],
            "username": "mod1",
            "role_id": "admin",
            "scopes": ["system:config"],
            "is_api_token": True,
        }
    )
    assert _make_client(p_tok).post("/api/security-hub/sessions/revoke-others").status_code == 403


def test_feature6_share_safe_report_export_json_and_markdown(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    import backend.config as cfg

    monkeypatch.setattr(cfg, "DATA_DIR", str(tmp_path))
    _stub_all_green(monkeypatch)
    monkeypatch.setattr(security_hub.user_spaces, "homes_root", lambda: "/mnt/homes")
    monkeypatch.setattr(
        security_hub.users_db,
        "query_security_audit_logs",
        lambda _limit=80: [
            {
                "id": 1,
                "event_type": "auth.lockout",
                "status": "blocked",
                "actor_username": "alice",
                "actor_ip": "203.0.113.5",
                "timestamp": time.time(),
                "details": {"path": "/mnt/homes/alice/private/tax.pdf", "session_id_hash": "deadbeef" * 8},
            }
        ],
    )
    logged: list[str] = []
    monkeypatch.setattr(security_hub.users_db, "log_security_event", lambda ev, *_a, **_kw: logged.append(ev))

    client = _make_client(_principal("system:config"))
    assert client.get("/api/security-hub/report?format=xml").status_code == 400

    r_json = client.get("/api/security-hub/report?format=json")
    assert r_json.status_code == 200
    assert r_json.headers["cache-control"] == "no-store"
    assert r_json.headers["x-content-type-options"] == "nosniff"
    assert "kiboto-security-report-" in r_json.headers["content-disposition"]
    body = r_json.json()
    assert body["schema"] == "kiboto.security_report.v1"
    raw_text = r_json.text
    assert "tax.pdf" not in raw_text
    assert "deadbeef" not in raw_text

    r_md = client.get("/api/security-hub/report?format=md")
    assert r_md.status_code == 200
    assert r_md.headers["cache-control"] == "no-store"
    assert r_md.headers["x-content-type-options"] == "nosniff"
    assert "# Kiboto Security Audit Report" in r_md.text
    assert logged.count("security.report.exported") == 2


def test_review_regressions_policy_cap_unsnooze_validation_and_label_masking(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    import backend.config as cfg
    from backend.services import security_policy

    monkeypatch.setattr(cfg, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(security_policy, "MAX_SUPPRESSIONS", 2)
    logged: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        security_hub.users_db,
        "log_security_event",
        lambda ev, _st, **kw: logged.append((ev, kw)),
    )

    client = _make_client(_principal("system:config"))
    assert client.post("/api/security-hub/checks/check_one/snooze", json={"days": 7}).status_code == 200
    assert client.post("/api/security-hub/checks/check_two/snooze", json={"days": 7}).status_code == 200
    # 3rd distinct suppression hits cap -> HTTP 400 with static detail
    r_cap = client.post("/api/security-hub/checks/check_three/snooze", json={"days": 7})
    assert r_cap.status_code == 400
    assert "limit" in r_cap.json()["detail"].lower()

    # Invalid check_id on DELETE returns 400 and does NOT write to audit log
    logged.clear()
    r_inv = client.delete("/api/security-hub/checks/bad!id%20name/snooze")
    assert r_inv.status_code == 400
    assert logged == []

    # Share-safe report masks home paths inside ransomware event labels too
    _stub_all_green(monkeypatch)
    monkeypatch.setattr(security_hub.user_spaces, "homes_root", lambda: "/mnt/homes")
    monkeypatch.setattr(
        security_hub,
        "_collect_guard_state_events",
        lambda: [
            {
                "id": "state-1",
                "event_type": "guard_frozen",
                "status": "critical",
                "actor_username": "",
                "actor_ip": "",
                "timestamp": time.time(),
                "label": "Canary touched at /mnt/homes/alice/secret-diary.docx",
                "level": "critical",
                "details": {},
            }
        ],
    )
    r_rep = client.get("/api/security-hub/report?format=json")
    assert r_rep.status_code == 200
    assert "secret-diary.docx" not in r_rep.text


def test_forget_first_time_password_invalidates_default_password_cache(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """Fresh-install password change must clear the 30s initial-admin-password cache immediately."""
    from backend import config, first_run, users_db

    pw_file = tmp_path / "initial-admin-password"
    pw_file.write_text("ABCD-EFGH-IJKL\n", encoding="utf-8")
    monkeypatch.setattr(config, "initial_password_file", lambda: str(pw_file))
    monkeypatch.setattr(config, "STORED_PASSWORD_HASH", "not-admin-hash")
    monkeypatch.setattr(config, "verify_password", lambda _pw, _h: False)
    monkeypatch.setattr(first_run, "clear", lambda: None)
    config.clear_default_password_cache()

    # Background startup checks (e.g. SecurityPostureSchedule) prime the 30s cache before first login.
    assert config.is_using_default_password() is True

    # Changing the first-time password deletes the file and must clear the cache at once.
    users_db._forget_first_time_password()
    assert not pw_file.exists()
    assert config.is_using_default_password() is False
    # Idempotent when file is already absent
    users_db._forget_first_time_password()
    assert config.is_using_default_password() is False


def test_superadmin_redundancy_action_url_and_home_vs_strict_attention_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """Home baseline info redundancy check must not inflate attention_count and must route to #action:open-people."""
    import backend.config as cfg
    from backend.services import (
        app_scan,
        mfa_policy,
        ransomware_guard,
        safe_defaults_advisor,
        security_advisor,
    )

    real_eval = security_advisor.evaluate_security_posture
    _stub_all_green(monkeypatch)
    monkeypatch.setattr(cfg, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(security_hub.security_advisor, "evaluate_security_posture", real_eval)
    monkeypatch.setattr("backend.auth.request_is_https", lambda _req: True)
    monkeypatch.setattr(security_advisor, "is_using_default_password", lambda: False)
    monkeypatch.setattr(security_advisor, "reachable_from_outside", lambda now=None: False)
    monkeypatch.setattr(security_advisor, "exposed_ai_runtimes", lambda: [])
    monkeypatch.setattr(security_advisor, "_check_guest_shares", lambda checks, issues: None)
    monkeypatch.setattr(security_advisor, "_check_stale_tokens", lambda checks, issues, now, *, strict=False: None)
    monkeypatch.setattr(security_advisor, "_check_app_weaknesses", lambda checks, issues: None)
    monkeypatch.setattr(app_scan, "config", lambda: {"on": False})
    monkeypatch.setattr(safe_defaults_advisor, "findings", lambda: [])
    from contextlib import contextmanager

    @contextmanager
    def _fake_db_session():
        class _Cur:
            def fetchall(self):
                return [{"id": "u1", "username": "alice", "mfa_enabled": 0}]

        class _Conn:
            def execute(self, *_a, **_kw):
                return _Cur()

        yield _Conn()

    monkeypatch.setattr(security_advisor, "users_db_session", _fake_db_session)
    monkeypatch.setattr("backend.services.passkeys.users_with_passkeys", lambda: set())
    monkeypatch.setattr(
        "backend.users_db.list_users",
        lambda: [{"id": "u1", "username": "alice", "role_id": "superadmin", "status": "active", "mfa_enabled": False}],
    )
    monkeypatch.setattr(
        ransomware_guard, "get_guard", lambda: SimpleNamespace(status=lambda: {"enabled": True, "frozen": False})
    )
    monkeypatch.setattr(mfa_policy, "required_roles", lambda: ["superadmin"])
    monkeypatch.setattr(security_hub.users_db, "log_security_event", lambda *_a, **_kw: None)

    client = _make_client(_principal("system:config"))

    # Home baseline (over HTTPS): only admin_mfa is actionable; sec_superadmin_redundancy is info / penalty 0
    home_res = client.get("/api/security-hub/summary", headers={"x-forwarded-proto": "https"})
    assert home_res.status_code == 200
    home_body = home_res.json()
    assert home_body["overview"]["advisor"]["baseline"] == "home"
    assert home_body["posture"]["attention_count"] == 1
    home_checks = {c["id"]: c for c in home_body["overview"]["advisor"]["checks"]}
    assert home_checks["admin_mfa"]["passed"] is False
    assert home_checks["admin_mfa"]["action_url"] == "#action:open-users-mfa"
    assert home_checks["sec_superadmin_redundancy"]["passed"] is False
    assert home_checks["sec_superadmin_redundancy"]["severity"] == "info"
    assert home_checks["sec_superadmin_redundancy"]["penalty"] == 0
    assert home_checks["sec_superadmin_redundancy"]["action_url"] == "#action:open-people"
    assert [i["id"] for i in home_body["overview"]["advisor"]["issues"]] == ["sec-issue-admin-mfa"]

    # Strict baseline: sec_superadmin_redundancy becomes low / penalty 5 and enters issues with #action:open-people
    pol = client.put("/api/security-hub/policy", json={"baseline": "strict"})
    assert pol.status_code == 200
    strict_res = client.get("/api/security-hub/summary", headers={"x-forwarded-proto": "https"})
    assert strict_res.status_code == 200
    strict_body = strict_res.json()
    assert strict_body["overview"]["advisor"]["baseline"] == "strict"
    assert strict_body["posture"]["attention_count"] == 2
    strict_checks = {c["id"]: c for c in strict_body["overview"]["advisor"]["checks"]}
    assert strict_checks["sec_superadmin_redundancy"]["severity"] == "low"
    assert strict_checks["sec_superadmin_redundancy"]["penalty"] == 5
    assert strict_checks["sec_superadmin_redundancy"]["action_url"] == "#action:open-people"
    strict_issues = {i["id"]: i for i in strict_body["overview"]["advisor"]["issues"]}
    assert set(strict_issues) == {"sec-issue-admin-mfa", "sec-issue-superadmin-redundancy"}
    assert strict_issues["sec-issue-admin-mfa"]["action_url"] == "#action:open-users-mfa"
    assert strict_issues["sec-issue-superadmin-redundancy"]["action_url"] == "#action:open-people"


def test_posture_parity_badge_summary_and_scheduled_history(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    import backend.config as cfg
    from backend.services import security_policy, security_posture_history

    monkeypatch.setattr(cfg, "DATA_DIR", str(tmp_path))
    _stub_all_green(monkeypatch)
    # 3 quarantined files -> 1 attention item (while quarantine_count stays 3)
    # plus restart_needed (1) + active firewall trial (1) = 3 total attention items
    q_files = [
        {
            "id": "q1",
            "name": "a.exe",
            "path": "/a",
            "threat": "EICAR",
            "kind": "upload_link",
            "who": "guest",
            "at": 1.0,
        },
        {"id": "q2", "name": "b.exe", "path": "/b", "threat": "EICAR", "kind": "inbox", "who": "sam", "at": 2.0},
        {"id": "q3", "name": "c.exe", "path": "/c", "threat": "EICAR", "kind": "upload", "who": "alex", "at": 3.0},
    ]
    monkeypatch.setattr(security_hub.malware_scan, "quarantined", lambda: q_files)
    monkeypatch.setattr(
        security_hub.malware_scan,
        "status",
        lambda: {"enabled": True, "running": True, "ready": True, "quarantine": q_files},
    )
    monkeypatch.setattr(security_hub.security_updates, "restart_needs", lambda: ["linux-image"])
    monkeypatch.setattr(security_hub.firewall, "trial", lambda: {"until": time.time() + 120})

    client = _make_client(_principal("system:config"))
    badge = client.get("/api/security-hub/badge").json()
    summary = client.get("/api/security-hub/summary").json()

    assert badge["quarantine_count"] == 3
    assert badge["attention_count"] == 3
    assert summary["posture"]["attention_count"] == badge["attention_count"]
    assert summary["posture"]["status"] == badge["status"] == "attention"

    # Scheduled history check computes the exact same total attention_count
    security_policy.update_schedule(enabled=True, interval_hours=6, notify_on_drop=False)
    snap = security_posture_history.run_scheduled_check_once(now=1734400000.0)
    assert snap is not None
    assert snap["attention_count"] == 3
    assert snap["status"] == "attention"


def test_host_security_hw_honors_host_proc_and_host_sys(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    import backend.config as cfg
    from backend.services import host_security_hw

    fake_proc = tmp_path / "host_proc"
    fake_sys = tmp_path / "host_sys"
    (fake_proc / "sys/kernel/random").mkdir(parents=True)
    (fake_proc / "cpuinfo").write_text("flags\t: fpu aes sha_ni avx2\n", encoding="utf-8")
    (fake_proc / "sys/kernel/random/entropy_avail").write_text("256\n", encoding="utf-8")
    (fake_proc / "sys/kernel/random/poolsize").write_text("256\n", encoding="utf-8")
    (fake_sys / "class/tpm/tpm0").mkdir(parents=True)
    (fake_sys / "class/tpm/tpm0/tpm_version_major").write_text("2\n", encoding="utf-8")
    (fake_sys / "firmware/efi/efivars").mkdir(parents=True)
    (fake_sys / "firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c").write_bytes(
        b"\x06\x00\x00\x00\x01"
    )
    monkeypatch.setattr(cfg, "HOST_PROC", str(fake_proc))
    monkeypatch.setattr(cfg, "HOST_SYS", str(fake_sys))

    hw = host_security_hw.collect()
    assert hw["tpm_present"] is True
    assert hw["tpm_version"] == "2.0"
    assert hw["secure_boot"] == "enabled"
    assert hw["aes_ni"] is True
    assert hw["entropy_bits"] == 256


def test_ransomware_audit_persistence_and_dedup(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from backend.api import security as sec_api
    from backend.services import ransomware_guard

    logged: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "backend.users_db.log_security_event",
        lambda ev, st, **kw: logged.append({"event_type": ev, "status": st, **kw}),
    )
    monkeypatch.setattr(ransomware_guard, "_apply_share_freeze", lambda _on: None)
    monkeypatch.setattr(ransomware_guard, "_snapshot_pools", lambda: [])
    monkeypatch.setattr("backend.services.restore_pins.record_freeze", lambda _ts: None)
    monkeypatch.setattr("backend.services.restore_pins.record_release", lambda: None)

    guard = ransomware_guard.RansomwareGuard(state_file=str(tmp_path / "rg.json"))
    guard._lockdown("canary modified", {"user": "mallory", "ip": "192.0.2.5", "example": "/share/x"})
    assert any(e["event_type"] == "ransomware.frozen" and e["status"] == "critical" for e in logged)

    monkeypatch.setattr(sec_api, "get_guard", lambda: guard)
    app = FastAPI()
    app.include_router(sec_api.router, prefix="/api")
    app.dependency_overrides[get_current_principal] = lambda: _principal("system:config")
    client = TestClient(app)

    r_put = client.put("/api/security/ransomware", json={"enabled": True, "rename_delete_limit": 200})
    assert r_put.status_code == 200
    assert any(e["event_type"] == "ransomware.settings.updated" for e in logged)

    r_un = client.post("/api/security/ransomware/unfreeze")
    assert r_un.status_code == 200
    assert any(e["event_type"] == "ransomware.unfrozen" for e in logged)

    # _partition_events deduplicates matching in-memory guard_state_events within 5s of persisted DB row
    now = time.time()
    db_rows = [
        {
            "id": 10,
            "event_type": "ransomware.frozen",
            "status": "critical",
            "actor_username": "mallory",
            "actor_ip": "192.0.2.5",
            "timestamp": now,
            "details": {"reason": "canary modified"},
        },
        {
            "id": 11,
            "event_type": "ransomware.settings.updated",
            "status": "success",
            "actor_username": "admin",
            "actor_ip": "",
            "timestamp": now - 10,
            "details": {"enabled": True},
        },
    ]
    mem_rows = [
        {"id": "state-1", "event_type": "guard_frozen", "status": "critical", "timestamp": now + 1.0, "label": "dup"}
    ]
    _, rg_events, _ = security_hub._partition_events(db_rows, mem_rows)
    assert [e["event_type"] for e in rg_events] == ["ransomware.frozen", "ransomware.settings.updated"]
    assert "canary modified" in rg_events[0]["label"]


def test_an_unsaved_security_policy_uses_defaults_without_a_warning(tmp_path, monkeypatch):
    from backend import config
    from backend.services import security_policy as policy

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    events = []
    monkeypatch.setattr(policy, "ignored", events.append)
    assert policy.get_baseline() == "home"
    assert events == []
    path = tmp_path / "security_policy.json"
    assert not path.exists()
    path.write_text("not json")
    assert policy.get_baseline() == "home"
    path.unlink()
    path.symlink_to(tmp_path / "missing")
    assert policy.get_baseline() == "home"
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "absent"))
    assert policy.get_baseline() == "home"

    def denied(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr(policy, "open", denied, raising=False)
    assert policy.get_baseline() == "home"
    assert events == ["backend.services.security_policy._read_raw"] * 4
