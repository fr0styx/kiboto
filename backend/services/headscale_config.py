"""The files Kiboto writes for its own Headscale server (its design, section 2).

One writer per minor version: 0.29 (what ships now) and 0.30 (when it is final). 0.30 refuses a
key it does not know and renamed several, so the two are written from separate templates; the
values are the same:
- the Dynamic DNS name on port 443 with Kiboto's own certificate (never Headscale's own ACME);
- no metrics or debug listener, no plain-HTTP listener on 8080, gRPC on loopback only (0.29);
- the box's own relay (DERP region 999) with STUN on UDP 3478, only for this tailnet's devices,
  and Tailscale's public relays listed beside it, fetched every 3 hours;
- devices stay signed in (expiry 0), MagicDNS under <nas name>.internal, phones keep their own DNS;
- no update check, no log upload;
- a policy that lets nothing reach anything until Kiboto writes people's access (a later step).

Every value that comes from a setting is checked here, and `refused()` reads the written text back
for what must never be in it, so a template slip fails before Headscale ever reads it."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

VERSIONS = ("0.29", "0.30")
CONFIG_PATH = "/etc/headscale/config.yaml"
POLICY_PATH = "/etc/headscale/policy.hujson"
DERP_PATH = "/etc/headscale/derp.yaml"
CERT_PATH = "/etc/headscale/tls/cert.pem"
KEY_PATH = "/etc/headscale/tls/key.pem"
LIB = "/var/lib/headscale"
SOCKET = "/var/run/headscale/headscale.sock"
TAILSCALE_DERP_MAP = "https://controlplane.tailscale.com/derpmap/default"
REGION_ID = 999
PORT = 443
STUN_PORT = 3478
_NAME = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
# Headscale's own certificate service, an API key, plain gRPC, or a listener on its default ports
_NEVER = re.compile(
    r"^\s*(tls_letsencrypt\w*|acme\w*|api_key|grpc_allow_insecure: true|\w+: \"?[\d.:]*:(?:8080|9090)\"?)"
)


class ConfigRefused(ValueError):
    """A setting the server must not be started with."""


@dataclass(frozen=True)
class Params:
    hostname: str  # the Dynamic DNS name: https://<hostname> on port 443
    nas_name: str  # MagicDNS names end in <nas_name>.internal


def _q(value: str) -> str:
    """A YAML string as JSON writes it (YAML reads JSON strings unchanged)."""
    return json.dumps(value)


def checked(p: Params) -> Params:
    host = (p.hostname or "").strip().lower().rstrip(".")
    nas = (p.nas_name or "").strip().lower()
    if not _NAME.match(host):
        raise ConfigRefused("The server needs a Dynamic DNS name (such as home.duckdns.org).")
    if not _LABEL.match(nas):
        raise ConfigRefused("This NAS's name can't be used for the private network's names.")
    if host.endswith(".internal") or host == f"{nas}.internal":
        raise ConfigRefused("The server's name must be a public name, not one inside the private network.")
    return Params(host, nas)


def _derp_029() -> list[str]:
    return [
        "derp:",
        "  server:",
        "    enabled: true",
        f"    region_id: {REGION_ID}",
        "    region_code: kiboto",
        '    region_name: "This Kiboto"',
        "    verify_clients: true",
        f'    stun_listen_addr: "0.0.0.0:{STUN_PORT}"',
        f"    private_key_path: {LIB}/derp_server_private.key",
        "    automatically_add_embedded_derp_region: true",
        '    ipv4: ""',
        '    ipv6: ""',
        "  urls:",
        f"    - {TAILSCALE_DERP_MAP}",
        "  paths: []",
        "  auto_update_enabled: true",
        "  update_frequency: 3h",
    ]


def _derp_030() -> list[str]:
    return [
        "derp:",
        "  server:",
        "    enabled: true",
        f"    region_id: {REGION_ID}",
        "    region_code: kiboto",
        '    region_name: "This Kiboto"',
        "    verify_clients: true",
        f'    stun_listen_addr: "0.0.0.0:{STUN_PORT}"',
        f"    private_key_path: {LIB}/derp_server_private.key",
        "    add_region_to_map: true",
        '    ipv4: ""',
        '    ipv6: ""',
        "  urls:",
        f"    - {TAILSCALE_DERP_MAP}",
        "  paths:",
        f"    - {DERP_PATH}",
        "  refresh_interval: 3h",
    ]


def _common() -> list[str]:
    return [
        "noise:",
        f"  private_key_path: {LIB}/noise_private.key",
        "prefixes:",
        "  v4: 100.64.0.0/10",
        "  v6: fd7a:115c:a1e0::/48",
        "  allocation: sequential",
    ]


def _tail(p: Params, expiry: str) -> list[str]:
    return [
        "node:",
        f"  expiry: {expiry}",
        "  ephemeral:",
        "    inactivity_timeout: 30m",
        "database:",
        "  type: sqlite",
        "  sqlite:",
        f"    path: {LIB}/db.sqlite",
        "    write_ahead_log: true",
        "    wal_autocheckpoint: 1000",
        "log:",
        "  level: info",
        "  format: text",
        "policy:",
        "  mode: file",
        f"  path: {POLICY_PATH}",
        "dns:",
        "  magic_dns: true",
        f"  base_domain: {_q(p.nas_name + '.internal')}",
        "  override_local_dns: false",
        "  nameservers:",
        "    global: []",
        "    split: {}",
        "  search_domains: []",
        "  extra_records: []",
        f"unix_socket: {SOCKET}",
        'unix_socket_permission: "0770"',
        "logtail:",
        "  enabled: false",
        "taildrop:",
        "  enabled: true",
    ]


HEAD = "# Written by Kiboto for Headscale {minor}. Kiboto writes it again each time it starts the server:\n# a change made here is lost. Kiboto's Away from home page holds these settings.\n"


def render(minor: str, params: Params) -> str:
    """config.yaml for this minor version of Headscale."""
    p = checked(params)
    if minor == "0.29":
        lines = [
            f"server_url: {_q('https://' + p.hostname)}",
            f'listen_addr: "0.0.0.0:{PORT}"',
            'metrics_listen_addr: ""',
            'grpc_listen_addr: "127.0.0.1:50443"',
            "grpc_allow_insecure: false",
            "trusted_proxies: []",
            "disable_check_updates: true",
            *_common(),
            *_derp_029(),
            f"tls_cert_path: {CERT_PATH}",
            f"tls_key_path: {KEY_PATH}",
            *_tail(p, "0"),
        ]
    elif minor == "0.30":
        lines = [
            f"server_url: {_q('https://' + p.hostname)}",
            f'listen_addr: "0.0.0.0:{PORT}"',
            'metrics_listen_addr: ""',
            "trusted_proxies: []",
            "check_updates: false",
            *_common(),
            *_derp_030(),
            "tls:",
            f"  cert_path: {CERT_PATH}",
            f"  key_path: {KEY_PATH}",
            *_tail(p, "0s"),
            "auto_update:",
            "  enabled: false",
            "  check_client_versions: false",
        ]
    else:
        raise ConfigRefused(f"Kiboto has no settings for Headscale {minor}.")
    text = HEAD.format(minor=minor) + "\n".join(lines) + "\n"
    why = refused(minor, text)
    if why:
        raise ConfigRefused(why)
    return text


def derp_file(minor: str) -> str | None:
    """derp.yaml (0.30 only, which reads region scores): devices prefer this box's own relay."""
    if minor != "0.30":
        return None
    return f"# Written by Kiboto: devices prefer this NAS's own relay.\nhomeparams:\n  regionscore:\n    {REGION_ID}: 0.5\n"


