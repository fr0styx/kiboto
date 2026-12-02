# Anonymous health report

An anonymous, once-a-week report that tells the project which versions, platforms and features
are in use, so fixes and testing go where people are. It has two levels, both turned on and off in
Settings, under General: **Help improve Kiboto**. The card shows exactly what each level sends.

- **The basic report is on by default.** Turning it off forgets the random install id (and turns
  the usage details off too).
- **The usage details are off** until someone turns them on.

The first report goes out once Kiboto has run for a day (counted from its first start) and has
read its hardware once, so a machine that only runs for a test never sends. `HEALTH_SIGNAL=off`
switches the report off for an install outright, whatever the card says; the project's tests and
CI machines set it.

## What is sent

The basic report, once a week:

```json
{
  "schema": 2,
  "id": "3f9c0d2a6b1e4f7a8c5d9e0b1a2c3d4e",
  "version": "2.1.2",
  "channel": "release",
  "platform": "generic_linux",
  "arch": "x86_64",
  "variant": "full",
  "edition": "os",
  "age": "1-4w",
  "drives": "3-4"
}
```

| Field | Meaning |
|---|---|
| `id` | random, made before the first report; not derived from the machine; forgotten when you turn the report off |
| `version` | the Kiboto version |
| `channel` | how this build was made: `release` (a version), `main` (the main branch) or `dev` (a checkout) |
| `platform` | the storage platform: `unraid`, `truenas`, `proxmox`, `generic_linux`, … |
| `arch` | the processor type, e.g. `x86_64`, `aarch64` |
| `variant` | `full` or `core` image |
| `edition` | `os` on Kiboto OS, `companion` for the container, `other` for anything else |
| `age` | how long this install has run: `0-1w`, `1-4w`, `1-6m`, `6m+` |
| `drives` | a range: `0`, `1-2`, `3-4`, `5-8`, `9-16`, `17+` |

With the usage details on, these are added:

```json
{
  "features": ["backups", "containers", "ups"],
  "from_version": "2.1.1",
  "language": "de",
  "ram": "16-32",
  "cpu_cores": "5-8",
  "gpu": "intel",
  "npu": false,
  "pools": "1",
  "pool_fs": ["zfs"],
  "encrypted": true,
  "capacity": "4-16",
  "shares": ["nfs", "smb"],
  "apps": "1-5",
  "catalog": ["immich", "jellyfin"],
  "ai": "ollama",
  "users": "2-5",
  "secure_boot": "on",
  "tpm": true,
  "boot_copies": true
}
```

| Field | Meaning |
|---|---|
| `features` | from a fixed list: `containers` (apps installed from Kiboto), `backups`, `ups`, `lcd`, `leds`, `ai`, `vms`, `sso` |
| `from_version` | the version that ran before the last update (empty when there was none) |
| `language` | the language alerts are written in: `en`, `de`, `es`, `fr`, `zh` |
| `ram` | memory in GB: `0-4`, `4-8`, `8-16`, `16-32`, `32+` |
| `cpu_cores` | `1-2`, `3-4`, `5-8`, `9-16`, `17+` |
| `gpu` | the graphics maker: `none`, `intel`, `amd`, `nvidia`, `other`; `npu`: whether there is one |
| `pools` | how many: `0`, `1`, `2-3`, `4+`; `pool_fs`: their file systems; `encrypted`: whether any is |
| `capacity` | their size in TB: `0-1`, `1-4`, `4-16`, `16-64`, `64+` |
| `shares` | the sharing protocols in use: `smb`, `nfs`, `webdav`, `sftp`, `iscsi` |
| `apps` | how many apps Kiboto installed: `0`, `1-5`, `6-15`, `16-40`, `41+` |
| `catalog` | which of them are from Kiboto's own catalog, by its public id; apps added another way are counted, never named |
| `ai` | the AI server kind: `none`, `ollama`, `ovms`, `external` |
| `users` | how many people have an account: `1`, `2-5`, `6-20`, `21+` |
| `secure_boot`, `tpm`, `boot_copies` | Kiboto OS only: Secure Boot `on`/`off`/`waiting`, whether there is a TPM, whether copies of the system are kept |

Everything is read from what Kiboto already has in memory or in its own small settings files: no
drive is woken and nothing else is asked over the network.

Never sent: hostname, IP addresses (the receiver does not store them), user or share names,
file names or paths, disk models or serial numbers, logs, settings.

The receiver keeps one row per install per week, refuses any other field or value, deletes rows
after 26 weeks, and publishes only totals for the last complete week at `/v1/stats`: release builds
only, with any group of fewer than five installs left out.

## Where the reports go

To `https://kiboto.net/v1/report`, the project's own receiver
([tools/health-signal-receiver](../tools/health-signal-receiver/README.md)): a small program on
the server that hosts the website, behind its reverse proxy. It stores what is listed above and
nothing about the sender: no IP address, header or request log.

- **For everyone:** `https://kiboto.net/v1/stats` gives the totals for the last complete week.
- **For the maintainers:** a dashboard with active installs per week (new and returning), versions
  per week, how many were kept from the week before, how far behind the newest version installs
  are, what they run (as shares of the installs that sent it), and how many reports the receiver
  took and refused each day (by a fixed reason; never what was sent). It answers only on the maintainers' home network, never through the
  website, so it needs no password and cannot be found from the internet.

An install can send its report to its own receiver instead with `HEALTH_SIGNAL_URL`.

`tools/health-signal-worker/` is the same receiver as a Cloudflare Worker with a D1 database, for
anyone who would rather run it there; Kiboto does not use it.
