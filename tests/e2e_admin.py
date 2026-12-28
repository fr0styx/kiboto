"""The browser tests' admin on a fresh test server (used by tests/conftest.py).

A fresh server asks every admin for a new password before any change (SEC-13), and since 7 Dec the
own-password dialog also opens again after a page reload, where it covers whatever a test checks. So
before each browser-test module the admin sets the same password once; after the first module this
does nothing. Which module runs first depends on how CI splits the suite, so no module may rely on
another having done it.
"""

import json
import os
import urllib.request

import pytest

BASE = os.environ.get("KIBOTO_E2E_BASE", "http://127.0.0.1:8082")
PASSWORD = os.environ.get("KIBOTO_E2E_PASSWORD") or os.environ.get("WEB_PASSWORD", "admin")


def _call(path, body, token=None, key=""):
    headers = {"Content-Type": "application/json", "Origin": BASE}
    if token:
        headers["Authorization"] = f"Bearer {token}"
        headers["X-Kiboto-Page"] = key  # a session token's changes need its page key (ADR 0025)
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read() or b"{}")


def fill_sign_in(page, password, username="admin"):
    """Types the name and password into the sign-in form until both fields hold them. The form can still
    swap (quick sign-in -> full form) while it is filled, and the text then lands in the wrong field:
    the name read "admin" followed by the password (CI, 30 Nov and 27 Dec 2026)."""
    for _ in range(5):
        if page.is_visible("#login-username"):
            page.fill("#login-username", username)
        page.fill("#login-password", password)
        page.wait_for_timeout(150)
        if page.evaluate(
            """([user, pw]) => {
                const name = document.querySelector('#login-username');
                const named = !name || !name.offsetParent || name.value === user;
                return named && document.querySelector('#login-password')?.value === pw;
            }""",
            [username, password],
        ):
            return


def admin_chooses_same_password():
    """Clears the admin's "choose a new password" step by setting the same password. Does nothing when
    no test server answers (the module's own skip says so)."""
    from tests.test_e2e_integration import is_server_reachable

    if not is_server_reachable(BASE):
        return
    try:
        login = _call("/api/auth/login", {"username": "admin", "password": PASSWORD})
    except Exception as e:
        pytest.fail(f"the admin can't sign in: {e}")
    if login.get("must_change_password"):
        uid = login["user"]["id"]
        body = {"new_password": PASSWORD, "current_password": PASSWORD}
        _call(f"/api/users/{uid}/password", body, login.get("token"), login.get("page_key") or "")
