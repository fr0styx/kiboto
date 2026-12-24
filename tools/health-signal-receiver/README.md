# Health signal receiver

The receiver for Kiboto's anonymous weekly report ([docs/HEALTH_SIGNAL.md](../../docs/HEALTH_SIGNAL.md)).
Python's standard library and SQLite, no dependencies. It is what `https://kiboto.net/v1/report`
runs on.

| Listener | Paths | Who reaches it |
|---|---|---|
| public (`PORT`, 8090) | `POST /v1/report`, `GET /v1/stats` | the internet, through the website's reverse proxy |
| admin (`ADMIN_PORT`, 8091) | `GET /` (dashboard), `GET /stats.css`, `GET /stats.js`, `GET /api/summary` | maintainers only: either behind Cloudflare Zero Trust Access (with origin RS256 JWT verification) or on a private home/VPN address |

Kept per report: the random install id, the ISO week and the allow-listed fields (schema 1 from
Kiboto before 2.1.2, schema 2 since); one row per install per week; 26 weeks. The first week each
id was seen is kept beside it, so "new" means new. No IP address, header or request log is kept:
only a count per day of reports taken and refused, by a fixed reason. New installs are capped per
hour (`NEW_INSTALLS_PER_HOUR`) so a flood cannot fill the disk.

An older database is brought up to date in place when the receiver starts (new columns, the
first-week table filled from the rows it has); nothing is lost and old rows count as schema 1.

## Running it beside a website (with Cloudflare Access)

```yaml
services:
  health:
    image: python:3.12-slim
    user: "99:100"
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    command: ["python", "-u", "/app/receiver.py"]
    environment:
      DATA_DIR: /data
      PORT: "8090"
      ADMIN_PORT: "8091"
      CF_ACCESS_REQUIRED: "1"
      CF_ACCESS_ISSUER: "https://example.cloudflareaccess.com"
      CF_ACCESS_AUD: "<application-audience-tag>"
      CF_ACCESS_JWKS_PATH: "/data/cf-access-jwks.json"
    volumes: ["./health:/app:ro", "./health-data:/data"]
    networks: [edge]
```

1. **Reverse proxy (Caddy):**
   - Route `/v1/report` and `/v1/stats` on the main site to `health:8090` and strip `X-Forwarded-For`, `Cf-Connecting-Ip`, and similar headers.
   - Route your private telemetry subdomain (e.g. `stats.example.com`) to `health:8091` with `header_up X-Kiboto-Stats-Proxy cloudflare` while keeping `Cf-Access-Jwt-Assertion` / `Cookie` intact and stripping visitor IP headers. Serve shared site stylesheets/fonts/icons from the site root if desired (standalone mode falls back gracefully).
2. **Origin JWT verification without container egress:**
   - Sync `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs` on the host to `./health-data/cf-access-jwks.json`. The `health` container stays completely network-isolated (`internal: true`) and verifies every `Cf-Access-Jwt-Assertion` RS256 signature, issuer, audience, and expiry in pure Python stdlib arithmetic (failing closed with `401` / `503` on any missing, invalid, or expired token).

The dashboard matches the `kiboto.net` design system (light and dark mode, strict CSP with zero inline scripts, interactive 26-week charts, build/edition/version filters, JSON snapshot export, and 14-day receiver health metrics). `/v1/stats` gives the public totals: release builds only, no group of fewer than five installs.
