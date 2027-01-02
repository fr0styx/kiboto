# Kiboto - Installation & Deployment Guide

This document provides complete, step-by-step instructions for installing and running **Kiboto** across all supported operating systems, container engines, and hardware configurations.

---

## Table of Contents
1. [Prerequisites & System Requirements](#prerequisites--system-requirements)
2. [Default Credentials & Initial Access](#default-credentials--initial-access)
3. [Deployment Options](#deployment-options)
   - [Docker access: the kiboto-docker container](#docker-access-the-kiboto-docker-container)
   - [Option A: Unraid OS (Docker Template)](#option-a-unraid-os-docker-template)
   - [Option B: Ubuntu / Debian / Generic Linux (Docker Compose)](#option-b-ubuntu--debian--generic-linux-docker-compose)
   - [Option C: FygoOS / Fygos NAS (App Center & Compose Stack)](#option-c-fygoos--fygos-nas-app-center--compose-stack)
   - [Option D: TrueNAS SCALE (Custom App / Compose)](#option-d-truenas-scale-custom-app--compose)
   - [Option E: UGOS (Ugreen NAS) & Observer Platforms](#option-e-ugos-ugreen-nas--observer-platforms)
   - [Option F: Standalone Docker CLI (`docker run`)](#option-f-standalone-docker-cli-docker-run)
   - [Option G: Building the Production Image from Source](#option-g-building-the-production-image-from-source)
   - [Light machines in Companion](#light-machines-in-companion)
   - [Option H: Kiboto OS, a machine of its own (beta)](#option-h-kiboto-os-a-machine-of-its-own-beta)
4. [Hardware Device & Capability Mappings](#hardware-device--capability-mappings)
5. [Headless Server Deployments (No LCD / ARGB)](#headless-server-deployments-no-lcd--argb)
6. [Environment Variables Reference](#environment-variables-reference)
7. [Volume Mounts & Data Persistence](#volume-mounts--data-persistence)
8. [Reverse Proxy & HTTPS Setup](#reverse-proxy--https-setup)
9. [Upgrades & Maintenance](#upgrades--maintenance)
10. [Troubleshooting & FAQ](#troubleshooting--faq)

---

## Which Kiboto this guide installs

Kiboto comes in two editions, and each release carries both.

- **Kiboto Companion** is the container. It runs beside the system you already have (Unraid, TrueNAS
  SCALE, Proxmox, FygoOS, UGOS, ZettOS, or any Linux with Docker), and that system keeps running the drives
  and the machine. Options A to G below install it.
- **Kiboto OS** makes Kiboto the system of the machine itself. It is in beta: see option H and
  [KIBOTO_OS.md](KIBOTO_OS.md).

What each can do today is in the [feature list](FEATURES.md).

## Prerequisites & System Requirements

- **Architecture**: `linux/amd64` (x86_64) or `linux/arm64` (aarch64).
- **Container Engine**: Docker 24.0+ and Docker Compose v2.20+ (or Podman with docker-compose compatibility).
- **Host Kernel**: Linux kernel 5.15+ recommended with `cgroup v2` support.
- **Virtualization (Optional for VMs)**: Intel VT-x or AMD-V hardware virtualization enabled in host BIOS/UEFI with `/dev/kvm` accessible.
- **Port Availability**: Port `8082` (Web Desktop & REST API) and optionally Port `8084` (WebDAV Server).

### Linking to the Unraid API

Kiboto reads Unraid's status files when it runs on the Unraid box itself. When it runs
elsewhere (or to post alerts into Unraid's bell), point it at the Unraid API (Unraid 7):
create a key on the Unraid box under **Settings > Management Access > API Keys** with only
these permissions: Array, Disk, Share and Info (read), and Notifications (read and create).
On unraid-api 4.37 the command-line `--permissions` option fails with "Invalid data
structure"; the web page (or the GraphQL `apiKey.create` mutation) works.

Then set `UNRAID_API_KEY` and `UNRAID_API_URL`. With HTTPS on (Unraid's default), Unraid
only answers plain HTTP on the box itself, so use its HTTPS address from Unraid's Settings >
Management Access, for example `https://10-0-0-5.<hash>.myunraid.net`. Kiboto verifies
that certificate: it ships the Let's Encrypt link these certificates need
(`backend/certs/README.md`), and `UNRAID_API_CA` can add another CA file. Kiboto then
reads the array, disks (including which are spun down), shares and parity-check progress,
and posts its alerts to Unraid's notification centre. It never starts, stops or changes
the array through the API.

### Linking to the TrueNAS API

On TrueNAS SCALE, set `TRUENAS_URL` (for example `https://truenas.local`) and
`TRUENAS_API_KEY` (TrueNAS: user menu → API Keys) in the container environment. Kiboto
then reads pools, datasets and shares through the TrueNAS API and can take ZFS snapshots
(used by the ransomware guard). It never changes pools or shares. Add
`TRUENAS_VERIFY_TLS=0` if TrueNAS still uses its self-signed certificate. The address must
start with `https://`: TrueNAS revokes an API key that is sent without encryption, so Kiboto
refuses a `http://` address before sending it. Set `TRUENAS_USER` to the TrueNAS user the key
belongs to; TrueNAS 28 needs it to sign in, and earlier versions accept it too.

### Image variants

The image is `ghcr.io/fr0styx/kiboto`. An install made before the product's rename still pulls the
image under its earlier name until Kiboto 2.2. Kiboto's own updater moves it to this one; where the
system beside Kiboto does the updating (Unraid's Docker page, a Compose file you keep), Kiboto's page
says what to change there.

| Tag | Size | Includes |
| --- | ---- | -------- |
| `latest`, `edge` | about 1.9 GB on disk, a 700 MB download | Everything: virtual machines (QEMU, UEFI, vTPM), Chromium for the front-panel LCD, and the ZFS tools |
| `latest-core`, `edge-core` | about 1 GB on disk, a 350 MB download | Everything except virtual machines, Chromium and ZFS; the front LCD uses the built-in renderer |

Both images carry the btrfs and software-RAID (mdadm) tools. The full image also carries
Debian's ZFS 2.4 tools for servers where Kiboto runs the pools itself (plain Linux). On Unraid,
TrueNAS, Proxmox and ZettOS the host runs its own pools and Kiboto only watches them (on ZettOS it
can also start a scrub).

**Snapshots and scrubs where Kiboto runs the pools** need the pool's folder mounted into the
container at the same path (for example `-v /mnt/tank:/mnt/tank`). ZFS also needs the host's
`/dev/zfs` passed in (`--device /dev/zfs`) and a ZFS module of the same version line as the
image's tools (2.4): Kiboto checks this at start and, when they differ, says so under
Backup instead of running ZFS commands.

Use the core tags on servers that don't run VMs. The front LCD still works: the core
images draw it with a built-in renderer instead of the web dashboard (`LCD_RENDERER`,
see docs/CONFIGURATION.md; `/api/lcd/preview.png` shows the result). The
in-app updater keeps you on the variant you installed. To switch, change the tag in
your compose file or Unraid template and recreate the container.

| Architecture | Built | Tested |
| --- | --- | --- |
| `amd64` (x86-64) | every release | CI starts every image and runs the test suites; used on real servers |
| `arm64` | every release | CI starts every image on an arm64 runner and checks it serves the app; not yet tested on real arm64 NAS hardware |

---

## Default Credentials & Initial Access

- **Web Desktop URL**: `http://<server-ip>:8082`. A browser is sent on to `https://` on the same port, with a certificate Kiboto makes itself; the browser warns once until the device trusts it (Settings → Away from home → **Trust this NAS on your devices**).
- **Username**: `admin`
- **First-time password**: if you leave `WEB_PASSWORD` empty, Kiboto generates one on first start and saves it as `initial-admin-password` in the app data folder (readable by root only). It is never written to the log; the log only names the file. It works once: you choose your own password at first sign-in, and the file is then deleted.
- **Locked out of the administrator account**: from the machine that runs the container, `docker exec -it kiboto python -m backend.reset_admin` prints a one-time password for the only administrator (`--user NAME` picks one of several, `--clear-2fa` also removes their authenticator code, recovery codes and passkeys). Kiboto asks for a new password at the next sign-in; the account's sessions and API tokens end, and the security log records it. On Kiboto OS the command is `sudo kiboto reset-admin`.

> [!WARNING]  
> At your first sign-in Kiboto asks you to choose your own password. You can change it later under **Settings** → **Security** → **My account** (or press `Cmd+K` and type `>password`).

---

## Deployment Options

### Docker access: the kiboto-docker container

Kiboto runs your apps, and its Samba, SFTP and WebDAV helpers, as Docker containers. Its own container
does not get the host's Docker socket. A second small container, **kiboto-docker**, runs from the same
image, holds the socket and offers Kiboto only the Docker calls it uses, through an allow-list proxy
(`backend/docker_proxy.py`) on a socket in `/run/kiboto-docker`, a folder both containers share:

```yaml
  kiboto-docker:
    image: ghcr.io/fr0styx/kiboto:latest
    container_name: kiboto-docker
    restart: unless-stopped
    command: ["python3", "-m", "backend.docker_proxy"]
    network_mode: none
    read_only: true
    cap_drop: [ALL]
    security_opt:
      - no-new-privileges:true
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - /run/kiboto-docker:/run/kiboto-docker
      - kiboto-docker-audit:/var/log/kiboto-docker   # declare it under the file's top-level volumes:
      - ./data:/app/data:ro                          # the same folder as Kiboto's /app/data
      - /mnt/storage:/mnt/storage:ro                 # the same storage folder Kiboto has
    environment:
      - KIBOTO_DOCKER_PROXY_SOCK=/run/kiboto-docker/docker.sock
      - POOL_PATH=/mnt/storage
      - PYTHONDONTWRITEBYTECODE=1
    tmpfs:
      - /tmp
    mem_limit: 128m
```

and, in Kiboto's own service, instead of `/var/run/docker.sock`:

```yaml
    volumes:
      - /run/kiboto-docker:/run/kiboto-docker
    environment:
      - KIBOTO_DOCKER_SOCK=/run/kiboto-docker/docker.sock
    depends_on:
      - kiboto-docker
```

`docker-compose.yml`, `docker-compose.linux.yml` and the Unraid templates already have both. Update
kiboto-docker together with Kiboto (`docker compose pull && docker compose up -d`, or both containers
in Unraid's Docker tab).

**What this changes, plainly.** The proxy refuses the Docker calls Kiboto never makes (swarm, plugins,
secrets, building, loading or exporting images, committing containers) and writes every container made
with host access to its own log (`docker logs kiboto-docker`, and the `kiboto-docker-audit` volume),
which Kiboto can't change. It does **not** make Kiboto less than root on the host: Kiboto still creates
and starts containers, an app you approve may have host access (privileged, the host's network, the
Docker socket), and Kiboto's own container has raw disks and `SYS_ADMIN` for SMART, fans and mounts.
Whoever controls Kiboto, an administrator's account included, can still become root on this machine.
Treat Kiboto's web page like an SSH login to the host.

An install made before keeps working with the socket in Kiboto's own container (its proxy then runs
inside that container, as before). To move: add kiboto-docker, give Kiboto the two lines above and
remove its `/var/run/docker.sock` line.

The Compose examples below show the `kiboto` service. Add the `kiboto-docker` service above under
`services` alongside it, and declare `volumes: {kiboto-docker-audit: {}}` at the top level. Match
the host folder for `/app/data` in both services. For storage, replace every `/mnt/storage` in the
proxy example with the pool's absolute host path, including both sides of the mount and `POOL_PATH`.
Keep both mounts read-only in the proxy. Kiboto passes app folder paths directly to Docker, so the
host, Kiboto, the proxy and Samba must see the pool at the same path.

### Option A: Unraid OS (Docker Template)

Kiboto integrates directly with Unraid's DockerMan subsystem and device assignment.

1. **Install the Template**:
   Copy the pre-configured [`unraid/kiboto.xml`](../unraid/kiboto.xml) template into your Unraid flash drive:
   ```bash
   mkdir -p /boot/config/plugins/dockerMan/templates-user
   cp unraid/kiboto.xml /boot/config/plugins/dockerMan/templates-user/my-kiboto.xml
   cp unraid/kiboto-docker.xml /boot/config/plugins/dockerMan/templates-user/my-kiboto-docker.xml
   ```
   Add **kiboto-docker** first ([Docker access](#docker-access-the-kiboto-docker-container)): it holds
   the Docker socket, and the kiboto template's **Docker Socket** field stays empty.

2. **Add Container via WebUI**:
   - In the Unraid WebUI, navigate to **Docker** → **Add Container**.
   - Select **kiboto** from the template dropdown.
   - Verify hardware paths (e.g. `/dev/fb0` for physical LCD, `/dev/dri` for GPU telemetry, `/dev/ttyACM0` for ARGB lighting). If running on a server without front LCD hardware, leave these fields empty.
   - Click **Apply**.

3. **Access**:
   Open your browser to `http://<unraid-ip>:8082`.

---

### Option B: Ubuntu / Debian / Generic Linux (Docker Compose)

For a complete stack with the Docker proxy, Samba and fan watchdog, use
[the Linux Compose file](../docker-compose.linux.yml) as `docker-compose.yml` in step 3.
The supplied file uses `/mnt/storage` by default. For another pool, set for example
`STORAGE_POOL_PATH=/mnt/tank` in `.env` beside the file. Use the actual absolute path under `/mnt`.
This mounts `/mnt/tank` at `/mnt/tank` in all three containers and sets `POOL_PATH` for Kiboto
and the proxy. In the shorter example below, replace every `/mnt/storage` by hand.

**Before recreating an existing Linux installation**, check the configured host pool,
`/mnt/storage` and `/mnt/user/appdata`. Back up the data in each location that exists.
Older recipes could map the configured pool to `/mnt/storage` inside Kiboto while Docker
wrote app data to a separate `/mnt/storage` on the host. The old `/mnt/user` mount could
also take precedence over the configured pool.

Keep the old mapping until you have reconciled saved pool records, share paths and existing
apps’ bind mounts with the new host paths. Kiboto rejects non-ZFS pool records outside the
configured root. Changing the Compose file does not move data or update existing apps.
Leave the old vendor mounts (`/mnt/user`, `/zettos` and `/var/local/emhttp`) out of a fresh
generic Linux installation.

1. **Install Docker Engine & Compose**:
   ```bash
   sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2
   sudo usermod -aG docker,dialout $USER
   # Log out and log back in for group changes to take effect
   ```

2. **Create Project Directory & Compose File**:
   ```bash
   mkdir -p ~/kiboto/data
   cd ~/kiboto
   ```

3. **Save `docker-compose.yml`**:
   ```yaml
   services:
     kiboto:
       image: ghcr.io/fr0styx/kiboto:latest
       container_name: kiboto
       restart: unless-stopped
       stop_grace_period: 660s
       network_mode: bridge
       ports:
         - "8082:8082"   # Web Desktop & API
         - "8084:8084"   # Universal WebDAV Server
       environment:
         - PORT=8082
         - WEB_PASSWORD=   # empty: a first-time password is generated (saved in the data folder)
         - DATA_DIR=/app/data
         - KIBOTO_DOCKER_SOCK=/run/kiboto-docker/docker.sock
         - POOL_PATH=/mnt/storage
         - HOST_PROC=/host/proc
         - HOST_SYS=/host/sys
         - HOST_DEV=/host/dev
         - PUID=1000
         - PGID=1000
       volumes:
         - ./data:/app/data:rw
         - /mnt/storage:/mnt/storage:rw
         - /proc:/host/proc:ro
         - /sys:/host/sys:rw
         - /dev:/host/dev:rw
         - /etc/localtime:/etc/localtime:ro
         - /run/kiboto-docker:/run/kiboto-docker   # Docker, through kiboto-docker (add that service, see above)
       depends_on:
         - kiboto-docker
       tmpfs:
         - /host/sys/firmware:ro
         - /host/sys/kernel/debug:ro
       cap_add:
         - SYS_RAWIO
         - SYS_ADMIN
       device_cgroup_rules:
         - 'c 1:1 rwm'     # /dev/mem (Physical Memory-Mapped I/O for appliance fan and hardware control)
         - 'c 29:* rwm'    # Framebuffer (/dev/fb0)
         - 'c 226:* rwm'   # DRI GPU devices
         - 'c 188:* rwm'   # USB Serial (/dev/ttyUSB*)
         - 'c 166:* rwm'   # USB ACM Serial (/dev/ttyACM*)
         - 'c 189:* rwm'   # USB Character Devices & Bus (/dev/bus/usb/*)
         - 'c 180:* rwm'   # USB HID Devices (/dev/usb/hiddev*)
         - 'c 240:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 241:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 242:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 243:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 244:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 245:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 10:232 rwm'  # KVM hardware virtualization (/dev/kvm)
         - 'c 10:238 rwm'  # vhost-net
         - 'c 10:200 rwm'  # TUN
         - 'c 10:196 rwm'  # VFIO
         - 'b 8:* rwm'     # SCSI/SATA hard drives (/dev/sd*)
         - 'b 259:* rwm'   # NVMe solid state drives (/dev/nvme*)
         - 'b 9:* rwm'     # Linux Software RAID block devices (/dev/md*)
         - 'b 253:* rwm'   # Device-Mapper / LVM / Crypt block devices (/dev/dm-*)
   ```

4. **Launch**:
   ```bash
   docker compose up -d
   ```

5. **Verify**:
   ```bash
   docker compose logs -f
   ```

---

### Option C: FygoOS / Fygos NAS (App Center & Compose Stack)

FygoOS provides a modern, turnkey private cloud OS with native Docker support.

1. **Create Directory**:
   On your main storage pool (e.g. `/vol1`), create an application folder:
   ```bash
   mkdir -p /vol1/appdata/kiboto/data
   ```

2. **Deploy via App Center / Compose**:
   - In FygoOS WebUI, go to **Docker** → **Compose / Projects** → **Add Project**.
   - Project Name: `kiboto`.
   - Paste the following configuration:
   ```yaml
   services:
     kiboto:
       image: ghcr.io/fr0styx/kiboto:latest
       container_name: kiboto
       restart: unless-stopped
       stop_grace_period: 660s
       ports:
         - "8082:8082"
         - "8084:8084"
       volumes:
         - /proc:/host/proc:ro
         - /sys:/host/sys:rw
         - /dev:/host/dev:rw
         - /etc/localtime:/etc/localtime:ro
         - /vol1:/vol1:rw
         - /vol1/appdata/kiboto/data:/app/data:rw
         - /run/kiboto-docker:/run/kiboto-docker   # Docker, through kiboto-docker (add that service, see above)
       depends_on:
         - kiboto-docker
       environment:
         - KIBOTO_DOCKER_SOCK=/run/kiboto-docker/docker.sock
         - PORT=8082
         - WEB_PASSWORD=   # empty: a first-time password is generated (saved in the data folder)
         - NAS_NAME=FygoNAS
         - KIBOTO_OBSERVER_ADAPTER=fygoos
         - POOL_PATH=/vol1
         - HOST_PROC=/host/proc
         - HOST_SYS=/host/sys
         - HOST_DEV=/host/dev
       tmpfs:
         - /host/sys/firmware:ro
         - /host/sys/kernel/debug:ro
       cap_add:
         - SYS_RAWIO
         - SYS_ADMIN
       device_cgroup_rules:
         - 'c 29:* rwm'
         - 'c 226:* rwm'
         - 'c 188:* rwm'
         - 'c 166:* rwm'
         - 'c 189:* rwm'   # USB Character Devices & Bus (/dev/bus/usb/*)
         - 'c 180:* rwm'   # USB HID Devices (/dev/usb/hiddev*)
         - 'c 240:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 241:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 242:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 243:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 244:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 245:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 10:232 rwm'  # KVM hardware virtualization (/dev/kvm)
         - 'c 10:238 rwm'  # vhost-net
         - 'c 10:200 rwm'  # TUN
         - 'c 10:196 rwm'  # VFIO
         - 'b 8:* rwm'
         - 'b 259:* rwm'
   ```
3. Click **Deploy / Start** and open `http://<fygoos-ip>:8082`.

---

### Option D: TrueNAS SCALE (Custom App / Compose)

TrueNAS SCALE (Dragonfish & Electric Eel) supports custom Docker Compose applications directly.

1. In the TrueNAS WebUI, navigate to **Apps** → **Discover Apps** → **Custom App** (or Docker Compose).
2. Configure App Name: `kiboto`.
3. Image Repository: `ghcr.io/fr0styx/kiboto`, Tag: `latest`.
4. Add Host Paths:
   - `/mnt/tank` → `/mnt/tank`, with `POOL_PATH=/mnt/tank` in both apps
   - `/mnt/tank/appdata/kiboto/data` → `/app/data`
   - `/run/kiboto-docker` → `/run/kiboto-docker`, with the variable `KIBOTO_DOCKER_SOCK=/run/kiboto-docker/docker.sock`
     (add kiboto-docker as a second custom app first, with the settings in [Docker access](#docker-access-the-kiboto-docker-container);
     only it gets `/var/run/docker.sock`)
   - `/proc` → `/host/proc` (Read-only)
   - `/sys` → `/host/sys` (Read-write)
   - `/dev` → `/host/dev` (Read-write)
5. Enable the capabilities `SYS_RAWIO` and `SYS_ADMIN`. Set `KIBOTO_OBSERVER_ADAPTER=truenas`.
6. Expose Port `8082` on Host Port `8082`.
7. Allow 660 seconds for Kiboto to stop. If the app form has no stop timeout, use Compose with
   `stop_grace_period: 660s` or shut down the guests yourself before an update.
8. Save and deploy.

---

### Option E: UGOS (Ugreen NAS) & Observer Platforms

On **UGOS (Ugreen NAS OS)**, **FygoOS**, **ZettOS** and **Proxmox VE**, Kiboto watches: it shows the storage pools, drive temperatures, SMART health and the machine's load, and leaves the host's own storage settings and services alone.

Choose the matching `KIBOTO_OBSERVER_ADAPTER` (`ugos`, `fygoos`, `zettos` or `proxmox`) and
change the host paths below to your actual folders. On ZettOS, if your pools live under
`/zettos`, map that existing folder at the same path for pool discovery.

1. **Deploy Compose Stack**:
   In UGOS Docker Manager or via SSH:
   ```yaml
   services:
     kiboto:
       image: ghcr.io/fr0styx/kiboto:latest
       container_name: kiboto
       restart: unless-stopped
       stop_grace_period: 660s
       ports:
         - "8082:8082"
         - "8084:8084"
       environment:
         - PORT=8082
         - POOL_PATH=/volume1
         - KIBOTO_OBSERVER_ADAPTER=ugos   # Explicitly set adapter or use 'auto'
         - KIBOTO_DOCKER_SOCK=/run/kiboto-docker/docker.sock
         - UPDATE_CHANNEL=stable
       volumes:
         - /proc:/host/proc:ro
         - /sys:/host/sys:rw
         - /dev:/host/dev:rw
         - /volume1:/volume1:rw
         - /volume1/docker/kiboto/data:/app/data:rw
         - /run/kiboto-docker:/run/kiboto-docker   # Docker, through kiboto-docker (add that service, see above)
       depends_on:
         - kiboto-docker
       cap_add:
         - SYS_RAWIO
         - SYS_ADMIN
       device_cgroup_rules:
         - 'c 189:* rwm'   # USB Character Devices & Bus (/dev/bus/usb/*)
         - 'c 180:* rwm'   # USB HID Devices (/dev/usb/hiddev*)
         - 'c 240:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 241:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 242:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 243:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 244:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'c 245:* rwm'   # HIDRAW Character Devices (/dev/hidraw*)
         - 'b 8:* rwm'
         - 'b 259:* rwm'
   ```

2. Open `http://<ugos-ip>:8082`.

---

### Option F: Standalone Docker CLI (`docker run`)

For rapid testing on any Linux host without Docker Compose. First the container that holds the Docker
socket ([Docker access](#docker-access-the-kiboto-docker-container)), then Kiboto:

```bash
docker run -d \
  --name kiboto-docker \
  --restart unless-stopped \
  --network none --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  --memory 128m \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v /run/kiboto-docker:/run/kiboto-docker \
  -v kiboto-docker-audit:/var/log/kiboto-docker \
  -v $(pwd)/data:/app/data:ro \
  -v /mnt/storage:/mnt/storage:ro \
  -e KIBOTO_DOCKER_PROXY_SOCK=/run/kiboto-docker/docker.sock \
  -e POOL_PATH=/mnt/storage \
  -e PYTHONDONTWRITEBYTECODE=1 \
  ghcr.io/fr0styx/kiboto:latest python3 -m backend.docker_proxy

docker run -d \
  --name kiboto \
  --stop-timeout=660 \
  --restart unless-stopped \
  -p 8082:8082 \
  -p 8084:8084 \
  -v /proc:/host/proc:ro \
  -v /sys:/host/sys:rw \
  -v /dev:/host/dev:rw \
  -v /etc/localtime:/etc/localtime:ro \
  -v /run/kiboto-docker:/run/kiboto-docker \
  -e KIBOTO_DOCKER_SOCK=/run/kiboto-docker/docker.sock \
  -v $(pwd)/data:/app/data:rw \
  -v /mnt/storage:/mnt/storage:rw \
  -e POOL_PATH=/mnt/storage \
  -e PORT=8082 \
  -e WEB_PASSWORD= \
  -e HOST_PROC=/host/proc \
  -e HOST_SYS=/host/sys \
  -e HOST_DEV=/host/dev \
  --cap-add SYS_RAWIO \
  --cap-add SYS_ADMIN \
  --device-cgroup-rule='c 29:* rwm' \
  --device-cgroup-rule='c 226:* rwm' \
  --device-cgroup-rule='c 166:* rwm' \
  --device-cgroup-rule='c 188:* rwm' \
  --device-cgroup-rule='c 189:* rwm' \
  --device-cgroup-rule='c 180:* rwm' \
  --device-cgroup-rule='c 240:* rwm' \
  --device-cgroup-rule='c 241:* rwm' \
  --device-cgroup-rule='c 242:* rwm' \
  --device-cgroup-rule='c 243:* rwm' \
  --device-cgroup-rule='c 244:* rwm' \
  --device-cgroup-rule='c 245:* rwm' \
  --device-cgroup-rule='c 10:232 rwm' \
  --device-cgroup-rule='c 10:238 rwm' \
  --device-cgroup-rule='c 10:200 rwm' \
  --device-cgroup-rule='c 10:196 rwm' \
  --device-cgroup-rule='b 8:* rwm' \
  --device-cgroup-rule='b 259:* rwm' \
  --device-cgroup-rule='b 9:* rwm' \
  --device-cgroup-rule='b 253:* rwm' \
  ghcr.io/fr0styx/kiboto:latest
```

---

### Option G: Building the Production Image from Source

For developers, homelab maintainers, and air-gapped homelabs building custom images locally rather than pulling from GitHub Container Registry (GHCR):

1. **Clone the Repository**:
   ```bash
   git clone https://github.com/fr0styx/kiboto.git
   cd kiboto
   mkdir -p data
   ```

2. **Build the Container Image**:
   The multi-stage `Dockerfile` handles everything automatically:
   - **Stage 1 (`frontend-builder`)**: Uses `node:26.15.1-alpine` (the version in `.nvmrc`) to compile and bundle the web desktop via Vite into minified offline assets.
   - **Stage 1b (`rclone-fetch`)**: Fetches the rclone version pinned in `packaging/rclone/pin.env` from rclone's own releases and checks it: the release's checksums must carry a good signature of rclone's release key (`packaging/rclone/signing-key.asc`, checked with `gpgv`), and the download must match the hash pinned here. Kiboto uses this rclone, kept at `packaging/bin/rclone`, not Debian's.
   - **Stage 2 (the runtime)**: Prepares Debian 13 (`debian:13-slim`) with Debian's own Python 3.13 in a virtual environment at `/opt/kiboto/venv` (the Python Kiboto OS runs), Linux system utilities (`smartmontools`, `nvme-cli`, `ovmf`, `qemu-system-x86`, `fuse3`), installs pip requirements, and overlays the built desktop assets.

   ```bash
   docker build -t kiboto:local .
   ```

3. **Run with Docker Compose (Local Build)**:
   You can build and start the entire stack in one command using `docker-compose.yml`:
   ```bash
   docker compose up -d --build
   ```

4. **Verify Container Health**:
   ```bash
   docker compose ps
   curl -s http://localhost:8082/api/health
   ```

---

### Light machines in Companion

Light machines are LXC system containers, offered in Virtual Machines beside virtual machines: a
whole Linux system (Debian, Ubuntu, Alpine, Arch, Fedora or Rocky) that shares the NAS's kernel,
starts in a second and uses little memory. Their main home is **Kiboto OS**, where they need nothing
more than turning on (Virtual Machines › Settings › Light machines).

Companion can run them too, but only when you allow it and only in the full image (`latest`, not
`latest-core`). They are always unprivileged: the root of a light machine is an ordinary account
number on the host, never its root. Running containers inside Kiboto's own container needs five
things Docker does not give by default, and they are already in `docker-compose.yml` and
`docker-compose.linux.yml`, commented out and marked `# LXC`:

```yaml
    cgroup: private                 # LXC
    security_opt:                   # LXC
      - apparmor=unconfined         # LXC
      - seccomp=./kiboto-lxc-seccomp.json  # LXC: Docker's own filter plus pivot_root
    cap_add:
      - NET_ADMIN                   # LXC: the light machines' network
```

Download [`kiboto-lxc-seccomp.json`](../kiboto-lxc-seccomp.json) into the folder of your compose
file, remove the `#` in front of the lines (keep the `cap_add` entries already there) and recreate
the container with `docker compose up -d`. With `docker run` or an Unraid template, add
`--cgroupns=private --security-opt apparmor=unconfined --security-opt
seccomp=/path/to/kiboto-lxc-seccomp.json --cap-add=NET_ADMIN`.

`kiboto-lxc-seccomp.json` is Docker's own default seccomp profile (Docker 29.8, Apache-2.0, from
the moby project) with one rule added: `pivot_root` is allowed when the container has `SYS_ADMIN`.
Docker's default filter has no rule for `pivot_root`, and `lxc-start` needs it to switch into a
light machine's own files; every other system call stays filtered as Docker filters it.

**What it costs.** These lines loosen Kiboto's own container's isolation from its host: Kiboto may
then change its own group of processes (cgroup), make network devices, call `pivot_root`, and is
no longer held by Docker's AppArmor profile. To run them, Kiboto also mounts a proc and a sysfs of
its own under `/run/kiboto-lxc` and makes the IPv6 switches of its own network's interfaces
writable; both stay inside Kiboto's container. Kiboto already runs with `SYS_ADMIN` and raw disks, so whoever controls
Kiboto controls the host either way; still, leave the lines out if you don't need light machines.

**Kiboto checks itself.** At start Kiboto checks that a user namespace can be made, that the cgroup
v2 namespace is its own and can be written, that AppArmor does not confine it, that it may make
network devices, that Docker's filter lets it call `pivot_root`, and that `newuidmap`,
`newgidmap` and the lxc tools are there. Only when all of
that passes does "Light machine (container)" appear in Virtual Machines; otherwise the Settings
page says which check failed. In Companion a light machine's disk lives in Kiboto's data folder.

**Before updating Companion**, shut down each light machine in Machines and wait until it shows
Off. Do this before the first upgrade from an older version too, including updates through Docker
or Unraid. Keep the same writable volume or bind mount at `/app/data`. Back up the stopped
machines' entire `lxc` folder separately, preserving numeric owners, permissions, links and extended
attributes. Kiboto's settings snapshots leave these disks alone.

On the next start Companion restores the saved user and group ranges. If a range conflicts or the
disk is missing, check the mount and the account assignments. Keep the original disk and its
`kiboto.json` together. Deleting the machine or changing file owners can lose data.

---

### Option H: Kiboto OS, a machine of its own (beta)

Here Kiboto is the system of the machine instead of an app on another NAS system: it makes the storage pools, shares the folders, runs the apps and updates itself, on a plain Debian 13. It installs from a USB image or from `install.sh` on a Debian you set up yourself.

Everything about it is in its own guide, **[Kiboto OS](KIBOTO_OS.md)**: what hardware it runs on, how to write the USB stick and check the download, the first sign-in, what it changes on the machine, updates, and a new system disk.

---

## Memory

Kiboto sets no memory limit by default. A container that reaches its limit is killed at once,
which can happen in the middle of a database write or a file copy; on a NAS a warning is the
safer default. Kiboto warns instead when it uses more than `APP_MEMORY_WARN_MB` (1536 MB by
default, `0` turns it off), counting its own processes and not virtual machines. The warning shows
in the event log and goes to your notification channels.

If you want a hard cap anyway, set it on the container (`mem_limit:` in Compose, `--memory` with
`docker run`, Extra Parameters on Unraid). Leave room:

| What runs | Recommended limit |
|---|---|
| Kiboto alone (core image, or full image without VMs) | 1 GB (it usually holds 250–450 MB) |
| With the front LCD's browser renderer | 1.5 GB |
| With virtual machines | the memory of every VM you run at once, plus 1 GB |

Virtual machines run inside the Kiboto container, so its limit is theirs too: a VM that needs
more than the limit leaves is killed with it.

## Hardware Device & Capability Mappings

Kiboto accesses physical hardware through Linux device nodes and `cgroup` rules:

| Device Node | Major/Minor Rule | Purpose | Required? |
| :--- | :--- | :--- | :---: |
| `/dev/fb0` | `c 29:* rwm` | Physical front-panel IPS LCD display (640×172) | Optional |
| `/dev/dri/*` | `c 226:* rwm` | GPU hardware acceleration (Intel QuickSync, AMD ROCm) | Optional |
| `/dev/kvm` | `c 10:232 rwm` | Hardware-assisted virtual machine acceleration (KVM) | Optional |
| `/dev/ttyACM0` | `c 166:* rwm` | WS2812B ARGB chassis lightbar USB microcontroller | Optional |
| `/dev/ttyS7` | `--device /dev/ttyS7` | The Zettlab D4's light bar, on a serial port of the board | Optional |
| `/dev/ttyUSB*` | `c 188:* rwm` | Alternative USB serial LED / MCU controllers | Optional |
| `/dev/bus/usb/*` | `c 189:* rwm` | USB character devices and USB bus discovery | Optional / USB |
| `/dev/usb/hiddev*` | `c 180:* rwm` | Legacy USB HID power devices | Optional / UPS |
| `/dev/hidraw*` | `c 240:*..245:* rwm` | Direct USB HID UPS telemetry (WalleCube, OpenUPS, APC, CyberPower) | Recommended for USB UPS |
| `/dev/sd*` | `b 8:* rwm` | Physical SATA/SAS hard drives and SD/TF card slots | Recommended |
| `/dev/nvme*` | `b 259:* rwm` | M.2 NVMe SSD storage and endurance telemetry | Recommended |
| `/dev/md*` | `b 9:* rwm` | Linux Software RAID (mdraid) arrays | Optional / Linux RAID |
| `/dev/dm-*` | `b 253:* rwm` | Device-Mapper / LVM / Crypt volumes | Optional / LVM |
| `/dev/mem` | `c 1:1 rwm` | Userspace physical MMIO fan controller (`0xFE0B0456`) and front copy button | Optional / Zettlab & Aoostar |
| `/dev/fuse` | `--device /dev/fuse` | Cloud mounts and encrypted folders | Optional |

**Enable FUSE only if you use it.** Check that `test -c /dev/fuse` succeeds on the host. In the
`kiboto` service, uncomment `devices:` and `- /dev/fuse:/dev/fuse` in the supplied Compose file,
or add that mapping to an existing `devices` list. For `docker run` or Unraid Extra Parameters,
add `--device /dev/fuse`. Recreate Kiboto. A device mapping grants the needed access on its own.
Remove any older `/dev/fuse` volume bind and `c 10:229 rwm` rule. If you already use FUSE, keep
the device mapping when switching recipes so those mounts remain available.

---

## Headless Server Deployments (No LCD / ARGB)

**Kiboto is completely hardware- and OS-agnostic.**
- If physical front-panel hardware (`/dev/fb0` or `/dev/ttyACM0`) is not present on your system, the toolkit automatically detects the absence during boot.
- The LCD renderer cleanly enters standby without throwing errors or consuming CPU cycles.
- The web desktop, apps, storage views and Files work fully over plain HTTP.

---

## Environment Variables Reference

| Variable | Default | Description |
| :--- | :--- | :--- |
| `PORT` | `8082` | HTTP port for the Web Desktop and REST API |
| `WEB_PASSWORD` | (empty) | First-time admin password. Empty or `admin`: a random one is generated and saved as `initial-admin-password` in the data folder. Ignored once `users.db` exists |
| `KIBOTO_DATA_KEY` | *(empty)* | Optional. Encrypts the AI search index and chat history at rest (SQLCipher, 16+ characters, e.g. `openssl rand -base64 32`). Keep it outside the data folder (Unraid template, or `.env` next to the compose file) and in a password manager. See SECURITY.md |
| `LOGIN_USER_CHOOSER` | `0` | Show user tiles on the login screen. Off by default because it lists account names to anyone who can open the login page |
| `CSRF_TRUSTED_ORIGINS` | *(empty)* | Extra origins (comma-separated, e.g. `https://nas.example.com`) allowed to make changes with the session cookie, for reverse proxies that rewrite the `Host` header |
| `DATA_DIR` | `/app/data` | Path to persistent database, sessions, tokens, and configuration |
| `STORAGE_POOL_PATH` | `/mnt/storage` on Linux, `/mnt/user` on Unraid | The supplied Compose files use this absolute path for the host and container mounts and for `POOL_PATH` |
| `HOST_PROC` | `/host/proc` | Path to host procfs for real-time CPU, RAM, and network socket telemetry |
| `HOST_SYS` | `/host/sys` | Path to host sysfs for hwmon temperatures, fan PWM, and disk telemetry |
| `HOST_DEV` | `/host/dev` | Path to host devfs for block device discovery and disk serial lookups |
| `LCD_FPS` | `5` | Highest frame rate for the front LCD (`1`–`30`); the built-in renderer redraws only when the numbers change |
| `LCD_SLEEP_SEC` | `300` | Seconds without activity before the front LCD dims |
| `ZERO_RPM_ENABLED` | `false` | Default for stopping the drive fans while all drives sleep |
| `ZERO_RPM_TEMP` | `34` | Drive bay temperature (°C) at or below which the fans may stop |
| `ZERO_RPM_NVME` | `50` | Highest NVMe temperature (°C) at which the fans may stop |
| `TRUSTED_PROXIES` | `127.0.0.1,::1` | Comma-separated list of reverse proxy IP addresses/CIDRs |
| `VM_ISO_DIR` | *(empty)* | Folder for uploaded and downloaded ISO images; empty keeps them in the data folder |
| `TAILSCALE_STATE_DIR` | *(empty)* | Tailscale's state folder; empty keeps it in the data folder |
| `SFTP_PORT` | `2222` | Port for drop-in chrooted SFTP server |
| `UPDATE_SIGNATURES` | `enforce` | In-app updates install only images this project's CI signed: `enforce`, `warn` (install with a warning) or `off` |
| `KIBOTO_DOCKER_PROXY` | `on` | Kiboto reaches Docker through an allow-list proxy that forwards only the calls it uses; `off` gives it the socket directly |
| `KIBOTO_TRUSTED_IPS` | *(empty)* | Comma-separated addresses or networks (CIDR) that are never blocked, neither after failed sign-ins nor by the ransomware guard, so you can always reach the console |
| `LCD_RENDERER` | `auto` | What draws the front LCD: `pil` (built in, no browser), `chromium` (the web dashboard) or `auto` (Chromium when the image has it) |
| `UPDATE_CHANNEL` | `stable` | Update channel until one is chosen in Settings (the choice there is kept on the server and wins): `stable` (`:latest`), `preview` (`:preview`, once a day the newest commit on main that passed every check; `beta` reads as `preview`) or `edge` (every commit on main); see docs/RELEASING.md |
| `KIBOTO_OBSERVER_ADAPTER` | `auto` | Force storage adapter mode (`auto`, `generic`, `fygoos`, `zettos`, `ugos`, `truenas`, `proxmox`, `unraid`) |
| `KIBOTO_LCD_CAPTURE` | `screencast` | With the Chromium LCD renderer: `screencast` (a frame only when the screen changes) or `poll` (a screenshot every frame) |
| `KIBOTO_VIDEO_HWENC` | `auto` | With `/dev/dri` passed to the container (`--device /dev/dri`), an administrator can turn on Cinema → Settings → Use the graphics chip, which keeps a film on the GPU from decoding to encoding (Intel Quick Sync, amd64 image) once a 5-second test clip passes there (a machine that had `/dev/dri` before the setting came runs that test once at its first start after the update; a setting turned on by an older version is tested again at its next conversion); `off` keeps conversions on the CPU whatever that setting says |
| `KIBOTO_THUMB_CACHE_MB` | `1024` | Disk space for photo and video thumbnails (`data/cache/thumbs`); the least recently used are removed first |

---

## Volume Mounts & Data Persistence

Ensure your container preserves the following host volume:
- **`./data:/app/data`**: Houses the SQLite WAL user store (`users.db`), API tokens, fan curves (`fan_state.json`), wallpaper library, client preferences, and system event logs. Backing up this directory backs up your entire Kiboto configuration.
- `data/cache/` holds thumbnails only. It can be deleted at any time and is not part of pre-update snapshots.

---

## Reverse Proxy & HTTPS Setup

Kiboto already serves HTTPS on its own port with a certificate of its own, so a proxy is needed only for a public name or a certificate browsers trust without a step. To expose Kiboto behind Nginx, Caddy, Traefik, or Cloudflare Tunnel:
- Configure your reverse proxy to forward to `http://<server-ip>:8082`.
- **Disable buffering for Server-Sent Events (SSE)** such as `/api/stats/stream` and `/api/fs/transfers/stream` (e.g. `proxy_buffering off;` in Nginx).
- For complete production reverse proxy configurations and SSL/TLS examples, see [`docs/REVERSE_PROXY.md`](REVERSE_PROXY.md).

---

## Local AI runtimes

Kib talks to an Ollama or OpenVINO Model Server (OVMS) runtime. It looks for one only on this NAS: `OLLAMA_HOST` / `LLM_HOST` if you set them, containers named `kiboto-ollama`, `ollama`, `kiboto-ovms` or `ovms` (or their names from before the rename) on a shared Docker network, then the Docker host itself. It never sends prompts to your router or other machines on the LAN unless you point `OLLAMA_HOST` there.

Neither runtime has a password. Don't publish their ports (11434, 8000) to the LAN; attach them to the Kiboto network instead:

```yaml
services:
  kiboto-ollama:
    image: ollama/ollama
    networks: [kiboto]
    volumes:
      - ./ollama:/root/.ollama
    # no "ports:" section: only Kiboto can reach it

networks:
  kiboto:
    external: true
    name: kiboto_default   # the network your Kiboto container is on
```

The security check warns when an AI container publishes a port on all interfaces. Web search and weather are off in chat unless you turn on **Web**, and answers that used outside services say so.

---

## Upgrades & Maintenance

### In-App Self-Updater (Web Desktop)
Administrators can check for updates and trigger 1-click container self-updates directly from the Web Desktop:
1. Open **Settings** → **System** → **Updates**.
2. Select your preferred channel (Kiboto keeps the choice on the server, so every browser shows it):
   - **Stable** (default): every release, as soon as its install checks have passed. There is no waiting week.
   - **Preview**: once a day, the newest change on `main` that passed every check, including the Kiboto OS install tests (it replaced Beta, which only ever offered a release an hour or so before Stable; a Beta choice is kept as Preview).
   - **Edge**: every tested commit on the GitHub `main` branch.
3. If an update is available, click **Install update now**. Kiboto downloads the image, checks that this project's CI signed exactly that image (`UPDATE_SIGNATURES`), snapshots its data, and recreates the container. The old version keeps running until the new one has reported healthy for 60 seconds; if it doesn't, Kiboto goes back on its own and tells you why.

### Before stopping or updating Companion from outside Kiboto

Running virtual machines share the container's lifetime. On a normal stop Kiboto asks them to
shut down. **Virtual Machines → Settings → Then turn off after** allows two minutes by default
and up to ten minutes. The recipes give Docker **660 seconds** for this wait and cleanup. The
container exits sooner when the machines finish. A slow guest can make an update look stalled.

On an older install, shut down the guests before the first recreation. Set `stop_grace_period: 660s`
on the `kiboto` service or `--stop-timeout=660` in `docker run` or Unraid Extra Parameters.
The new limit applies once the container has been recreated. An updater or host shutdown with a
shorter timeout can still force the guests off and lose unsaved work.

With **Save them as they are**, saving memory takes extra time for each machine. A failed save
can still require the full shutdown wait. Increase both the container and host timeouts to cover
all the saves plus that wait, or save or shut down the machines yourself before the update.

### Upgrading via Docker Compose
```bash
cd ~/kiboto
docker compose pull
docker compose up -d
```
This updates kiboto-docker too. The in-app updater does the same: it recreates kiboto-docker on
the new image first, then Kiboto, and puts both back if the new Kiboto does not hold. The two must
run the same version: at every start Kiboto asks kiboto-docker which version it runs, and when they
differ it says so in its health answer (`/api/health`, check `docker_box`), in the log and as an
alert, with the fix (update kiboto-docker too). Docker keeps working meanwhile.

### Upgrading via Unraid
In the Unraid WebUI, navigate to **Docker**, click **Check for Updates**, and click **Update** next to `kiboto` and next to `kiboto-docker` (or use Kiboto's own update, which takes both along). On an install made before the product's rename, whose container keeps its earlier name, edit the container once and set **Repository** to `ghcr.io/fr0styx/kiboto:latest`: the earlier image name stops with Kiboto 2.2, and Unraid would then find no more updates.

### Snapshots, pinning a version and going back by hand
- **Every update is snapshotted.** Before the data is touched, Kiboto copies its settings and databases (not the AI index) to `data/backups/pre-update/<date>-from-<version+commit>/`. The in-app updater does this when it stops the old version; an update from the Unraid Docker tab or `docker compose pull` gets one when the new version first starts. The newest three are kept, plus the newest one taken from a Stable build.
- **The previous image is kept.** After an in-app update the old image is tagged `kiboto-rollback:<version+commit>`, so `docker image prune` doesn't remove it. **Settings → System → Updates → Revert to previous version** uses it. The settings go back to that day; people, passwords, second steps, passkeys and API tokens stay as they are today.
- **Pin a version** by using a version tag instead of `latest`, e.g. `ghcr.io/fr0styx/kiboto:2.1.2` (Compose `image:` line, or the Unraid template's Repository field). It changes only when you change the tag.
- **Go back by hand:** stop the container, copy the files of the snapshot you want from `data/backups/pre-update/<snapshot>/` back into `data/` (overwrite), set the image to the version that snapshot came from (its folder name and `manifest.json` say which), and start it again. Copied by hand, that day's accounts come back too: change again any password you changed since. Don't start an older version on data a newer one has migrated without restoring its snapshot first: Kiboto refuses to open newer databases.

---

## Troubleshooting & FAQ

#### Q: The WebUI shows "Permission Denied" on `/var/run/docker.sock`, or Kiboto says it has no Docker
**A**: With the kiboto-docker container: check it runs (`docker ps --filter name=kiboto-docker`, `docker logs kiboto-docker`) and that both containers share `/run/kiboto-docker`, with `KIBOTO_DOCKER_SOCK=/run/kiboto-docker/docker.sock` set for Kiboto. Only kiboto-docker gets the socket (`-v /var/run/docker.sock:/var/run/docker.sock`); it runs as root (the default) or as a user in the host's `docker` group:
```bash
ls -l /var/run/docker.sock      # usually root:docker, mode 660
getent group docker             # the group id to pass with --group-add
```
Do **not** run `chmod 666` on the socket: that gives every local user and every other container full root control of the host.

#### Q: Hard drive temperatures are not showing or reading `--`
**A**: Ensure `/dev` and `/sys` are mounted as specified in the compose file and that `cap_add: [SYS_RAWIO, SYS_ADMIN]` is present. Kiboto uses `smartctl` with the `-n standby` flag to read drive temperatures safely without waking sleeping platters.

#### Q: How do my other computers shut down when the UPS battery runs low?
**A**: Turn on **UPS for your other computers (NUT server)** in the UPS settings. Kiboto then
offers the UPS it reads over the Network UPS Tools protocol on port 3493 to the home network.
**Setup for a PC** shows the line for the PC's `upsmon.conf`
(`MONITOR ups@NAS-ADDRESS:3493 1 monuser PASSWORD secondary`); WinNUT and other NUT clients take the
same address, user and password. The PCs shut down when the battery runs low, and when Kiboto
starts its own low-battery shutdown it raises the forced-shutdown flag and waits up to 15
seconds for them first. The port must reach the container: add `-p 3493:3493` (or
`- "3493:3493"` under `ports:`), or pick another port if the host already runs a NUT server
there (on Unraid, its own NUT settings can serve the PCs instead).

#### Q: Can a USB disk back up the NAS, or bring photos in, when I plug it in?
**A**: Yes. When a USB disk appears under `/mnt/disks` (Unraid's Unassigned Devices, or your
own mount there), Kiboto offers to bring the off-site backups that live on it up to date, and
to import the photos and videos of a camera or phone disk (its `DCIM` folder) into dated
folders, each file checked after copying. In Backup → Off-site you can have it back up to such
a disk by itself as soon as it is plugged in. New disks are noticed from the mount table, so a
sleeping disk is never woken.

#### Q: How do I access WebDAV from Windows / macOS / iOS?
**A**: Port `8084` provides zero-conflict WebDAV access:
- **Windows**: File Explorer → Map Network Drive → `http://<server-ip>:8084`.
- **macOS**: Finder → Connect to Server (`Cmd+K`) → `http://<server-ip>:8084`.
- **iOS / Android**: Connect via the Files app or Owlfiles using your Kiboto user credentials.
