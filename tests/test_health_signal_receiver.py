"""Tests for tools/health-signal-receiver: Cloudflare Access RS256 JWT verification and admin endpoints."""

from __future__ import annotations

import base64
import importlib.util
import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

RECEIVER_PATH = Path(__file__).resolve().parents[1] / "tools" / "health-signal-receiver" / "receiver.py"


def _load_receiver():
    spec = importlib.util.spec_from_file_location("kiboto_health_receiver", RECEIVER_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _make_rsa_jwks_and_signer(tmp_path: Path):
    pem = tmp_path / "test_rsa.pem"
    subprocess.run(["openssl", "genrsa", "-out", str(pem), "2048"], check=True, capture_output=True)
    txt = subprocess.check_output(["openssl", "rsa", "-in", str(pem), "-text", "-noout"], text=True)
    mod_lines: list[str] = []
    in_mod = False
    for line in txt.splitlines():
        if line.startswith("modulus:"):
            in_mod = True
            continue
        if in_mod:
            if line.startswith(" "):
                mod_lines.append(line.strip())
            else:
                break
    n_bytes = bytes.fromhex("".join(mod_lines).replace(":", "")).lstrip(b"\x00")
    e_bytes = (65537).to_bytes(3, "big")
    jwks_path = tmp_path / "cf-access-jwks.json"
    jwks_path.write_text(
        json.dumps({"keys": [{"kty": "RSA", "kid": "k1", "n": _b64u(n_bytes), "e": _b64u(e_bytes)}]}),
        encoding="utf-8",
    )

    def sign(header_obj: dict, payload_obj: dict) -> str:
        h = _b64u(json.dumps(header_obj, separators=(",", ":")).encode())
        p = _b64u(json.dumps(payload_obj, separators=(",", ":")).encode())
        signing_input = f"{h}.{p}".encode("ascii")
        sig = subprocess.check_output(["openssl", "dgst", "-sha256", "-sign", str(pem)], input=signing_input)
        return f"{h}.{p}.{_b64u(sig)}"

    return jwks_path, sign


def test_cf_access_verifier_validates_rs256_and_claims(tmp_path: Path):
    rec = _load_receiver()
    jwks_path, sign = _make_rsa_jwks_and_signer(tmp_path)
    verifier = rec.CfAccessVerifier(
        issuer="https://example.cloudflareaccess.com",
        audiences=("aud-abc",),
        jwks_path=str(jwks_path),
        required=True,
    )
    now = time.time()
    good = sign(
        {"alg": "RS256", "kid": "k1", "typ": "JWT"},
        {
            "iss": "https://example.cloudflareaccess.com",
            "aud": ["aud-abc"],
            "exp": now + 300,
            "email": "admin@example.com",
        },
    )
    ok, err, claims = verifier.verify_token(good, now=now)
    assert ok is True
    assert err == ""
    assert claims["email"] == "admin@example.com"

    # Tampered payload must fail signature check
    h, _, s = good.split(".")
    tampered_p = _b64u(
        json.dumps(
            {"iss": "https://example.cloudflareaccess.com", "aud": ["aud-abc"], "exp": now + 300, "email": "x@y"}
        ).encode()
    )
    ok, err, _ = verifier.verify_token(f"{h}.{tampered_p}.{s}", now=now)
    assert ok is False and "signature" in err.lower()

    # Wrong algorithm, audience, issuer, expiry, unknown kid all fail closed
    for bad_token, expected in [
        (
            sign(
                {"alg": "none", "kid": "k1"},
                {"iss": "https://example.cloudflareaccess.com", "aud": ["aud-abc"], "exp": now + 300},
            ),
            "algorithm",
        ),
        (
            sign(
                {"alg": "RS256", "kid": "other"},
                {"iss": "https://example.cloudflareaccess.com", "aud": ["aud-abc"], "exp": now + 300},
            ),
            "signing key",
        ),
        (
            sign(
                {"alg": "RS256", "kid": "k1"},
                {"iss": "https://wrong.cloudflareaccess.com", "aud": ["aud-abc"], "exp": now + 300},
            ),
            "issuer",
        ),
        (
            sign(
                {"alg": "RS256", "kid": "k1"},
                {"iss": "https://example.cloudflareaccess.com", "aud": ["other-aud"], "exp": now + 300},
            ),
            "audience",
        ),
        (
            sign(
                {"alg": "RS256", "kid": "k1"},
                {"iss": "https://example.cloudflareaccess.com", "aud": ["aud-abc"], "exp": now - 120},
            ),
            "expired",
        ),
    ]:
        ok, err, _ = verifier.verify_token(bad_token, now=now)
        assert ok is False and expected in err.lower(), (bad_token, err)


def test_admin_handler_enforces_cf_access_and_serves_strict_csp_assets(tmp_path: Path):
    rec = _load_receiver()
    jwks_path, sign = _make_rsa_jwks_and_signer(tmp_path)
    store = rec.Store(str(tmp_path / "reports.db"))
    verifier = rec.CfAccessVerifier(
        issuer="https://example.cloudflareaccess.com",
        audiences=("aud-abc",),
        jwks_path=str(jwks_path),
        required=True,
    )
    handler_cls = type("TestAdmin", (rec.AdminHandler,), {"store": store, "verifier": verifier})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # Unauthenticated request fails closed with 401
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/summary", timeout=5)
        assert exc.value.code == 401

        # Authenticated request with valid CF-Access JWT returns 200 and strict CSP
        now = time.time()
        tok = sign(
            {"alg": "RS256", "kid": "k1"},
            {
                "iss": "https://example.cloudflareaccess.com",
                "aud": ["aud-abc"],
                "exp": now + 300,
                "email": "admin@example.com",
            },
        )
        req = urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"Cf-Access-Jwt-Assertion": tok})
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 200
            csp = resp.headers.get("Content-Security-Policy", "")
            assert "script-src 'self'" in csp
            assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
            body = resp.read().decode("utf-8")
            assert "/stats.css" in body and "/stats.js" in body

        for asset in ("/stats.css", "/stats.js", "/site.css", "/theme.js"):
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{asset}", headers={"Cookie": f"CF_Authorization={tok}"}
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                assert resp.status == 200

        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/summary", headers={"Cf-Access-Jwt-Assertion": tok})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data["access"] == {"protected": True, "email": "admin@example.com"}
    finally:
        srv.shutdown()
        srv.server_close()


