# Health signal receiver

The receiver for Kiboto's opt-in anonymous weekly report ([docs/HEALTH_SIGNAL.md](../../docs/HEALTH_SIGNAL.md)).
Python's standard library and SQLite, no dependencies. It is what `https://kiboto.net/v1/report`
runs on.

| Listener | Paths | Who reaches it |
|---|---|---|
| public (`PORT`, 8090) | `POST /v1/report`, `GET /v1/stats` | the internet, through the website's reverse proxy |
| admin (`ADMIN_PORT`, 8091) | `GET /` (dashboard), `GET /api/summary` | the maintainers only: publish it on a home or VPN address, never through the proxy |

Kept per report: the random install id, the ISO week and the allow-listed fields; one row per
install per week; 26 weeks. No IP address, header or request log is kept. New installs are
capped per hour (`NEW_INSTALLS_PER_HOUR`) so a flood cannot fill the disk.

## Running it beside a website

```yaml
services:
  health:
    image: python:3.12-slim
    user: "99:100"
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    command: ["python", "-u", "/app/receiver.py"]
    environment: { DATA_DIR: /data, PORT: "8090", ADMIN_PORT: "8091" }
    volumes: ["./health:/app:ro", "./health-data:/data"]   # receiver.py and dashboard.html; the database
    networks: [edge, admin]          # edge: the reverse proxy's network; admin: only for the published port
    ports: ["<home address>:8091:8091"]
```

Reverse proxy (Caddy): send `/v1/report` and `/v1/stats` to `health:8090` and strip
`X-Forwarded-For`, `Cf-Connecting-Ip` and similar headers on the way. Nothing else under the
site reaches the receiver, so the dashboard is never public. Block new outgoing connections
from the admin network in the firewall: the receiver never needs to start one.

The dashboard shows installs per week (and how many were new) for 26 weeks, and for the last
complete week: versions, platforms, editions, processors, image variants, drive ranges and
features in use.
