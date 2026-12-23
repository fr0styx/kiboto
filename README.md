<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/kiboto-lockup-on-dark.svg">
    <img src="docs/img/kiboto-lockup.svg" width="280" alt="Kiboto">
  </picture>
  <p><strong>The operating system for your home NAS.</strong> Files, apps, virtual machines, backups and hardware from one web desktop, with Kib, a private assistant that knows what's in your files.</p>
  <p>
    <a href="https://github.com/fr0styx/kiboto/releases"><img src="https://img.shields.io/github/v/release/fr0styx/kiboto?include_prereleases&color=0a7a70&style=flat-square" alt="Latest release"></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0a7a70.svg?style=flat-square" alt="MIT license"></a>
    <img src="https://img.shields.io/badge/Runs%20on-Unraid%20%7C%20Linux%20%7C%20Docker-f2a93b?style=flat-square" alt="Runs on Unraid, Linux and Docker">
    <img src="https://img.shields.io/badge/Status-Beta-f2a93b?style=flat-square" alt="Beta">
  </p>
  <p><a href="https://kiboto.net">kiboto.net</a> · <a href="docs/FEATURES.md">Features</a> · <a href="docs/INSTALLATION.md">Install</a> · <a href="CHANGELOG.md">What's new</a></p>
  <img src="docs/img/ui-screenshot.png" width="90%" alt="The Kiboto web desktop with Files open on a photo folder and the Start menu open">
</div>

Kiboto comes in two editions. **Kiboto Companion** is a container on the system you already have
(Unraid, TrueNAS SCALE, Proxmox, FygoOS, UGOS, ZettOS or any Linux with Docker). **Kiboto OS**, in beta,
is the whole system of the machine, installed from a USB stick on Debian 13. Check the
[hardware matrix](docs/HARDWARE_MATRIX.md) for physical test results before installing Kiboto OS.
Available fan, screen and light bar controls depend on the machine. [Which edition to choose](docs/CHOOSE_AND_MOVE.md).

<img src="docs/img/kib-found.svg" width="64" align="right" alt="Kib">

**Meet Kib.** Ask Kib finds your documents, photos and scans by what is in them, privately and in five
languages, and answers with the files it used. Kib runs on the NAS: your files and their index stay there,
and web search is off until you turn it on. No account, no subscription. How well it finds things is
measured on a public test set ([search quality](docs/SEARCH_QUALITY.md)); what it may and may not do is
written down and tested ([safe AI](docs/SAFE_AI.md)).

## What you get

- **Ask Kib**: questions over your own files in five languages, on the NAS's GPU or NPU, with the files it
  used; AI clients such as Claude and Cursor can use it over MCP.
- **Files**: windows with share links, "send me files" links and Trash; a picture
  viewer for HEIC and camera RAW with lossless turns and marks kept in XMP files; a video player with every
  sound track and subtitle, and "Continue watching".
- **Apps**: 190 tested one-click apps, Docker Compose stacks, safe updates that go back on their own, and
  per-app access: home only, your private network, or a public link behind Kiboto's sign-in.
- **Storage and Drive Health**: ZFS, Btrfs, mdadm and Unraid arrays; a 0–100 score and risk for each drive,
  a full check for new drives, and sleeping drives stay asleep.
- **Backup**: snapshots with file restore, encrypted off-site backup, a second Kiboto box that ransomware
  can't wipe, and a recovery kit that brings back a whole box.
- **Family**: accounts with roles, private folders, kid accounts with sign-in hours, passkeys, and one
  passkey sign-in for the family's apps.
- **Machines**: KVM with UEFI and TPM 2.0, live snapshots, backups of running VMs and a console in
  the browser.
- **Power and hardware**: Wake-on-LAN, a start and shutdown schedule, UPS safe shutdown, fan curves and the
  front screen; alerts by e-mail, Telegram, Discord, ntfy and more.
- **From anywhere and safe**: Tailscale from a QR code, a ransomware guard, signed updates that roll back
  on their own, an installable phone app, and English, German, French, Spanish and Chinese.

Everything, edition by edition: [FEATURES.md](docs/FEATURES.md).

## Quick start

This installs Kiboto Companion. For Kiboto OS see [KIBOTO_OS.md](docs/KIBOTO_OS.md).

```bash
mkdir -p kiboto && cd kiboto
curl -fsSLO https://raw.githubusercontent.com/fr0styx/kiboto/main/docker-compose.linux.yml
docker compose -f docker-compose.linux.yml up -d
```

Open `http://<server-ip>:8082` and sign in as `admin`. There is no default password: Kiboto makes a
first-time password and saves it as `initial-admin-password` in the data folder, readable by root only,
unless you set `WEB_PASSWORD`. You choose your own at first sign-in. On Unraid use
[`unraid/kiboto.xml`](unraid/kiboto.xml) and [`unraid/kiboto-docker.xml`](unraid/kiboto-docker.xml); every
platform is in the **[installation guide](docs/INSTALLATION.md)**.