def test_receiver_accepts_client_schema2_report_with_usage_details(tmp_path: Path, monkeypatch):
    import datetime as dt

    from backend.services import health_signal as hs
    from backend.state import Z_STATE

    rec = _load_receiver()
    monkeypatch.setattr(
        Z_STATE,
        "cached_stats",
        {
            "disks": [{"dev": "sda"}, {"dev": "sdb"}],
            "mem": {"total_gb": 16},
            "gpu": {"present": True, "vendor": "Intel Corporation"},
            "hardware": {"has_lcd": True, "has_mcu": False},
            "docker": [],
            "npu": {"present": True},
        },
    )
    payload = hs.report("a" * 32, {"details": True, "first_seen": 1000.0}, now=1000.0 + 10 * 86400)
    row, err = rec.validate(payload)
    assert err is None and row is not None
    assert row["details"] != ""

    store = rec.Store(str(tmp_path / "reports.db"))
    today = dt.date(2026, 12, 24)
    assert store.add(row, today, 1_798_000_000.0) is True
    summary = store.summary(today, channel="all")
    assert summary["this_week"]["details_installs"] == 1
    assert summary["this_week"]["details"]["ram"] == {"8-16": 1}
    assert summary["this_week"]["details"]["gpu"] == {"intel": 1}

    # Unknown top-level fields and bool schema are rejected
    bad_row, bad_err = rec.validate({**payload, "unexpected_key": "nope"})
    assert bad_row is None and bad_err and "unknown field" in bad_err
    bool_row, bool_err = rec.validate({**payload, "schema": True})
    assert bool_row is None and bool_err == "unknown schema"
