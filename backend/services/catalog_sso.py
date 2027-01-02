"""The catalog's `sso` blocks: how each built-in app signs people in with Kiboto (sso-3).

catalog_templates attaches each block to its entry as "sso"; app_sso describes the keys and checks
them, sso_apps puts them to work. Every setting here was read in the app's own source or docs on the
date in `verified`, and is tried on a real install before the app's row in docs/OS_QUALIFICATION.md
(Q106) leaves Preview. Each block keeps the app's own administrator sign-in, turns linking by e-mail
or user name off where the app has such a setting, and keys accounts by `sub` where it can.
"""

from __future__ import annotations

from typing import Any

VERIFIED = "2026-12-21"
_ID = "{{sso:client_id}}"
_SECRET = "{{sso:client_secret}}"
_STEP_ENV = {"KB_ID": _ID, "KB_SECRET": _SECRET, "KB_DISCOVERY": "{{sso:discovery}}"}  # gitleaks:allow (names)


def _forge(tool: str, prefix: str, ssh_port: str) -> dict[str, Any]:
    """Gitea and Forgejo: an OAuth2 source made with the app's own admin command, run as git."""
    find = (
        f"sources=$({tool} admin auth list) || exit 1; "
        'id=$(printf "%s\\n" "$sources" | awk \'$1 ~ /^[0-9]+$/ && $2 == "kiboto" {print $1; exit}\'); '
    )
    oauth = (
        '--name kiboto --provider openidConnect --key "$KB_ID" --secret "$KB_SECRET" '
        '--auto-discover-url "$KB_DISCOVERY" --scopes openid --scopes profile --scopes email --scopes groups '
        "--group-claim-name groups --admin-group kiboto-admins --restricted-group kiboto-kids --skip-local-2fa"
    )
    add = (
        f'{find}if [ -n "$id" ]; then {tool} admin auth update-oauth --id "$id" {oauth}; '
        f"else {tool} admin auth add-oauth {oauth}; fi"
    )
    admin = (
        f"{tool} admin user list --admin | grep -qw kiboto-admin || {tool} admin user create --admin "
        '--username kiboto-admin --email admin@kiboto.home.arpa --password "$KB_PASSWORD" --must-change-password=false'
    )
    remove = f'{find}[ -z "$id" ] || {tool} admin auth delete --id "$id"'
    return {
        "configure": "after_start",
        # A container swap cannot roll back auth changes in a reused database.
        "disconnect_before_replace": True,
        "redirects": ["{base}/user/oauth2/kiboto/callback"],
        "post_logout": ["{base}/"],
        "env": {
            f"{prefix}__oauth2_client__ENABLE_AUTO_REGISTRATION": "true",
            f"{prefix}__oauth2_client__ACCOUNT_LINKING": "disabled",
            f"{prefix}__oauth2_client__USERNAME": "preferred_username",
            f"{prefix}__oauth2_client__UPDATE_AVATAR": "false",
        },
        # installed with it: no setup page; Kiboto makes the app's own administrator (break-glass)
        "install_env": {
            f"{prefix}__security__INSTALL_LOCK": "true",
            f"{prefix}__database__DB_TYPE": "sqlite3",
            f"{prefix}__server__ROOT_URL": "{{sso:base}}/",
            f"{prefix}__server__SSH_PORT": ssh_port,
        },
        "install_steps": [
            {
                "label": "Waiting for it to start",
                "cmd": [tool, "admin", "auth", "list"],
                "user": "git",
                "tries": 60,
                "every": 5,
            },
            {
                "label": "Making its own administrator",
                "cmd": ["sh", "-c", admin],
                "user": "git",
                "env": {"KB_PASSWORD": "{{secret:admin_password}}"},
            },
        ],  # fmt: skip
        "after_start": [
            {
                "label": "Connecting it to Kiboto's sign-in",
                "cmd": ["sh", "-c", add],
                "user": "git",
                "env": _STEP_ENV,
                "tries": 24,
                "every": 5,
            },
        ],  # fmt: skip
        "undo": [{"label": "Disconnecting it from Kiboto's sign-in", "cmd": ["sh", "-c", remove], "user": "git"}],
        "install_credentials": {"user": "kiboto-admin", "password": "{{secret:admin_password}}"},
        "ca": ["SSL_CERT_FILE"],
        "placeholder_email": True,  # it makes accounts only with an address
        "pkce": False,
        "keeps_local_login": True,
        "verified": VERIFIED,
    }


_OCC = "php /app/www/public/occ"

