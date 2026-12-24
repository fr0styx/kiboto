"""Kiboto health signal receiver (docs/HEALTH_SIGNAL.md): Python's standard library and SQLite.

Two listeners, so the dashboard is never on the public side:

  public (PORT, behind the website's reverse proxy)
    POST /v1/report   one anonymous report per install per week (schema 1 or 2)
    GET  /v1/stats    totals for the last complete week, release builds only, groups under 5 hidden
  admin (ADMIN_PORT, behind Cloudflare Access or a private admin network)
    GET  /            the dashboard (kiboto.net design language)
    GET  /stats.css   dashboard stylesheet
    GET  /stats.js    dashboard script (strict CSP: no inline scripts)
    GET  /api/summary installs per week and what they run, for the last 26 weeks
                      (?channel=release|main|dev|all&edition=...&version=...)

Optional Cloudflare Zero Trust Access origin verification (stdlib RS256, zero network egress):
  CF_ACCESS_REQUIRED=1              fail closed on all admin requests unless a valid CF Access JWT is present
  CF_ACCESS_ISSUER=https://<team>.cloudflareaccess.com
  CF_ACCESS_AUD=<application-aud>   comma-separated allowed AUD values
  CF_ACCESS_JWKS_PATH=/data/cf-access-jwks.json

Stored per report: the random install id, the ISO week and the allow-listed fields below, each
from a fixed list or a range. The sender's address and headers are never stored, and nothing is
logged per request: only a count per day of the reports taken and refused (by a fixed reason).
Rows older than 26 weeks are deleted every day. A flood of made-up installs is capped per hour.

    python receiver.py            # DATA_DIR, PORT, ADMIN_PORT from the environment
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
import time
import urllib.parse
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MAX_BODY_BYTES = 4096
KEEP_WEEKS = 26
NEW_INSTALLS_PER_HOUR = 1000
PUBLIC_MIN_GROUP = 5  # a group of fewer installs is left out of the public totals
CLOCK_SKEW_SECONDS = 60
# ASN.1 DER DigestInfo prefix for SHA-256 (RFC 8017 section 9.2)
_SHA256_DIGESTINFO_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")

FIELDS = {
    "id": re.compile(r"^[0-9a-f]{32}$"),
    "version": re.compile(r"^[0-9A-Za-z.+-]{1,32}$"),
    "platform": re.compile(r"^[a-z0-9_]{1,24}$"),
    "arch": re.compile(r"^[A-Za-z0-9_]{1,16}$"),
    "variant": re.compile(r"^(full|core)$"),
    "drives": re.compile(r"^(0|1-2|3-4|5-8|9-16|17\+)$"),
}
EDITION = re.compile(r"^(os|companion|other)$")  # sent since 2.0.7; "unknown" before
CHANNEL = re.compile(r"^(release|main|dev)$")  # sent since schema 2; "unknown" before
AGE = re.compile(r"^(0-1w|1-4w|1-6m|6m\+)$")
FEATURES = frozenset({"containers", "backups", "ups", "lcd", "leds", "ai", "vms", "sso"})
# The usage details (schema 2, only when the install turned them on): each from a fixed list or range
DETAIL_ONE_OF = {
    "language": ("en", "de", "es", "fr", "zh"),
    "ram": ("0-4", "4-8", "8-16", "16-32", "32+"),
    "cpu_cores": ("1-2", "3-4", "5-8", "9-16", "17+"),
    "gpu": ("none", "intel", "amd", "nvidia", "other"),
    "pools": ("0", "1", "2-3", "4+"),
    "capacity": ("0-1", "1-4", "4-16", "16-64", "64+"),
    "apps": ("0", "1-5", "6-15", "16-40", "41+"),
    "ai": ("none", "ollama", "ovms", "external"),
    "users": ("1", "2-5", "6-20", "21+"),
    "secure_boot": ("on", "off", "waiting"),
}
DETAIL_SETS = {
    "pool_fs": frozenset({"zfs", "btrfs", "ext4", "xfs", "mergerfs", "unraid", "other"}),
    "shares": frozenset({"smb", "nfs", "webdav", "sftp", "iscsi"}),
}
DETAIL_BOOLS = ("npu", "encrypted", "tpm", "boot_copies")
CATALOG_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}$")
MAX_CATALOG_IDS = 60
DETAIL_KEYS = (*DETAIL_ONE_OF, *DETAIL_SETS, *DETAIL_BOOLS, "catalog", "from_version")
BREAKDOWNS = ("version", "channel", "platform", "arch", "variant", "edition", "drives", "age")
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS reports (
  id TEXT NOT NULL, week TEXT NOT NULL, version TEXT NOT NULL, platform TEXT NOT NULL,
  arch TEXT NOT NULL, variant TEXT NOT NULL, drives TEXT NOT NULL, features TEXT NOT NULL,
  edition TEXT NOT NULL DEFAULT 'unknown', PRIMARY KEY (id, week)
);
CREATE INDEX IF NOT EXISTS idx_reports_week ON reports (week);
CREATE TABLE IF NOT EXISTS installs (id TEXT PRIMARY KEY, first_week TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS daily (
  day TEXT NOT NULL, outcome TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (day, outcome)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# Columns added after the first version: an older database gets them in place, old rows keep working
ADDED_COLUMNS = {
    "channel": "TEXT NOT NULL DEFAULT 'unknown'",
    "age": "TEXT NOT NULL DEFAULT ''",
    "schema": "INTEGER NOT NULL DEFAULT 1",
    "details": "TEXT NOT NULL DEFAULT ''",
}
HERE = os.path.dirname(os.path.abspath(__file__))


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def _verify_rs256_signature(signing_input: bytes, signature: bytes, n_b64: str, e_b64: str) -> bool:
    """RFC 8017 section 8.2.2 RSASSA-PKCS1-v1_5 SHA-256 verification using stdlib arithmetic."""
    try:
        n_bytes = _b64url_decode(n_b64)
        e_bytes = _b64url_decode(e_b64)
    except Exception:
        return False
    n = int.from_bytes(n_bytes, "big")
    e = int.from_bytes(e_bytes, "big")
    if n <= 0 or e < 3 or (e & 1) == 0:
        return False
    k = (n.bit_length() + 7) // 8
    if len(signature) != k:
        return False
    s = int.from_bytes(signature, "big")
    if s < 0 or s >= n:
        return False
    em = pow(s, e, n).to_bytes(k, "big")
    t = _SHA256_DIGESTINFO_PREFIX + hashlib.sha256(signing_input).digest()
    ps_len = k - len(t) - 3
    if ps_len < 8:
        return False
    expected = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + t
    return hmac.compare_digest(em, expected)


class CfAccessVerifier:
    """Verifies Cloudflare Zero Trust Access RS256 JWTs against a local JWKS file."""

    def __init__(self, issuer: str, audiences: tuple[str, ...], jwks_path: str, required: bool = False) -> None:
        self.issuer = issuer.rstrip("/")
        self.audiences = tuple(a for a in audiences if a)
        self.jwks_path = jwks_path
        self.required = required
        self._lock = threading.Lock()
        self._mtime: float = -1.0
        self._keys: dict[str, tuple[str, str]] = {}

    @classmethod
    def from_env(cls) -> CfAccessVerifier:
        issuer = os.environ.get("CF_ACCESS_ISSUER", "").strip()
        raw_aud = os.environ.get("CF_ACCESS_AUD", "").strip()
        audiences = tuple(a.strip() for a in raw_aud.split(",") if a.strip())
        jwks_path = os.environ.get("CF_ACCESS_JWKS_PATH", "/data/cf-access-jwks.json").strip()
        required = os.environ.get("CF_ACCESS_REQUIRED", "").strip().lower() in ("1", "true", "yes")
        return cls(issuer=issuer, audiences=audiences, jwks_path=jwks_path, required=required)

    @property
    def configured(self) -> bool:
        return bool(self.issuer and self.audiences and self.jwks_path)

    def _load_keys(self) -> dict[str, tuple[str, str]]:
        if not self.jwks_path:
            return {}
        try:
            st = os.stat(self.jwks_path)
        except OSError:
            return {}
        with self._lock:
            if st.st_mtime == self._mtime and self._keys:
                return self._keys
            try:
                with open(self.jwks_path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                return {}
            keys: dict[str, tuple[str, str]] = {}
            for key in data.get("keys", []):
                if (
                    isinstance(key, dict)
                    and key.get("kty") == "RSA"
                    and isinstance(key.get("kid"), str)
                    and isinstance(key.get("n"), str)
                    and isinstance(key.get("e"), str)
                ):
                    keys[key["kid"]] = (key["n"], key["e"])
            self._keys = keys
            self._mtime = st.st_mtime
            return self._keys

    def verify_token(self, token: str, now: float | None = None) -> tuple[bool, str, dict[str, Any]]:
        if not self.configured:
            return False, "Cloudflare Access is not configured on origin yet", {}
        keys = self._load_keys()
        if not keys:
            return False, "Cloudflare Access signing keys are not loaded yet", {}
        if not token or token.count(".") != 2:
            return False, "Missing or malformed Cloudflare Access token", {}
        h_b64, p_b64, s_b64 = token.split(".")
        try:
            header = json.loads(_b64url_decode(h_b64))
            payload = json.loads(_b64url_decode(p_b64))
            sig = _b64url_decode(s_b64)
        except Exception:
            return False, "Invalid Cloudflare Access token encoding", {}
        if not isinstance(header, dict) or not isinstance(payload, dict):
            return False, "Invalid Cloudflare Access token claims", {}
        if header.get("alg") != "RS256":
            return False, "Unsupported Cloudflare Access token algorithm", {}
        kid = header.get("kid")
        if not isinstance(kid, str) or kid not in keys:
            return False, "Unknown Cloudflare Access signing key", {}
        n_b64, e_b64 = keys[kid]
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        if not _verify_rs256_signature(signing_input, sig, n_b64, e_b64):
            return False, "Invalid Cloudflare Access token signature", {}

        iss = str(payload.get("iss") or "").rstrip("/")
        if not hmac.compare_digest(iss, self.issuer):
            return False, "Invalid Cloudflare Access issuer", {}

        aud_claim = payload.get("aud")
        aud_list = [aud_claim] if isinstance(aud_claim, str) else list(aud_claim) if isinstance(aud_claim, list) else []
        if not any(
            isinstance(a, str) and any(hmac.compare_digest(a, expected) for expected in self.audiences)
            for a in aud_list
        ):
            return False, "Invalid Cloudflare Access audience", {}

        ts = time.time() if now is None else now
        exp = payload.get("exp")
        if not isinstance(exp, (int, float)) or ts >= exp + CLOCK_SKEW_SECONDS:
            return False, "Expired Cloudflare Access token", {}
        nbf = payload.get("nbf")
        if nbf is not None and (not isinstance(nbf, (int, float)) or ts + CLOCK_SKEW_SECONDS < nbf):
            return False, "Cloudflare Access token not yet valid", {}

        return True, "", payload


def iso_week(day: dt.date) -> str:
    y, w, _ = day.isocalendar()
    return f"{y}-W{w:02d}"


def recent_weeks(today: dt.date, n: int = KEEP_WEEKS) -> list[str]:
    """The last `n` ISO weeks, oldest first, ending with the current week."""
    monday = today - dt.timedelta(days=today.weekday())
    return [iso_week(monday - dt.timedelta(weeks=i)) for i in range(n - 1, -1, -1)]


def _version_key(v: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", v)]
    return tuple(nums) if nums else (0,)


def _validate_details(body: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Optional schema-2 usage details from top-level allow-listed keys."""
    out: dict[str, Any] = {}
    for key, allowed in DETAIL_ONE_OF.items():
        if key in body:
            if body[key] not in allowed:
                return None, f"bad {key}"
            out[key] = body[key]
    for key, allowed in DETAIL_SETS.items():
        if key in body:
            value = body[key]
            if not isinstance(value, list) or len(value) > len(allowed) or not all(v in allowed for v in value):
                return None, f"bad {key}"
            out[key] = sorted(set(value))
    for key in DETAIL_BOOLS:
        if key in body:
            if not isinstance(body[key], bool):
                return None, f"bad {key}"
            out[key] = body[key]
    if "catalog" in body:
        ids = body["catalog"]
        if (
            not isinstance(ids, list)
            or len(ids) > MAX_CATALOG_IDS
            or not all(isinstance(i, str) and CATALOG_ID.match(i) for i in ids)
        ):
            return None, "bad catalog"
        out["catalog"] = sorted(set(ids))
    if "from_version" in body:
        v = body["from_version"]
        if not isinstance(v, str) or (v and not FIELDS["version"].match(v)):
            return None, "bad from_version"
        out["from_version"] = v
    return out, None


