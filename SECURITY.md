# Security Policy

## Supported versions

| Version | Supported |
| ------- | --------- |
| 2.1.x | ✅ The newest release |
| 2.0.x | ❌ Update to 2.1: fixes come only in new releases |
| 1.x | ❌ Update to 2.1: versions before 1.9.2 have known critical issues. |

Security fixes come in the next patch release, which goes to Stable (`:latest` / `:stable`) as soon as its checks pass. The `:edge` channel follows `main` and may contain unreleased fixes.

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Report privately through GitHub: **Security → Report a vulnerability** on
[fr0styx/kiboto](https://github.com/fr0styx/kiboto/security/advisories/new).
Include the version, how the container is deployed (Unraid template, Compose, `docker run`), and steps to reproduce.

What to expect:

- An acknowledgement within **3 days**.
- An assessment and a planned fix date within **10 days**.
- A fix released as a patch version, with a GitHub Security Advisory crediting you (unless you prefer not to be named).
- We ask that you give us **90 days**, or until a fix is released if sooner, before disclosing publicly.

## Scope

In scope: the Kiboto web app and API, the WebDAV/SFTP services it runs, the in-app updater, and the published container images; on a machine Kiboto runs, also what is listed under "A machine Kiboto runs" below.

Out of scope: vulnerabilities in the host OS (on a machine Kiboto runs, Debian's own packages), Docker itself, or third-party containers that Kiboto manages; issues that need an already-compromised admin account; denial of service from the local network by volume alone.

## Hardening recommendations

See [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) for what Kiboto defends against and what it doesn't.


- Change the initial `admin` password on first login (1.9.2 and later enforce this).
- Don't publish the web UI (port 8082) or WebDAV (port 8084) to the internet; use a VPN or a reverse proxy with its own authentication.
- Leave WebDAV off unless you need it. Give WebDAV users their own accounts.
- Mount the Docker socket only into the kiboto-docker container, never into Kiboto's own, and never `chmod 666` it. Kiboto reaches Docker through that container's allow-list proxy (see below).
- Keep the appdata folder private: it holds the session-signing key and password hashes.
- HTTPS is built in: the web port serves https:// with a certificate from this NAS's own certificate
  authority (made at the first start, kept in the appdata folder's `tls/local`). The authority is
  limited by name constraints to home-network names and addresses (.local, .lan, .internal,
  home.arpa, localhost, the machine's own name; private, link-local and loopback addresses), so a
  device that trusts it trusts it for this NAS only, never for a site on the internet, even if its key
  were taken. HSTS is sent only for names with a publicly trusted certificate (Let's Encrypt, a proxy),
  never for the machine's own names: a browser that has not trusted the authority yet could otherwise
  not get past its warning. Trust it on your devices from Settings, Away from home.

## Encryption at rest for AI data

Set `KIBOTO_DATA_KEY` (16 or more characters, for example from `openssl rand -base64 32`)
in the container settings, or point `KIBOTO_DATA_KEY_FILE` at a file holding it (a Docker
secret, for example), to encrypt the AI search index (`rag_index.db`, which holds the
text of indexed files) and the AI chat history (`ai_conversations.db`) with SQLCipher
(AES-256, per-page HMAC).

- Keep the key outside the data folder: the Unraid template variable lives on the flash
  drive, and with compose use `.env` or a secret store. Then a copy of the data folder
  (config backups, pre-update snapshots, the appdata share, a replicated or stolen cache
  drive) cannot be read without it.
- Under systemd, a credential named `kiboto-data-key` is read as well, so on a dedicated
  machine the key can be sealed to its TPM with `systemd-creds` and
  `LoadCredentialEncrypted=kiboto-data-key:...`; it then unlocks itself at boot.
- Keep a copy in a password manager. Without it the chat history is lost and the index
  must be rebuilt from your files.
- The first start with a key converts the existing files: the chat history at startup,
  the index in the background (AI search waits until it finishes). The plain-text
  pages are not wiped from the disk, so on an SSD set the key before indexing much, or
  rebuild the index afterwards.
- If the key is removed or changed, the encrypted files stay closed and the AI features
  that need them say so; nothing is deleted. Config backups keep the chat history
  encrypted, so restoring one needs the same key.
- Other settings files are protected by file permissions (mode 600) and the TOTP seeds by
  their own AES-256-GCM sealing.

## Ransomware guard and blocked addresses

**Ransomware guard** (Security → Ransomware guard, on by default). It watches changes
made through Kiboto: the file manager, uploads and WebDAV. With **guard files** turned
on, it also places `!Kiboto-guard-file.docx` in each share and checks it every 30
seconds, which catches attacks over SMB and NFS too. It reacts to:

- 150 renames or permanent deletes in 60 seconds from one user or address
  (moving files to the Recycle Bin doesn't count);
- 10 files renamed to known ransomware extensions, or ransom notes written, in 60
  seconds;
- a guard file that changed or disappeared.

It then freezes writes: the file manager and WebDAV answer 423, Kiboto's own Samba
shares turn read-only, and the SFTP service stops. Next it snapshots pools where
Kiboto manages snapshots (Btrfs and ZFS on generic Linux; on Unraid, snapshots are
Unraid's job), blocks the source address for 24 hours, and sends a critical alert to
every notification channel. Unraid's own SMB shares aren't changed: use guard files
for early warning there. An admin lifts the freeze under Security.

**Blocked addresses.** An address with 20 failed sign-ins (web, the WebDAV portal, a
WebDAV client, or SMB on a machine Kiboto runs) in 15 minutes is blocked for an hour. Blocked addresses get 403 from the web
app and from WebDAV (port 8084 and /webdav), their SFTP connections are closed before any
sign-in, and Kiboto's Samba denies them. rclone serves WebDAV and SFTP on loopback ports
only; Kiboto answers on 8084 and the SFTP port and passes each request on, so the
addresses clients use stay the same (SEC-34). SFTP sign-ins are counted per account, which
is locked after repeated failures (shared with WebDAV), not per address. Every wrong SFTP
password reaches that count, also right after a good sign-in: Kiboto ships its own rclone, one
pinned version from rclone's releases checked against the makers' signed checksums when the image
is built, and SFTP refuses to start with an rclone older than 1.75, which answered such passwords
from its own cache without asking Kiboto. Loopback and the networks in `KIBOTO_TRUSTED_IPS`
(comma-separated, for example `192.168.1.10,10.0.0.0/24`) are never blocked. If you
lock yourself out, run
`docker exec kiboto python3 -m backend.services.ip_block --unblock <address>`.

## Privileges and root-equivalent roles

Kiboto runs as root in its container with raw-disk and hardware access, because it
reads SMART data, drives the fans and LCD, mounts disks and runs VMs. Treat the web UI
like an SSH login to the host.

**Docker API proxy.** The app doesn't use the Docker socket directly. A separate
process (`backend/docker_proxy.py`) forwards only the Docker API calls the app needs
and refuses everything else (swarm, plugins, secrets, image build/load/import,
commit, export). Creating a container with host-level access (privileged, host PID,
IPC or network namespace, dangerous capabilities, raw block devices, bind mounts of
`/`, `/etc`, `/boot`, `/dev`, `/var`, the Docker socket or Kiboto's own data folder,
or a volume that binds one of them) is allowed only from flows you confirm: installing
a built-in app after its security review, and the updater. Recreating a container keeps
the access it already had; a change that adds host access, or runs a different image
with it, needs an administrator and a confirmation. Each one is logged to
`data/docker-proxy-audit.log`. Set `KIBOTO_DOCKER_PROXY=off` to bypass the proxy.

In the Companion's install files (`docker-compose.yml`, `docker-compose.linux.yml`, the Unraid
templates) that process runs in a container of its own, `kiboto-docker`, and only that container
has the host's Docker socket; Kiboto's container reaches Docker through the proxy's socket in
`/run/kiboto-docker`. Its log of containers made with host access is kept in its own volume and
printed to `docker logs kiboto-docker`, where Kiboto can't change it. What remains, plainly: the
"confirmed flows" above are Kiboto's own code, so whoever controls Kiboto (an attacker inside the
web process, or any administrator) can still ask for a container with host access and become root
on the host. Kiboto's own container also keeps raw disks, `/dev` and `SYS_ADMIN`. The separate
container narrows what Kiboto can do with Docker and keeps a record Kiboto can't rewrite; it is
not a sandbox. An install made before keeps the socket in Kiboto's container until it is moved
(docs/INSTALLATION.md, "Docker access").

The Companion asks no administrator password before it starts an app with host powers or opens a
terminal into one; Kiboto OS does ask (see "A machine Kiboto runs" below). This is on purpose: on
the Companion the host's own Docker page can already start the same kind of app with no password,
so the step would add a prompt without closing anything.

**Kiboto's own data folder** (`users.db`, `secret.key`, backup settings) can't be
opened, listed, copied, shared or served over WebDAV and SFTP by anyone, even when the
host shows it inside a shared folder (on Unraid, `/mnt/user/appdata/kiboto`).

The proxy narrows what a bug in the web app can do through Docker. It is not a
sandbox: the web process itself still runs as root.

**Root-equivalent permissions.** Anyone holding one of these can gain root on the
host, so give them only to people you'd give the root password:

| Permission | Built-in role | Why |
| ---------- | ------------- | --- |
| `*` | Administrator | Everything below |
| `containers:*`, `containers:manage`, `containers:exec` | App manager | Can run a container with host mounts, or a shell in one |
| `vms:manage` | (custom) | Can pass disks and PCI/USB devices to a VM |
| `storage:admin` | Storage admin | Raw disk access: format, mount and wipe |
| `system:config` | (custom) | Network, services and updates |
| `users:write` | (custom) | Creates and changes accounts, but only with roles whose permissions its holder has |

A Storage admin can also destroy data without gaining root. `shares:manage` reads and
changes every file in the shared folders. Backup manager, Family member, Viewer, Kid and Guest
aren't root-equivalent.

**API tokens** say what they may do when they're created, and never do more than their
owner's current role allows: demoting someone shrinks their tokens at once. An admin
resetting someone's password also revokes that person's tokens and passkeys. A token ends after
at most a year (90 days by default) unless it is used; a token in use renews itself.

**WebDAV** always asks for a Kiboto account. Only an administrator can change its
settings, with a confirmation, and its shared folder must be inside the storage pool.

## Past advisories

| Version fixed | Issue | Severity |
| ------------- | ----- | -------- |
| 1.9.2 | Disabled, deleted or revoked users' sessions became superadmin sessions (SEC-01) | Critical |
| 1.9.2 | Archive extraction could write files outside the destination via links (SEC-03) | High |
| 1.9.2 | Uploaded HTML/SVG files ran script in the app's origin (SEC-05) | High |
| 1.9.2 | Default password change was not enforced; no re-authentication to change a password (SEC-23, SEC-13) | High |
| 1.9.2 | The AI assistant could restart/stop containers and change fans without confirmation (AI-01) | Medium |

## A machine Kiboto runs (preview)

On a Debian 13 machine set up from Kiboto's install image or its `install.sh`, Kiboto is the
machine's own service instead of a container. What changes for security:

- **Supported:** the newest release only, while this is a preview. Install it on a machine whose
  disks hold nothing you need.
- **In scope as well:** `install.sh`, the install image (`packaging/image`), the update and the way
  back on such a machine, and the settings Kiboto writes to the machine (Samba, NFS, the network,
  the firewall, its services). Bugs in Debian's own packages go to Debian.
- **Who fixes what:** Debian fixes the base (kernel, drivers, system packages, through `apt`);
  Kiboto fixes Kiboto and how it drives the machine. Kiboto holds ZFS at the version it was
  tested with; everything else, the kernel and Docker included, takes Debian's security updates,
  which the machine installs by itself every day unless the switch on the Updates card turns
  that off.
- **What is checked:** the install image is built from Debian's netinst image only after its
  checksum file is verified against Debian's CD signing key. `install.sh` and every update
  install only an image this project's CI signed **for a release** (a version tag, signed only
  after the install, update and Secure Boot checks pass and the owner approves it in CI), named
  by its digest; anything else is removed again and
  nothing changes. A push to the main branch alone cannot sign what such a machine installs.
  `KIBOTO_ACCEPT_MAIN_BUILDS=1` in `/etc/kiboto/kiboto.env` lets a test machine take main builds.

Hardening on such a machine:

- Choose your password at the first sign-in (the one-time code is on the machine's screen and in
  its SSH greeting, readable only by root, until then), and write down the **recovery key**
  under Settings → Security: it opens the encrypted AI data and the settings copies on the pools
  if the machine's security chip or system disk is lost.
- **SSH**: the first sign-in to the page turns SSH passwords off. Put your keys under
  Settings → General → This machine → **SSH keys** (they sign in as `kibadmin`, never as root), or
  turn SSH off there.
- The **firewall** (Settings → Security) is on from the start on a machine installed from the
  install image: the home network reaches everything, the outside only what you tick. After
  `install.sh` on Debian it stays off until you turn it on.
- Failed sign-ins to shared folders over SMB count toward the blocked addresses like web
  sign-ins (20 in 15 minutes block the address for an hour).
- Physical access is trusted: someone at the machine can start another system from a USB stick.
- **Apps with full control of the machine.** The web process can't hand out root: the host door
  signs a Docker request that is the host's root (privileged, the host's processes, another
  container's namespaces, the Docker socket, `/` or system folders, Kiboto's data, `SYS_ADMIN`
  and the like, unconfined security options, raw block devices) only for exactly that request,
  once, after an admin's password (and the code of their second sign-in step) that the door checks
  itself, the way it does for SSH keys; wrong passwords are counted there too. Changing or applying
  your own container or Compose file that asks for this shows what it asks for and the password
  field. Kiboto's own containers (GPUs, the VPN helpers, the tier mover) need no password. An app
  update that recreates such a container without a person there is refused, before anything is
  stopped, until someone allows it.

What is not done yet is listed in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) under "A machine
Kiboto runs". The web process runs as the unprivileged user `kiboto`; its root work goes through
the host door, a separate service with a fixed list of checked operations (ADR 0006). Root can run
it as root again with `python -m backend.services.web_user off` (kept across updates).

The install image is Debian's own netinst image with Kiboto's files added. Its `kiboto/NOTICE.txt`
names where Debian publishes the source of everything in it and carries a written offer of that
source for three years after each release.

## Verifying images

Every published image is signed with cosign (keyless) by the CI workflow. The in-app
updater checks this signature before it installs an update (`UPDATE_SIGNATURES`, default
`enforce`). To check an image yourself:

```
cosign verify ghcr.io/fr0styx/kiboto:<tag> \
  --certificate-identity-regexp '^https://github\.com/fr0styx/kiboto/\.github/workflows/ci\.yml@refs/(heads/main|tags/v[0-9].*)$' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```
