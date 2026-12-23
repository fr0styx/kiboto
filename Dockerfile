# =========================================================================
# Stage 1: Build modern offline-first frontend assets
# =========================================================================
# Base images are pinned by digest (OPS-19); Dependabot proposes updates.
# Node.js 26.15.1 (26.12.1 was the October 2026 security release, Brotli decoder CVE-2026-111497). Keep in step with .nvmrc.
FROM --platform=$BUILDPLATFORM node:26.15.1-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS frontend-builder

WORKDIR /build

COPY package.json package-lock.json ./
RUN npm ci

COPY frontend/ ./frontend/
# read only, never shipped from this stage: the window word parts look for the keys the server names
# (frontend/scripts/locale-parts.mjs serverNames)
COPY backend/ ./backend/
COPY vite.config.mjs ./
RUN npm run build

# =========================================================================
# Stage 1b: Kiboto's own rclone (SFTP-1)
# =========================================================================
# rclone from its makers, the one version pinned in packaging/rclone/pin.env, not Debian's older
# package: SFTP's sign-ins then reach Kiboto's lockout on every wrong password. fetch.sh checks the
# release's signed checksums with gpgv against rclone's release key before the program is kept. It
# runs on the build machine for both processors (nothing of the download runs but its version check).
FROM --platform=$BUILDPLATFORM debian:13-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS rclone-fetch
ARG TARGETARCH
ARG APT_DAY=""
RUN echo "Debian packages of ${APT_DAY:-the cached day}" && apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gpgv unzip \
    && rm -rf /var/lib/apt/lists/*
COPY packaging/rclone/ /fetch/
RUN sh /fetch/fetch.sh "$TARGETARCH" /out

# =========================================================================
# Stage 1c: Kiboto's media programs (IMGDEPS)
# =========================================================================
# Chromaprint's fpcalc (audio fingerprints) from its makers' release, and Google's libultrahdr (HDR
# photos with a gain map) built from its release source into one program, ultrahdr_app. Each download
# must match the SHA-256 pinned in packaging/media/pin.env before anything of it is used. Built on
# the image's own processor (each architecture builds on a runner of its own), so both programs run
# here once to say their version. No APT_DAY: the build tools never reach the image.
FROM debian:13-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS media-tools
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl cmake make g++ libjpeg62-turbo-dev \
    && rm -rf /var/lib/apt/lists/*
COPY packaging/media/ /media/
RUN sh /media/fetch-fpcalc.sh /out && sh /media/build-ultrahdr.sh /out

# =========================================================================
# Stage 1d: PyAV and FFmpeg with VA-API (amd64)
# =========================================================================
# The av wheel's own FFmpeg has no VA-API, so films can't stay on the graphics chip from decoding to
# encoding with it. On amd64 this stage builds FFmpeg and PyAV from their source, pinned and checked in
# packaging/pyav/pin.env, with Kiboto's patch (packaging/pyav/README.md); the runtime stage puts the
# result in place of the wheel's. It copies only packaging/pyav, so the build cache keeps it until a
# version or the build itself changes. arm64 builds nothing and keeps the wheel. No APT_DAY: the
# build tools never reach the image.
FROM debian:13-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS pyav-build
ARG TARGETARCH
COPY packaging/pyav/ /pyav/
RUN mkdir -p /out/licences && if [ "$TARGETARCH" = "amd64" ]; then \
      apt-get update && apt-get install -y --no-install-recommends ca-certificates curl xz-utils build-essential \
        nasm pkg-config patch patchelf python3-dev python3-venv libva-dev libvpl-dev libffmpeg-nvenc-dev \
        libx264-dev libx265-dev libdav1d-dev libvpx-dev libsvtav1enc-dev libopus-dev libmp3lame-dev libwebp-dev \
        libgnutls28-dev libasound2-dev libxcb1-dev libxcb-shm0-dev libxcb-shape0-dev libxcb-xfixes0-dev zlib1g-dev \
      && rm -rf /var/lib/apt/lists/* \
      && sh /pyav/build.sh /out; \
    fi

# =========================================================================
# Stage 2: Production runtime image
# =========================================================================
# Debian 13, the system Kiboto OS runs on, with Debian's own Python (3.13): the Python environment in
# this image is the one a machine of its own takes as it is (native_update.extract), so an update
# downloads nothing from the Python package index and builds nothing on the machine.
FROM debian:13-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0

ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1
# glibc gives each busy thread its own memory arena and seldom hands freed memory back, so the
# backend's many threads kept the high-water mark of every busy moment (a nightly job, indexing).
# Two arenas keep it near what is in use (the hardware budget, NPERF-1).
ENV MALLOC_ARENA_MAX=2
# Allow glibc to return free pages after bursts of large video frames. Keep this
# in sync with the native service, where the same backend serves previews.
ENV MALLOC_TRIM_THRESHOLD_=262144
# Without /dev/zfs, zpool and zfs wait 10 s for a kernel module a container can't load
ENV ZFS_MODULE_TIMEOUT=0
# Kiboto's own Python environment, at the path a machine of its own keeps it under
ENV VIRTUAL_ENV=/opt/kiboto/venv
ENV PATH=/opt/kiboto/venv/bin:$PATH
# where its packages are: a machine of its own on the same Python copies them from here
ENV KIBOTO_SITE=/opt/kiboto/venv/lib/python3.13/site-packages

LABEL org.opencontainers.image.source="https://github.com/fr0styx/kiboto"
LABEL org.opencontainers.image.description="Kiboto: Hardware telemetry, custom fan curves, ARGB lightbar, and LCD dashboard"
# No net.unraid.docker.managed label here: Unraid adds it to containers it creates from a template,
# and stops every container that carries it with an explicit `docker stop` on shutdown and array
# stop, which defeats --restart unless-stopped. The fan watchdog and other containers run from this
# image by hand would then stay down after every reboot.
LABEL net.unraid.docker.webui="http://[IP]:[PORT:8082]/"
LABEL net.unraid.docker.icon="https://raw.githubusercontent.com/fr0styx/kiboto/main/static/img/icon.png"
LABEL net.unraid.docker.shell="bash"

# Package docs, man pages and translations are never read in the container: leave them out of
# every apt install below (licence files stay), which keeps the image inside its budget (PERF-29)
RUN printf '%s\n' \
    'path-exclude=/usr/share/doc/*' 'path-include=/usr/share/doc/*/copyright' \
    'path-exclude=/usr/share/man/*' 'path-exclude=/usr/share/info/*' \
    'path-exclude=/usr/share/locale/*' 'path-include=/usr/share/locale/locale.alias' \
    > /etc/dpkg/dpkg.cfg.d/01-kiboto-nodoc

# Debian's packages are fetched again once a day (CI passes the date): the build cache otherwise kept
# a package Debian had fixed, and the image scan found a critical Chromium issue fixed that morning.
# Every later layer is rebuilt with it, so the whole image takes the day's security fixes.
ARG APT_DAY=""
# Debian's Python and what the slim Python images brought besides it (certificates, time zones, the
# network names list)
RUN echo "Debian packages of ${APT_DAY:-the cached day}" && apt-get update && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates tzdata netbase \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /opt/kiboto/venv \
    && test -d "$KIBOTO_SITE"
# Core: disks, SMART, UPS, USB, btrfs and software RAID (REL-4, D2), XFS project quotas (FEAT-10), and
# btrfs-compsize (the compsize program; GPL-2.0, about 40 kB), which measures what compression saves on
# a btrfs pool when an administrator asks (later-compression)
RUN echo "Debian packages of ${APT_DAY:-the cached day}" && apt-get update && apt-get install -y --no-install-recommends \
    smartmontools \
    btrfs-progs \
    btrfs-compsize \
    xfsprogs \
    mdadm \
    nvme-cli \
    apcupsd \
    udev \
    sg3-utils \
    usbutils \
    iputils-ping \
    iproute2 \
    restic \
    fuse3 \
    gocryptfs \
    mergerfs \
    && rm -rf /var/lib/apt/lists/*

# tgtd and tgtadm: the iSCSI target that runs without kernel modules (disks for other computers, off by
# default). Only the two programs are taken from Debian's tgt package: installing it would bring in Perl
# for a helper script Kiboto does not use (12 MB more to download). The three libraries are what the two
# programs load.
RUN apt-get update && apt-get install -y --no-install-recommends libaio1t64 libibverbs1 librdmacm1t64 \
    && cd /tmp && apt-get download tgt \
    && dpkg-deb --fsys-tarfile tgt_*.deb | tar -x -C / ./usr/sbin/tgtd ./usr/sbin/tgtadm \
    && rm -f /tmp/tgt_*.deb && rm -rf /var/lib/apt/lists/* \
    && tgtd --version && tgtadm --version

# LibRaw's dcraw_emu (Debian's libraw-bin; LGPL 2.1 or CDDL 1.0): develops RAW photos on demand when
# the household turns it on (backend/services/raw_develop.py), as its own process, never as root.
# About 4 MB with the libraries it loads (libraw23t64, libgomp1, liblcms2-2, libjpeg62-turbo). Its
# licence text goes beside Kiboto's other media programs' (packaging/bin/licences, below).
# libjxl0.11 (BSD-3-Clause, about 1 MB with libhwy1t64): JPEG XL photos, read by the web process
# itself through backend/services/jxl_image.py for thumbnails, screen copies and Photos.
RUN apt-get update && apt-get install -y --no-install-recommends libraw-bin libjxl0.11 \
    && rm -rf /var/lib/apt/lists/* \
    && test -x /usr/bin/dcraw_emu && test -f /usr/share/doc/libraw-bin/copyright \
    && ls /usr/lib/*-linux-gnu/libjxl.so.0.11 /usr/lib/*-linux-gnu/libjxl_threads.so.0.11

# Multi-arch Playwright support (linux/amd64 and linux/arm64)
ENV PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
# The LCD needs only headless rendering: Chromium's headless shell, not the full browser (PERF-2)
ENV PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/usr/lib/chromium/chromium-headless-shell

WORKDIR /app

# Intel Quick Sync for converting videos browsers can't play (iPhone HEVC): the VA-API
# driver and the oneVPL GPU runtime, and vainfo to check the driver opens the GPU (IMGDEPS).
# Used only when /dev/dri is passed to the container. amd64 only: Intel makes no arm64 GPU.
ARG TARGETARCH
RUN if [ "$TARGETARCH" = "amd64" ]; then \
      sed -i "s/^Components: main$/Components: main contrib non-free non-free-firmware/" /etc/apt/sources.list.d/debian.sources \
      && apt-get update && apt-get install -y --no-install-recommends intel-media-va-driver-non-free libmfx-gen1.2 libvpl2 vainfo \
      && rm -rf /var/lib/apt/lists/*; \
    fi

# VARIANT=full (default) adds virtual machines (QEMU, OVMF, swtpm, virtiofsd) and light machines (lxc,
# uidmap, and xz-utils for lxc-create's local template, which unpacks the .tar.xz images: offered only
# when the container is set up for them, docs/INSTALLATION.md), the front
# LCD renderer (headless Chromium and fonts) and Mesa's VA-API drivers for AMD and other
# GPUs, with vainfo (in core they would add 47 MB with the LLVM they need). VARIANT=core
# leaves them out: a smaller image for servers without the LCD that don't run VMs.
# Published as the -core tags (latest-core, edge-core, …).
ARG VARIANT=full
ENV KIBOTO_IMAGE_VARIANT=${VARIANT}
# The LCD uses Noto Sans CJK. Skip only the two unused serif collections at unpack
# time to save about 44 MB on download and keep all wallpapers available offline.
RUN if [ "$VARIANT" = "full" ]; then \
    apt-get update && apt-get install -y --no-install-recommends \
        -o 'Dpkg::Options::=--path-exclude=/usr/share/fonts/opentype/noto/NotoSerifCJK-*.ttc' \
        qemu-system-x86 \
        $( [ "$TARGETARCH" = "arm64" ] && echo qemu-system-arm ) \
        qemu-utils \
        ovmf \
        swtpm \
        virtiofsd \
        qemu-system-modules-spice \
        qemu-system-modules-opengl \
        libslirp0 \
        chromium-headless-shell \
        libnss3 \
        libnspr4 \
        libatk1.0-0 \
        libatk-bridge2.0-0 \
        libcups2 \
        libdrm2 \
        libxkbcommon0 \
        libxcomposite1 \
        libxdamage1 \
        libxfixes3 \
        libxrandr2 \
        libgbm1 \
        libpango-1.0-0 \
        libcairo2 \
        libasound2 \
        libgl1-mesa-dri \
        mesa-va-drivers \
        vainfo \
        fonts-liberation \
        fonts-noto-cjk \
        fonts-noto-color-emoji \
        lxc \
        gpgv \
        uidmap \
        xz-utils \
    && test -s /usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc \
    && test -s /usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc \
    && test -s /usr/share/fonts/truetype/noto/NotoColorEmoji.ttf \
    && rm -rf /var/lib/apt/lists/*; \
    elif [ "$VARIANT" != "core" ]; then echo "VARIANT must be full or core" >&2; exit 1; fi

# ZFS (REL-4, D2): the full image only, for hosts where Kiboto runs the pools (ZettOS, plain Linux,
# the appliance image). Debian's own package from trixie-backports, the same 2.4 line the
# appliance OS will use; Kiboto runs it only when it matches the host's ZFS module (pal/base.py).
# The core image is for Unraid, TrueNAS and Proxmox, which run their own ZFS.
RUN if [ "$VARIANT" = "full" ]; then \
    printf "Types: deb\nURIs: http://deb.debian.org/debian\nSuites: trixie-backports\nComponents: main contrib\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n" \
        > /etc/apt/sources.list.d/backports.sources \
    && apt-get update && apt-get install -y --no-install-recommends -t trixie-backports zfsutils-linux \
    && rm -rf /var/lib/apt/lists/*; \
    fi

# The Python packages come after every system package, and the dev lock (test tools, not in the
# release image) after the runtime install: a test-tool bump then rebuilds only the last cheap
# layers, not the QEMU, Chromium and ZFS installs, which run emulated for arm64 (9 min on 11 Nov 2026)
COPY requirements.txt requirements.lock ./
ARG DEV_BUILD=0
# --no-compile: no __pycache__ in the layer people download (about 40 MB): Python writes each module's
# bytecode on its first import instead (a fraction of a second, once per container), and the image
# stays inside its download budget (PERF-29)
# Playwright (LCD renderer) ships its own Node.js, which lags behind security releases.
# Replace it inside the same RUN layer via bind-mount so no vulnerable copy stays in a lower layer,
# and uninstall playwright completely on VARIANT=core (no Chromium/LCD renderer).
# On amd64 the av wheel's package is then replaced, in the same layer (no lower layer keeps the wheel's
# FFmpeg), by the one built with VA-API (pyav-build stage); it must say it has VA-API and Quick Sync.
RUN --mount=type=cache,target=/root/.cache/pip \
    --mount=type=bind,from=node:26.15.1-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e,source=/usr/local/bin/node,target=/tmp/patched-node \
    --mount=type=bind,from=pyav-build,source=/out,target=/tmp/pyav \
    pip install --no-compile --require-hashes -r requirements.lock \
    && if [ -d /tmp/pyav/site/av ]; then \
         rm -rf "$KIBOTO_SITE/av" "$KIBOTO_SITE/av.libs" "$KIBOTO_SITE"/av-*.dist-info \
         && cp -a /tmp/pyav/site/. "$KIBOTO_SITE/" \
         && python3 -I -c "import av; d = av.codec.hwaccel.hwdevices_available(); assert 'vaapi' in d and 'qsv' in d, d"; \
       fi \
    && if [ "$VARIANT" = "core" ] && [ "$DEV_BUILD" != "1" ]; then \
         pip uninstall -y playwright; \
       else \
         cp /tmp/patched-node /opt/kiboto/venv/lib/python3.13/site-packages/playwright/driver/node \
         && chmod 755 /opt/kiboto/venv/lib/python3.13/site-packages/playwright/driver/node; \
       fi
COPY requirements-dev.txt requirements-dev.lock ./
RUN --mount=type=cache,target=/root/.cache/pip if [ "$DEV_BUILD" = "1" ]; then pip install --no-compile --require-hashes -r requirements-dev.lock; fi
# ARC-29: in the image people install, the test switches (TESTING, KIBOTO_TEST_MODE,
# KIBOTO_FAST_HASH) do nothing (backend/settings.py: test_mode); the dev build keeps them
RUN if [ "$DEV_BUILD" != "1" ]; then echo "release image: test switches are off" > /etc/kiboto-release; fi

# Build metadata arguments injected by CI
ARG BUILD_COMMIT=""
ARG BUILD_DATE=""
# release (a version tag), main (the main branch) or dev (anything else); the weekly report says it
ARG KIBOTO_CHANNEL="dev"
ENV BUILD_COMMIT=${BUILD_COMMIT}
ENV BUILD_DATE=${BUILD_DATE}
ENV KIBOTO_CHANNEL=${KIBOTO_CHANNEL}

# Copy Python backend application
COPY pyproject.toml .
COPY app.py .
COPY backend/ ./backend/
# the units and the install script of a machine of its own: a version taken from this image brings them
COPY packaging/ ./packaging/
# Kiboto's own rclone goes with its code (backend/rclone_bin.py): an update and the install script
# copy packaging/ to a machine of its own, so the same checked program runs there too
COPY --from=rclone-fetch /out/rclone ./packaging/bin/rclone
# and its media programs the same way (packaging/media): fpcalc, ultrahdr_app and their licences
# (licences/ beside them). The VA-API packages above must be the upstream versions pin.env names.
COPY --from=media-tools /out/ ./packaging/bin/
# with the licences of FFmpeg and the libraries built into av.libs (amd64; empty on arm64)
COPY --from=pyav-build /out/licences/ ./packaging/bin/licences/
RUN sh packaging/media/check-debian.sh "$TARGETARCH" "$VARIANT" \
    && mkdir -p packaging/bin/licences/libraw \
    && cp /usr/share/doc/libraw-bin/copyright packaging/bin/licences/libraw/copyright
COPY static/ ./static/

# Persist build commit into filesystem for non-Docker-socket runtime inspection
RUN if [ -n "$BUILD_COMMIT" ]; then echo "$BUILD_COMMIT" > /app/.git_commit; fi

# Overlay freshly built frontend distribution
COPY --from=frontend-builder /build/static/ ./static/

# The third-party packages in this image and their licences, served at /third-party-licences.txt
# (and copied to a machine Kiboto runs with the rest of static/), with the programs pin.env pins
COPY scripts/third_party.py package-lock.json /tmp/licences/
RUN python3 /tmp/licences/third_party.py /tmp/licences/package-lock.json /app/packaging/media/pin.env \
      $( [ "$TARGETARCH" = "amd64" ] && echo /app/packaging/pyav/pin.env ) > /app/static/third-party-licences.txt \
    && rm -rf /tmp/licences

# every 60 s with a bare interpreter (-S -I: no site packages to scan); the app caches its own
# database check (PERF-30)
HEALTHCHECK --interval=60s --timeout=5s --start-period=15s --retries=3 \
    CMD python3 -S -I -c 'import urllib.request, sys, os; port = os.environ.get("PORT", "8082"); sys.exit(0 if urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=4).getcode() == 200 else 1)'

CMD ["python3", "-m", "backend.main"]
