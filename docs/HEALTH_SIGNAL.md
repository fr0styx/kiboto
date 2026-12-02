# Anonymous health report

An anonymous, once-a-week report that tells the project which versions, platforms and features
are in use, so fixes and testing go where people are. **It is on by default** and can be turned
off at any time in Settings, under General: **Help improve Kiboto**. Turning it off forgets the
random install id. The card shows the exact report that is sent.

## What is sent

One small JSON object a week, for example:

```json
{
  "schema": 1,
  "id": "3f9c0d2a6b1e4f7a8c5d9e0b1a2c3d4e",
  "version": "1.10.3",
  "platform": "unraid",
  "arch": "x86_64",
  "variant": "full",
  "edition": "companion",
  "drives": "5-8",
  "features": ["containers", "ups"]
}
```

| Field | Meaning |
|---|---|
| `id` | random, made when you turn the report on; not derived from the machine; forgotten when you turn it off |
| `version` | the Kiboto version |
| `platform` | the storage platform: `unraid`, `truenas`, `proxmox`, `generic_linux`, … |
| `arch` | the processor type, e.g. `x86_64`, `aarch64` |
| `variant` | `full` or `core` image |
| `edition` | `os` on Kiboto OS, `companion` for the container, `other` for anything else |
| `drives` | a range: `0`, `1-2`, `3-4`, `5-8`, `9-16`, `17+` |
| `features` | from a fixed list: `containers`, `backups`, `ups`, `lcd`, `leds`, `ai`, `vms`, `sso` |

Never sent: hostname, IP addresses (the receiver does not store them), user or share names,
file names or paths, disk models or serial numbers, logs, settings.

The receiver keeps one row per install per week, refuses any other field, deletes rows after
26 weeks, and publishes only totals for the last complete week at `/v1/stats`.

## Where the reports go

To `https://kiboto.net/v1/report`, the project's own receiver
([tools/health-signal-receiver](../tools/health-signal-receiver/README.md)): a small program on
the server that hosts the website, behind its reverse proxy. It stores what is listed above and
nothing about the sender: no IP address, header or request log.

- **For everyone:** `https://kiboto.net/v1/stats` gives the totals for the last complete week.
- **For the maintainers:** a dashboard with installs per week (and how many were new) over 26
  weeks and what they run. It answers only on the maintainers' home network, never through the
  website, so it needs no password and cannot be found from the internet.

An install can send its report to its own receiver instead with `HEALTH_SIGNAL_URL`.

`tools/health-signal-worker/` is the same receiver as a Cloudflare Worker with a D1 database, for
anyone who would rather run it there; Kiboto does not use it.