SSO_BLOCKS: dict[str, dict[str, Any]] = {
    # Immich (sso-4): set through its API as the administrator Kiboto makes (sso_app_api). Immich links
    # a new sign-in to an existing account by e-mail with no setting to stop it: Kiboto tells it only
    # confirmed addresses or a placeholder, and its own administrator has an address nobody can have.
    "immich": {
        "configure": "api",
        "api": "immich",
        "redirects": ["app.immich:///oauth-callback", "{base}/auth/login", "{base}/user-settings"],
        "ca": ["NODE_EXTRA_CA_CERTS"],
        "placeholder_email": True,
        "pkce": True,
        "roles": {"admin": "admin", "adult": "user", "kid": "user", "guest": None},
        "role_claim": "immich_role",
        "install_credentials": {"user": "kiboto-admin@app.kiboto.home.arpa", "password": "{{secret:admin_password}}"},
        "keeps_local_login": True,
        "verified": VERIFIED,
    },
    # Audiobookshelf (sso-4): through its API; matching existing accounts off, the group claim a list
    # read from userinfo (admin, user or guest).
    "audiobookshelf": {
        "configure": "api",
        "api": "audiobookshelf",
        "redirects": ["{base}/auth/openid/callback", "{base}/auth/openid/mobile-redirect", "audiobookshelf://oauth"],
        "ca": ["NODE_EXTRA_CA_CERTS"],
        "pkce": True,
        "roles": {"admin": "admin", "adult": "user", "kid": "guest", "guest": "guest"},
        "role_claim": "abs_role",
        "role_claim_list": True,
        "install_credentials": {"user": "kiboto-admin", "password": "{{secret:admin_password}}"},
        "keeps_local_login": True,
        "verified": VERIFIED,
    },
    "grafana": {
        "configure": "env",
        "redirects": ["{base}/login/generic_oauth"],
        "post_logout": ["{base}/login"],
        "env": {
            "GF_SERVER_ROOT_URL": "{{sso:base}}/",
            "GF_AUTH_GENERIC_OAUTH_ENABLED": "true",
            "GF_AUTH_GENERIC_OAUTH_NAME": "Kiboto",
            "GF_AUTH_GENERIC_OAUTH_CLIENT_ID": _ID,
            "GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET": _SECRET,
            "GF_AUTH_GENERIC_OAUTH_SCOPES": "openid profile email groups",
            "GF_AUTH_GENERIC_OAUTH_AUTH_URL": "{{sso:authorize}}",
            "GF_AUTH_GENERIC_OAUTH_TOKEN_URL": "{{sso:token}}",
            "GF_AUTH_GENERIC_OAUTH_API_URL": "{{sso:userinfo}}",
            "GF_AUTH_GENERIC_OAUTH_USE_PKCE": "true",
            "GF_AUTH_GENERIC_OAUTH_ALLOW_SIGN_UP": "true",
            "GF_AUTH_GENERIC_OAUTH_LOGIN_ATTRIBUTE_PATH": "preferred_username",
            "GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_PATH": "contains(groups[*], 'kiboto-admins') && 'Admin' || 'Viewer'",
        },
        "ca": ["SSL_CERT_FILE"],
        "placeholder_email": True,  # it refuses a sign-in without one
        "pkce": True,
        "keeps_local_login": True,
        "verified": VERIFIED,
    },
    "open-webui": {
        "configure": "env",
        "redirects": ["{base}/oauth/oidc/callback", "{base}/oauth/oidc/login/callback"],
        "post_logout": ["{base}/auth"],
        "env": {
            "WEBUI_URL": "{{sso:base}}",
            "ENABLE_OAUTH_SIGNUP": "true",
            "OAUTH_CLIENT_ID": _ID,
            "OAUTH_CLIENT_SECRET": _SECRET,
            "OPENID_PROVIDER_URL": "{{sso:discovery}}",
            "OPENID_REDIRECT_URI": "{{sso:base}}/oauth/oidc/callback",
            "OAUTH_PROVIDER_NAME": "Kiboto",
            "OAUTH_SCOPES": "openid email profile groups",
            "OAUTH_CODE_CHALLENGE_METHOD": "S256",
            "ENABLE_OAUTH_ROLE_MANAGEMENT": "true",
            "OAUTH_ROLES_CLAIM": "groups",
            "OAUTH_ADMIN_ROLES": "kiboto-admins",
            "OAUTH_ALLOWED_ROLES": "kiboto-admins,kiboto-adults,kiboto-kids,kiboto-guests",
            "OAUTH_MERGE_ACCOUNTS_BY_EMAIL": "false",
        },
        "ca": ["SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"],
        "placeholder_email": True,  # it refuses a sign-in without one
        "pkce": True,
        "keeps_local_login": True,
        "verified": VERIFIED,
    },
    "mealie": {
        "configure": "env",
        "redirects": ["{base}/login"],
        "post_logout": ["{base}/login"],
        "env": {
            "BASE_URL": "{{sso:base}}",
            "OIDC_AUTH_ENABLED": "true",
            "OIDC_CONFIGURATION_URL": "{{sso:discovery}}",
            "OIDC_CLIENT_ID": _ID,
            "OIDC_CLIENT_SECRET": _SECRET,
            "OIDC_SIGNUP_ENABLED": "true",
            "OIDC_ADMIN_GROUP": "kiboto-admins",
            "OIDC_GROUPS_CLAIM": "groups",
            "OIDC_PROVIDER_NAME": "Kiboto",
            # accounts found by `sub`, never by an e-mail or a name that matches one already there
            "OIDC_USER_CLAIM": "sub",
            "OIDC_REQUIRES_EMAIL_VERIFICATION": "false",
        },
        "ca": ["OIDC_TLS_CACERTFILE"],
        "placeholder_email": True,
        "pkce": True,
        "keeps_local_login": True,
        "verified": VERIFIED,
    },
    "paperless-ngx": {
        "configure": "env",
        "redirects": ["{base}/accounts/oidc/kiboto/login/callback/"],
        "post_logout": ["{base}/accounts/login/"],
        "env": {
            "PAPERLESS_APPS": "allauth.socialaccount.providers.openid_connect",
            "PAPERLESS_SOCIALACCOUNT_PROVIDERS": (
                '{"openid_connect":{"OAUTH_PKCE_ENABLED":true,"SCOPE":["openid","profile","email"],'
                '"APPS":[{"provider_id":"kiboto","name":"Kiboto","client_id":"' + _ID + '","secret":"' + _SECRET + '",'
                '"settings":{"server_url":"{{sso:issuer}}","token_auth_method":"client_secret_basic"}}]}}'
            ),
            "PAPERLESS_SOCIAL_AUTO_SIGNUP": "true",
            "PAPERLESS_SOCIALACCOUNT_ALLOW_SIGNUPS": "true",
            "PAPERLESS_ACCOUNT_DEFAULT_HTTP_PROTOCOL": "{{sso:scheme}}",
        },
        "ca": ["REQUESTS_CA_BUNDLE", "SSL_CERT_FILE"],
        "placeholder_email": True,
        "pkce": True,
        "keeps_local_login": True,
        "verified": VERIFIED,
    },
    "nextcloud": {
        "configure": "after_start",
        "redirects": ["{base}/apps/user_oidc/code", "{base}/index.php/apps/user_oidc/code"],
        "post_logout": ["{base}/"],
        "after_start": [
            {
                "label": "Waiting for Nextcloud's own setup to be finished",
                "cmd": ["php", "/app/www/public/occ", "status", "--output=json"],
                "user": "abc",
                "expect": '"installed":true',
                "tries": 24,
                "every": 5,
            },
            {
                "label": "Adding its OpenID Connect app",
                "cmd": ["sh", "-c", f"{_OCC} app:install user_oidc || {_OCC} app:enable user_oidc"],
                "user": "abc",
                "tries": 2,
                "every": 10,
                "timeout": 300,
            },
            {
                "label": "Connecting it to Kiboto's sign-in",
                "cmd": [
                    "sh",
                    "-c",
                    f'{_OCC} user_oidc:provider Kiboto --clientid="$KB_ID" --clientsecret-env=KB_SECRET '
                    '--discoveryuri="$KB_DISCOVERY" --unique-uid=1 --mapping-uid=sub --mapping-groups=groups '
                    "--group-provisioning=1",
                ],
                "user": "abc",
                "env": _STEP_ENV,
            },
            {
                "label": "Turning off matching existing accounts",
                "cmd": [
                    "php",
                    "/app/www/public/occ",
                    "config:system:set",
                    "user_oidc",
                    "soft_auto_provision",
                    "--type=boolean",
                    "--value=false",
                ],  # fmt: skip
                "user": "abc",
            },
            {
                "label": "Keeping its own sign-in",
                "cmd": [
                    "php",
                    "/app/www/public/occ",
                    "config:app:set",
                    "--value=1",
                    "user_oidc",
                    "allow_multiple_user_backends",
                ],  # fmt: skip
                "user": "abc",
            },
            {
                "label": "Trusting Kiboto's certificate",
                "cmd": ["php", "/app/www/public/occ", "security:certificates:import", "/kiboto-sso/ca.pem"],
                "user": "abc",
                "when": "ca",
            },
        ],
        "undo": [
            {
                "label": "Disconnecting it from Kiboto's sign-in",
                "cmd": ["php", "/app/www/public/occ", "user_oidc:provider:delete", "Kiboto", "-f"],
                "user": "abc",
            }
        ],
        "pkce": False,
        "keeps_local_login": True,
        "verified": VERIFIED,
    },
    "gitea": _forge("gitea", "GITEA", "2222"),
    "forgejo": _forge("forgejo", "FORGEJO", "2223"),
}