def validate(body: Any) -> tuple[dict[str, Any] | None, str | None]:
    """The report as a row, or why not. Unknown fields are refused, not stored."""
    if not isinstance(body, dict):
        return None, "not an object"
    schema = body.get("schema")
    if schema not in (1, 2) or isinstance(schema, bool):
        return None, "unknown schema"
    allowed = {*FIELDS, "schema", "features", "edition"}
    if schema == 2:
        allowed |= {"channel", "age", *DETAIL_KEYS}
    for key in body:
        if key not in allowed:
            return None, f"unknown field {key}"
    row: dict[str, Any] = {"schema": schema}
    for key, pattern in FIELDS.items():
        value = body.get(key)
        if not isinstance(value, str) or not pattern.match(value):
            return None, f"bad {key}"
        row[key] = value
    edition = body.get("edition", "unknown")
    if edition != "unknown" and (not isinstance(edition, str) or not EDITION.match(edition)):
        return None, "bad edition"
    row["edition"] = edition
    features = body.get("features", [])
    if not isinstance(features, list) or len(features) > len(FEATURES) or not all(f in FEATURES for f in features):
        return None, "bad features"
    row["features"] = ",".join(sorted(set(features)))
    row["channel"], row["age"], row["details"] = "unknown", "", ""
    if schema == 2:
        channel = body.get("channel")
        if not isinstance(channel, str) or not CHANNEL.match(channel):
            return None, "bad channel"
        age = body.get("age")
        if not isinstance(age, str) or not AGE.match(age):
            return None, "bad age"
        details, error = _validate_details(body)
        if error or details is None:
            return None, error
        row["channel"], row["age"] = channel, age
        row["details"] = json.dumps(details, sort_keys=True, separators=(",", ":")) if details else ""
    return row, None