# a policy with an empty grants list lets nothing reach anything; Kiboto writes people's access later
POLICY_NOBODY = (
    "// Written by Kiboto. Until people add devices, nothing in this private network may reach anything.\n"
    '{\n  "grants": []\n}\n'
)


def refused(minor: str, text: str) -> str:
    """Why this config must not be used ("" when it may): read back from the text itself."""
    lines = text.splitlines()
    must = [
        (f'listen_addr: "0.0.0.0:{PORT}"', "it must listen on port 443 only"),
        ('metrics_listen_addr: ""', "the metrics and debug listener must be off"),
        ("    verify_clients: true", "the relay must serve this network's devices only"),
        ("logtail:\n  enabled: false", "log upload must be off"),
        (f"    - {TAILSCALE_DERP_MAP}", "Tailscale's relays must be listed"),
    ]
    if minor == "0.29":
        must += [
            (f"tls_cert_path: {CERT_PATH}", "it must serve Kiboto's certificate"),
            (f"tls_key_path: {KEY_PATH}", "it must serve Kiboto's certificate"),
            ('grpc_listen_addr: "127.0.0.1:50443"', "its admin port must stay on this machine"),
            ("disable_check_updates: true", "its update check must be off"),
        ]
    else:
        must += [
            (f"  cert_path: {CERT_PATH}", "it must serve Kiboto's certificate"),
            (f"  key_path: {KEY_PATH}", "it must serve Kiboto's certificate"),
            ("check_updates: false", "its update check must be off"),
        ]
    whole = "\n" + text
    for line, why in must:
        if f"\n{line}\n" not in whole:
            return why
    for line in lines:
        bad = _NEVER.match(line)
        if bad:
            return f"it must not set {bad.group(1)}"
    return ""
