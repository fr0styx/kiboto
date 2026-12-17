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

    assert data["posture"]["status"] == "ok"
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
