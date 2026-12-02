# Health signal receiver

The receiver for Kiboto's anonymous weekly report ([docs/HEALTH_SIGNAL.md](../../docs/HEALTH_SIGNAL.md)).
Python's standard library and SQLite, no dependencies. It is what `https://kiboto.net/v1/report`
runs on.

| Listener | Paths | Who reaches it |
|---|---|---|
| public (`PORT`, 8090) | `POST /v1/report`, `GET /v1/stats` | the internet, through the website's reverse proxy |
| admin (`ADMIN_PORT`, 8091) | `GET /` (dashboard), `GET /api/summary` | the maintainers only: publish it on a home or VPN address, never through the proxy |

Kept per report: the random install id, the ISO week and the allow-listed fields (schema 1 from
Kiboto before 2.1.2, schema 2 since); one row per install per week; 26 weeks. The first week each
id was seen is kept beside it, so "new" means new. No IP address, header or request log is kept:
only a count per day of reports taken and refused, by a fixed reason. New installs are capped per
hour (`NEW_INSTALLS_PER_HOUR`) so a flood cannot fill the disk.

An older database is brought up to date in place when the receiver starts (new columns, the
first-week table filled from the rows it has); nothing is lost and old rows count as schema 1.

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

The dashboard shows, for 26 weeks, active installs per week (new and returning), versions per
week, how many installs were kept from the week before and how far behind the newest version
they are; for the last complete week what they run, as shares of the installs that sent it (the
usage details only from installs that turned them on); and the receiver's own counts of reports
taken and refused. It filters by build channel (releases by default, main builds and checkouts
apart), edition and version. `/v1/stats` gives the public totals: release builds only, no group of
fewer than five installs.