The install file starts a second small container, `kiboto-docker`, which holds the host's Docker socket so
Kiboto's own container has none. It lets Kiboto make only the Docker calls it needs and logs every
container made with host access. Kiboto can still run apps with host access, so it stays root-equivalent
on the host: treat its web page like an SSH login ([SECURITY.md](SECURITY.md)).

## Updates

The image is `ghcr.io/fr0styx/kiboto`, signed in CI. Kiboto checks the signature before it installs an
update and keeps the previous version until the new one is healthy.

| Tag | What it is |
|---|---|
| `latest` | Stable: every release, once its install checks have passed. The default. |
| `preview` | Once a day, the newest change on `main` that passed every check, the install tests included. |
| `edge` | Every change on `main` that passes CI, for testers. |
| `…-core` | Any of the above without virtual machines, Chromium or ZFS: a smaller image. |

Choose the channel in Settings → System → Updates (Kiboto remembers it for every browser) or with
`UPDATE_CHANNEL`. An install made before the product's rename still pulls the image under its earlier name
until Kiboto 2.2; Kiboto's own updater moves it. How releases are made: [RELEASING.md](docs/RELEASING.md).

## Documentation

| | Guides |
|---|---|
| **Start** | [Install](docs/INSTALLATION.md) · [Kiboto OS](docs/KIBOTO_OS.md) · [Which edition](docs/CHOOSE_AND_MOVE.md) · [Features](docs/FEATURES.md) · [Every setting](docs/CONFIGURATION.md) |
| **Everyday** | [Files](docs/FILES.md) · [Shared folders](docs/SHARED_FOLDERS.md) · [Apps](docs/APPS.md) · [People](docs/PEOPLE.md) · [Notifications](docs/NOTIFICATIONS.md) · [Glossary](docs/GLOSSARY.md) |
| **Storage and backup** | [Storage and Drive Health](docs/STORAGE.md) · [Backup](docs/BACKUP.md) · [Backup guide](docs/BACKUP_GUIDE.md) · [Open a backup without Kiboto](docs/OPEN_A_BACKUP.md) · [Tiering](docs/TIERING.md) · [High availability](docs/HA.md) · [iSCSI](docs/ISCSI.md) |
| **Machine** | [Power](docs/POWER.md) · [Hardware](docs/HARDWARE.md) · [Network](docs/NETWORK.md) · [Virtual machines](docs/VMS.md) · [Scripts](docs/SCRIPTS.md) · [SNMP](docs/SNMP.md) · [Home Assistant](docs/HOME_ASSISTANT.md) · [Several boxes](docs/BOXES.md) |
| **Access** | [Away from home](docs/REMOTE_ACCESS.md) · [Reverse proxy](docs/REVERSE_PROXY.md) · [Passkeys](docs/PASSKEYS.md) · [Family sign-in](docs/FAMILY_SIGNIN.md) · [SSO](docs/SSO.md) |
| **Kib** | [Kib](docs/KIB.md) · [Ask Kib and search](docs/RAG.md) · [Search quality](docs/SEARCH_QUALITY.md) · [Safe AI](docs/SAFE_AI.md) · [MCP](docs/MCP.md) |
| **Trust** | [Privacy](docs/PRIVACY.md) · [Security policy](SECURITY.md) · [Threat model](docs/THREAT_MODEL.md) |
| **Build** | [Architecture](docs/ARCHITECTURE.md) · [REST API](docs/API.md) · [Hardware protocol](docs/HARDWARE_PROTOCOL.md) · [Design records](docs/adr) · [Brand](docs/BRAND.md) · [Translating](docs/TRANSLATING.md) |

## Development

The backend is FastAPI with SQLite; the frontend is plain JavaScript modules built with Vite.

```bash
npm install && npm run build      # frontend into static/
npm test                          # frontend tests (Vitest)
docker compose -f docker-compose.dev.yml --profile test run --rm kiboto-test   # backend tests (pytest)
```

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request, and [AGENTS.md](AGENTS.md) for the
project's rules.

## Credits

- [torharrington/zettlab-display](https://github.com/torharrington/zettlab-display): early framebuffer layouts for the Zettlab front screen.
- [henryxwong/zettlab-ubuntu](https://github.com/henryxwong/zettlab-ubuntu): reverse engineering of the Zettlab fan, LED and register interfaces.
- [GeoNames](https://www.geonames.org/): offline town names for photos from their GPS position ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); see backend/geodata).
- [Pocket ID](https://pocket-id.org): the passkey sign-in provider behind family sign-in.

## License

[MIT](LICENSE)