def reason_of(error: str) -> str:
    """Buckets a refusal into a small fixed label for the receiver health table."""
    if error in ("too large", "not JSON", "unknown schema", "too many new installs"):
        return error
    return "bad field"


def channel_matches(row_channel: str, wanted: str) -> bool:
    """In the 'release' view, older schema-1 rows (channel='unknown') stay in so history is continuous."""
    if not wanted or wanted == "all":
        return True
    if wanted == "release":
        return row_channel in ("release", "unknown")
    return row_channel == wanted


class Store:
    def __init__(self, path: str) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.executescript(SCHEMA_SQL)
        have = {r[1] for r in self.db.execute("PRAGMA table_info(reports)")}
        if "edition" not in have:
            self.db.execute("ALTER TABLE reports ADD COLUMN edition TEXT NOT NULL DEFAULT 'unknown'")
        for col, ddl in ADDED_COLUMNS.items():
            if col not in have:
                self.db.execute(f"ALTER TABLE reports ADD COLUMN {col} {ddl}")
        self.db.commit()
        self.lock = threading.Lock()
        self._hour = 0
        self._new_this_hour = 0

    def count(self, outcome: str, today: dt.date, now: float | None = None) -> None:
        """One more report taken ("accepted") or refused (by its fixed reason) today."""
        with self.lock:
            self.db.execute(
                "INSERT INTO daily (day, outcome, n) VALUES (?, ?, 1)"
                " ON CONFLICT(day, outcome) DO UPDATE SET n = n + 1",
                (today.isoformat(), outcome),
            )
            if outcome == "accepted":
                stamp = time.strftime("%Y-%m-%d %H:00 UTC", time.gmtime(time.time() if now is None else now))
                self.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('last_report', ?)", (stamp,))
            self.db.commit()

    def add(self, row: dict[str, Any], today: dt.date, now: float) -> bool:
        """False when too many new installs arrived this hour (the report is not kept)."""
        week = iso_week(today)
        with self.lock:
            known = self.db.execute("SELECT 1 FROM installs WHERE id = ? LIMIT 1", (row["id"],)).fetchone()
            hour = int(now // 3600)
            if hour != self._hour:
                self._hour, self._new_this_hour = hour, 0
            if not known:
                if self._new_this_hour >= NEW_INSTALLS_PER_HOUR:
                    return False
                self._new_this_hour += 1
                self.db.execute("INSERT OR IGNORE INTO installs (id, first_week) VALUES (?, ?)", (row["id"], week))
            self.db.execute(
                "INSERT OR REPLACE INTO reports (id, week, version, platform, arch, variant, drives, features,"
                " edition, channel, age, schema, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    week,
                    row["version"],
                    row["platform"],
                    row["arch"],
                    row["variant"],
                    row["drives"],
                    row["features"],
                    row["edition"],
                    row.get("channel", "unknown"),
                    row.get("age", ""),
                    int(row.get("schema", 1)),
                    row.get("details", ""),
                ),
            )
            self.db.commit()
        return True

    def prune(self, today: dt.date) -> int:
        oldest = iso_week(today - dt.timedelta(weeks=KEEP_WEEKS))
        with self.lock:
            cur = self.db.execute("DELETE FROM reports WHERE week < ?", (oldest,))
            self.db.execute("DELETE FROM installs WHERE id NOT IN (SELECT id FROM reports)")
            self.db.execute("DELETE FROM daily WHERE day < ?", ((today - dt.timedelta(days=60)).isoformat(),))
            self.db.commit()
            return cur.rowcount

    def _all_rows(self) -> list[dict[str, Any]]:
        self.db.row_factory = sqlite3.Row
        try:
            rows = self.db.execute("SELECT * FROM reports").fetchall()
        finally:
            self.db.row_factory = None
        return [dict(r) for r in rows]

    @staticmethod
    def _filtered(rows: list[dict[str, Any]], channel: str, edition: str, version: str) -> list[dict[str, Any]]:
        return [
            r
            for r in rows
            if channel_matches(r["channel"], channel)
            and (not edition or r["edition"] == edition)
            and (not version or r["version"] == version)
        ]

    @staticmethod
    def _totals(week: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {"week": week, "installs": len(rows)}
        for key in BREAKDOWNS:
            counts: dict[str, int] = {}
            for r in rows:
                value = r.get(key) or ("unknown" if key != "age" else "")
                if value:
                    counts[value] = counts.get(value, 0) + 1
            out[key] = dict(sorted(counts.items(), key=lambda kv: -kv[1]))
        features: dict[str, int] = {}
        for r in rows:
            for f in filter(None, (r.get("features") or "").split(",")):
                features[f] = features.get(f, 0) + 1
        out["features"] = dict(sorted(features.items(), key=lambda kv: -kv[1]))
        # Base for percentages: installs that actually sent each layer (details are opt-in in schema 2)
        out["features_installs"] = sum(
            1 for r in rows if r.get("schema", 1) == 1 or bool(r.get("features")) or bool(r.get("details"))
        )
        details: dict[str, dict[str, int]] = {}
        detail_installs = 0
        for r in rows:
            raw = r.get("details") or ""
            if not raw:
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(d, dict) or not d:
                continue
            detail_installs += 1
            for k, v in d.items():
                if k not in DETAIL_KEYS:
                    continue
                bucket = details.setdefault(k, {})
                if isinstance(v, bool):
                    label = "yes" if v else "no"
                    bucket[label] = bucket.get(label, 0) + 1
                elif isinstance(v, list):
                    for item in v:
                        bucket[str(item)] = bucket.get(str(item), 0) + 1
                else:
                    bucket[str(v)] = bucket.get(str(v), 0) + 1
        out["details_installs"] = detail_installs
        out["details"] = {k: dict(sorted(v.items(), key=lambda kv: -kv[1])) for k, v in details.items()}
        return out

    def public_totals(self, week: str) -> dict[str, Any]:
        """Public totals: last complete week, release builds only, groups under PUBLIC_MIN_GROUP hidden."""
        with self.lock:
            rows = self._filtered(self._all_rows(), "release", "", "")
        week_rows = [r for r in rows if r["week"] == week]
        totals = self._totals(week, week_rows)
        if totals["installs"] < PUBLIC_MIN_GROUP:
            return {"week": week, "installs": 0, "note": f"fewer than {PUBLIC_MIN_GROUP} reporting installs"}
        public: dict[str, Any] = {"week": week, "installs": totals["installs"]}
        for key in (*BREAKDOWNS, "features"):
            if key == "channel":
                continue
            public[key] = {k: v for k, v in totals[key].items() if v >= PUBLIC_MIN_GROUP}
        return public

    def summary(self, today: dt.date, channel: str = "release", edition: str = "", version: str = "") -> dict[str, Any]:
        weeks = recent_weeks(today)
        with self.lock:
            all_rows = self._all_rows()
            first = dict(self.db.execute("SELECT id, first_week FROM installs").fetchall())
            since = (today - dt.timedelta(days=13)).isoformat()
            daily = self.db.execute(
                "SELECT day, outcome, n FROM daily WHERE day >= ? ORDER BY day", (since,)
            ).fetchall()
            last = self.db.execute("SELECT value FROM meta WHERE key = 'last_report'").fetchone()

        rows = self._filtered(all_rows, channel, edition, version)
        by_week: dict[str, list[dict[str, Any]]] = {w: [] for w in weeks}
        for r in rows:
            if r["week"] in by_week:
                by_week[r["week"]].append(r)

        per_week: list[dict[str, Any]] = []
        prev_ids: set[str] = set()
        for w in weeks:
            wrows = by_week[w]
            ids = {r["id"] for r in wrows}
            new = sum(1 for i in ids if first.get(i) == w)
            kept = len(ids & prev_ids) if prev_ids else 0
            per_week.append(
                {
                    "week": w,
                    "installs": len(ids),
                    "new": new,
                    "returning": len(ids) - new,
                    "kept_from_last_week": kept,
                    "last_week": len(prev_ids),
                }
            )
            prev_ids = ids

        this_week = self._totals(weeks[-1], by_week[weeks[-1]])
        last_complete = self._totals(weeks[-2], by_week[weeks[-2]])
        shown = last_complete if last_complete["installs"] else this_week

        # Version adoption over time: the top 6 versions plus "other"
        version_totals: dict[str, int] = {}
        for r in rows:
            version_totals[r["version"]] = version_totals.get(r["version"], 0) + 1
        top = sorted(version_totals, key=_version_key, reverse=True)
        shown_versions = top[:6]
        adoption = []
        for w in weeks:
            counts: dict[str, int] = {v: 0 for v in shown_versions}
            other = 0
            for r in by_week[w]:
                if r["version"] in counts:
                    counts[r["version"]] += 1
                else:
                    other += 1
            counts["other"] = other
            adoption.append({"week": w, "versions": counts})

        # Versions behind the newest seen in the selected filter
        rank = {v: i for i, v in enumerate(top)}
        behind = {"latest": 0, "1": 0, "2": 0, "3+": 0}
        for v, n in shown["version"].items():
            d = rank.get(v, 3)
            behind["latest" if d == 0 else "1" if d == 1 else "2" if d == 2 else "3+"] += n

        health: dict[str, dict[str, int]] = {}
        for day, outcome, n in daily:
            health.setdefault(day, {})[outcome] = n

        return {
            "generated": today.isoformat(),
            "filters": {
                "channel": channel or "all",
                "edition": edition,
                "version": version,
                "channels": sorted({r["channel"] for r in all_rows}),
                "editions": sorted({r["edition"] for r in all_rows}),
                "versions": sorted({r["version"] for r in all_rows}, key=_version_key, reverse=True),
            },
            "weeks": per_week,
            "installs_ever": len({r["id"] for r in rows}),
            "this_week": this_week,
            "last_complete_week": last_complete,
            "shown_week": shown["week"],
            "adoption": {"versions": [*shown_versions, "other"], "weeks": adoption},
            "latest_version": top[0] if top else "",
            "behind_latest": behind,
            "health": {
                "days": [{"day": d, **health[d]} for d in sorted(health)],
                "last_report": last[0] if last else "",
            },
        }


def _json(handler: BaseHTTPRequestHandler, status: int, data: Any, extra: dict[str, str] | None = None) -> None:
    body = json.dumps(data).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    for k, v in (extra or {}).items():
        handler.send_header(k, v)
    handler.end_headers()
    handler.wfile.write(body)


def _extract_cf_jwt(handler: BaseHTTPRequestHandler) -> str:
    header_tok = (handler.headers.get("Cf-Access-Jwt-Assertion") or "").strip()
    if header_tok:
        return header_tok
    cookie_hdr = handler.headers.get("Cookie") or ""
    if cookie_hdr:
        jar = SimpleCookie()
        try:
            jar.load(cookie_hdr)
        except Exception:
            return ""
        morsel = jar.get("CF_Authorization")
        if morsel and morsel.value:
            return morsel.value.strip()
    return ""


class _Quiet(BaseHTTPRequestHandler):
    timeout = 15  # a connection that stalls (sends a byte a minute) gives its thread back
    store: Store
    verifier: CfAccessVerifier
    server_version = "kiboto-health"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - no request log, ever
        return


class PublicHandler(_Quiet):
    def _refuse(self, status: int, error: str) -> None:
        self.store.count(reason_of(error), dt.date.today())
        _json(self, status, {"error": error})

    def do_POST(self) -> None:
        if self.path != "/v1/report":
            return _json(self, 404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = MAX_BODY_BYTES + 1
        if length < 0 or length > MAX_BODY_BYTES:  # -1 read until the sender closed: no limit at all
            return self._refuse(413, "too large")
        try:
            body = json.loads(self.rfile.read(length) or b"null")
        except (ValueError, UnicodeDecodeError):
            return self._refuse(400, "not JSON")
        row, error = validate(body)
        if error or row is None:
            return self._refuse(400, error or "bad field")
        if not self.store.add(row, dt.date.today(), time.time()):
            return self._refuse(429, "too many new installs")
        self.store.count("accepted", dt.date.today())
        self.send_response(204)
        self.end_headers()

    def do_GET(self) -> None:
        if self.path != "/v1/stats":
            return _json(self, 404, {"error": "not found"})
        week = iso_week(dt.date.today() - dt.timedelta(weeks=1))
        _json(
            self,
            200,
            self.store.public_totals(week),
            {"Cache-Control": "public, max-age=3600", "Access-Control-Allow-Origin": "*"},
        )


def _one(query: dict[str, list[str]], key: str, pattern: str, default: str = "") -> str:
    value = (query.get(key) or [default])[0]
    return value if re.fullmatch(pattern, value) else default


_ADMIN_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'none'"
)

_ADMIN_ASSETS = {
    "/stats.css": ("stats.css", "text/css; charset=utf-8"),
    "/stats.js": ("stats.js", "application/javascript; charset=utf-8"),
}

# Graceful no-op fallbacks when running standalone (outside kiboto.net Caddy, which serves real files from /srv)
_STANDALONE_FALLBACKS = {
    "/site.css": ("text/css; charset=utf-8", b"/* standalone mode: fallback tokens live in stats.css */\n"),
    "/fonts/fonts.css": ("text/css; charset=utf-8", b"/* standalone mode: system fonts */\n"),
    "/theme.js": (
        "application/javascript; charset=utf-8",
        b'(function(){try{var t=localStorage.getItem("kiboto-theme");if(t==="light"||t==="dark"){document.documentElement.dataset.theme=t;var m=document.querySelector("meta[name=\\"color-scheme\\"]");if(m)m.content=t;}}catch(e){}})();\n',
    ),
}


class AdminHandler(_Quiet):
    def _enforce_access(self) -> tuple[bool, dict[str, Any]]:
        via_cf_proxy = (self.headers.get("X-Kiboto-Stats-Proxy") or "").strip() == "cloudflare"
        must_verify = self.verifier.required or via_cf_proxy
        if not must_verify:
            return True, {}
        token = _extract_cf_jwt(self)
        ok, reason, claims = self.verifier.verify_token(token)
        if not ok:
            status = 503 if not self.verifier.configured else 401
            _json(
                self,
                status,
                {"error": "access_denied", "detail": reason},
                {"Cache-Control": "no-store"},
            )
            return False, {}
        return True, claims

    def _send_bytes(self, body: bytes, content_type: str, cache: str = "no-store") -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", _ADMIN_CSP)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        ok, claims = self._enforce_access()
        if not ok:
            return None
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/api/summary":
            q = urllib.parse.parse_qs(url.query)
            summary = self.store.summary(
                dt.date.today(),
                channel=_one(q, "channel", r"release|main|dev|all", "release"),
                edition=_one(q, "edition", r"os|companion|other|unknown"),
                version=_one(q, "version", r"[0-9A-Za-z.+-]{1,32}"),
            )
            summary["access"] = {
                "protected": bool(claims),
                "email": str(claims.get("email") or "") if claims else "",
            }
            return _json(self, 200, summary, {"Cache-Control": "no-store"})
        if url.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "dashboard.html"), "rb") as f:
                return self._send_bytes(f.read(), "text/html; charset=utf-8")
        if url.path in _ADMIN_ASSETS:
            fname, ctype = _ADMIN_ASSETS[url.path]
            with open(os.path.join(HERE, fname), "rb") as f:
                return self._send_bytes(f.read(), ctype, cache="no-cache")
        if url.path in _STANDALONE_FALLBACKS:
            ctype, payload = _STANDALONE_FALLBACKS[url.path]
            return self._send_bytes(payload, ctype, cache="no-cache")
        return _json(self, 404, {"error": "not found"})


def serve(data_dir: str, port: int, admin_port: int) -> None:
    store = Store(os.path.join(data_dir, "reports.db"))
    store.prune(dt.date.today())
    verifier = CfAccessVerifier.from_env()
    public = ThreadingHTTPServer(("0.0.0.0", port), type("P", (PublicHandler,), {"store": store, "verifier": verifier}))
    admin = ThreadingHTTPServer(
        ("0.0.0.0", admin_port), type("A", (AdminHandler,), {"store": store, "verifier": verifier})
    )
    threading.Thread(target=admin.serve_forever, daemon=True, name="admin").start()

    def daily() -> None:
        while True:
            time.sleep(86400)
            store.prune(dt.date.today())

    threading.Thread(target=daily, daemon=True, name="prune").start()
    mode = (
        "cf-access-required"
        if verifier.required
        else ("cf-access-ready" if verifier.configured else "cf-access-pending")
    )
    print(f"kiboto-health: public :{port}, admin :{admin_port}, auth={mode}, data {data_dir}", flush=True)
    public.serve_forever()


if __name__ == "__main__":
    serve(
        os.environ.get("DATA_DIR", "/data"),
        int(os.environ.get("PORT", "8090")),
        int(os.environ.get("ADMIN_PORT", "8091")),
    )
