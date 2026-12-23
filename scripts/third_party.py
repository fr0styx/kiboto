"""Lists the third-party packages bundled in Kiboto's image, with their licences.

    python scripts/third_party.py [package-lock.json [packaging/media/pin.env [packaging/pyav/pin.env]]] > third-party-licences.txt

Run at image build time (Dockerfile), so the list is always that image's: the Python packages
installed in it (from their metadata), the frontend packages compiled into its pages (from
package-lock.json, those that are not development tools), the programs fetched or built for it
(the versions packaging/media/pin.env pins, and on amd64 FFmpeg and PyAV built from their source as
packaging/pyav/pin.env pins them), and the operating system's Debian packages with their
versions (dpkg), with where Debian publishes their source and the project's written offer for the
GPL source, as the install USB image's NOTICE.txt makes it."""

from __future__ import annotations

import importlib.metadata
import json
import shutil
import subprocess
import sys

UNKNOWN = "see the package"


def _python_licence(meta) -> str:
    expr = (meta.get("License-Expression") or "").strip()
    if expr:
        return expr
    classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    classifiers = [c for c in classifiers if c != "OSI Approved"]
    if classifiers:
        return ", ".join(sorted(set(classifiers)))
    text = (meta.get("License") or "").strip()
    return text if text and "\n" not in text and len(text) <= 60 else UNKNOWN


def python_packages() -> list[tuple[str, str, str]]:
    seen = {}
    for dist in importlib.metadata.distributions():
        name = dist.metadata.get("Name") or ""
        if name and name.lower() not in seen:
            seen[name.lower()] = (name, dist.version, _python_licence(dist.metadata))
    return sorted(seen.values(), key=lambda r: r[0].lower())


def frontend_packages(lock_path: str) -> list[tuple[str, str, str]]:
    with open(lock_path, encoding="utf-8") as f:
        packages = json.load(f).get("packages") or {}
    rows = []
    for path, info in packages.items():
        if not path or info.get("dev") or info.get("devOptional"):
            continue
        name = path.rsplit("node_modules/", 1)[-1]
        rows.append((name, str(info.get("version") or ""), str(info.get("license") or UNKNOWN)))
    return sorted(set(rows), key=lambda r: r[0].lower())


# Third-party code kept in the repository as published, not installed from package-lock.json
# (frontend/vendor/<name>/ holds it with its LICENSE and NOTICE; spice-html5, served as its own files, with its
# COPYING files): name, version, licence, where it
# comes from, and the SHA-256 of the file the pages are built from (tests/test_third_party.py checks it).
VENDORED = [
    (
        "JASSUB",
        "2.5.38",
        "MIT",
        "JASSUB (npm jassub 2.5.38, dist/jassub.js and dist/worker; Kiboto's changes in its NOTICE)",
        "frontend/vendor/jassub/jassub.js",
        "10fdd135facebceac0fc9c01cace5e2a356e057e9ebb426c463b0f4f84c15ea3",
    ),
    (
        "JASSUB libass WebAssembly",
        "2.5.38",
        "LGPL-2.1-or-later AND (FTL OR GPL-2.0-or-later) AND MIT AND MIT-Modern-Variant AND ISC AND NTP AND Zlib AND BSL-1.0",
        "libass, FreeType, FriBidi, HarfBuzz, Expat, Brotli as JASSUB 2.5.38 builds them (npm jassub, dist/wasm, "
        "also jassub-worker-modern.wasm, the build for newer browsers); source: https://github.com/ThaUnknown/jassub tag v2.5.38",
        "frontend/vendor/jassub/wasm/jassub-worker.wasm",
        "314197e1d0ea9baca8b8605247f02a61789fd835c700c2d426de2d872829d3ab",
    ),
    (
        "Liberation Sans",
        "2.00.5",
        "OFL-1.1",
        "the fallback subtitle font JASSUB ships (npm jassub 2.5.38, dist/default.woff2)",
        "frontend/vendor/jassub/default.woff2",
        "886929903707c5bb28b07cd2eed69921b3d5ef5c49c73a0dd1e187ebf6546a4c",
    ),
    (
        "abslink",
        "1.3.1",
        "Apache-2.0",
        "abslink (npm abslink 1.3.1, src/abslink.js, src/types.js, adapters/w3c.js), used by JASSUB",
        "frontend/vendor/jassub/abslink/abslink.js",
        "f63dc9e81851891ea4a2109d1f6b76505c58713c6527eb84239941d12870dc4e",
    ),
    (
        "guacamole-common-js",
        "1.6.0",
        "Apache-2.0",
        "Apache Guacamole (npm guacamole-common-js 1.6.0, dist/esm/guacamole-common.js)",
        "frontend/vendor/guacamole-common-js/guacamole-common.js",
        "f20bc31886ba5ab65f42dae6915728f4a24825773fd61823c0c6db194b157edd",
    ),
    (
        "hls.js",
        "1.7.5",
        "Apache-2.0",
        "hls.js (npm hls.js 1.7.5, dist/hls.light.min.mjs)",
        "frontend/vendor/hlsjs/hls.light.min.mjs",
        "963b9f6d1ada1a71db6b57eaa548c1b71f48a4c249940b2a0b487b1f668c98ba",
    ),
    (
        "hls.js",
        "1.7.5",
        "Apache-2.0",
        "hls.js with audio tracks (npm hls.js 1.7.5, dist/hls.min.mjs)",
        "frontend/vendor/hlsjs/hls.min.mjs",
        "64d469ad9bb075166d42348a6b71e41239835bbb0c30af7e47ec492203adb849",
    ),
    (
        "libpgs-js",
        "0.9.0",
        "MIT",
        "libpgs-js (npm libpgs 0.9.0, dist/libpgs.js, with core-js 3.50.0 (MIT) built in; unmodified)",
        "frontend/vendor/libpgs/libpgs.js",
        "4eed3112dae7d3bfc766edada40fe5d13de07c2925db099f84b06b707f2f6d5b",
    ),
    (
        "libpgs-js worker",
        "0.9.0",
        "MIT",
        "libpgs-js (npm libpgs 0.9.0, dist/libpgs.worker.js, with core-js 3.50.0 (MIT) built in; unmodified)",
        "frontend/vendor/libpgs/libpgs.worker.js",
        "5460e671c1db4377ef6b42b95c63f24a47d474b5ec3f56b0da4f2cd96f442435",
    ),
    (
        "spice-html5",
        "0.3.0",
        "LGPL-3.0-or-later AND MIT AND BSD-3-Clause AND X11",
        "spice-html5 (https://gitlab.freedesktop.org/spice/spice-html5, tag spice-html5-0.3.0: src/ with"
        " src/thirdparty/, COPYING, COPYING.LESSER and README, unmodified; served as its own files,"
        " frontend/vendor/spice-html5-0.3.0.sha256 lists each file's SHA-256)",
        "frontend/vendor/spice-html5-0.3.0/src/main.js",
        "5f171f1121fd66f14f9714a0bf89a987687e27e871c0922eef0b0e0729332e21",
    ),
]
VENDORED_NOTICE = [
    "JASSUB: Copyright (c) 2021-2022 JASSUB contributors; Copyright (c) 2017-2021 JavascriptSubtitlesOctopus contributors.",
    "Portions of this software are copyright (c) The FreeType Project (www.freetype.org). All rights reserved.",
    "Liberation Sans: Digitized data copyright (c) 2010 Google Corporation. Copyright (c) 2012 Red Hat, Inc.",
    "guacamole-common-js: Apache Guacamole. Copyright 2020 The Apache Software Foundation.",
    "This product includes software developed at The Apache Software Foundation (https://www.apache.org/).",
    "hls.js: Copyright (c) 2017 Dailymotion (http://www.dailymotion.com).",
    "hls.js derives parts from videojs-contrib-hls: Copyright (c) 2013-2015 Brightcove.",
    "libpgs-js: Copyright (c) 2024 David Schulte. core-js (built into libpgs-js): Copyright (c) 2013-2025",
    "Denis Pushkarev (zloirock.ru), 2025-2026 CoreJS Company (core-js.io).",
    "spice-html5: Copyright (C) 2012 by Jeremy P. White and the spice-html5 authors (LGPL-3.0-or-later,",
    "its source as published is the files themselves); jsbn, prng4, rng, rsa: Copyright (c) 2003-2005 Tom Wu;",
    "sha1: Copyright Paul Johnston 2000 - 2009; atKeynames: Copyright 1990,91 by Thomas Roell,",
    "Copyright (c) 1994-2003 by The XFree86 Project, Inc.",
]


# Programs fetched or built when the image is built (packaging/media, IMGDEPS), kept in
# packaging/bin with their licence texts in packaging/bin/licences: name, the pin.env key of its
# version, licence, where its source is ({v} is the version).
PROGRAMS = [
    (
        "fpcalc (Chromaprint)",
        "FPCALC_VERSION",
        "LGPL-2.1-or-later: Chromaprint's own code is MIT, FFmpeg's audio part built in is LGPL-2.1-or-later",
        "the makers' Linux build, https://github.com/acoustid/chromaprint/releases/tag/v{v}"
        " (its FFmpeg: https://github.com/acoustid/ffmpeg-build)",
    ),
    (
        "ultrahdr_app (libultrahdr)",
        "ULTRAHDR_VERSION",
        "Apache-2.0 and MIT, with libjpeg-turbo built in (IJG, BSD-3-Clause, Zlib)",
        "built from https://github.com/google/libultrahdr/releases/tag/v{v}",
    ),
    (
        "FFmpeg (amd64, in the av package's av.libs)",
        "FFMPEG_VERSION",
        "GPL-3.0-or-later: FFmpeg's own code is LGPL-2.1-or-later, built with --enable-version3 and with"
        " libx264 and libx265 (GPL-2.0-or-later), as the av wheel's FFmpeg is",
        "built with VA-API from https://ffmpeg.org/releases/ffmpeg-{v}.tar.xz (packaging/pyav/build.sh)",
    ),
    (
        "PyAV (amd64)",
        "PYAV_VERSION",
        "BSD-3-Clause",
        "built from its source, https://pypi.org/project/av/{v}/, with packaging/pyav/buffersrc-hw-frames.patch",
    ),
]
PROGRAMS_NOTICE = [
    "libultrahdr: This product includes Gain Map technology under license by Adobe.",
    "libjpeg-turbo: This software is based in part on the work of the Independent JPEG Group.",
    "ultrahdr_app and the amd64 fpcalc have the GNU C Library (LGPL-2.1-or-later) built in; the",
    "written offer above covers its source too.",
    "FFmpeg (amd64): the av package's av.libs also holds the Debian 13 builds of the libraries it is",
    "built with (libx264, libx265, dav1d, libvpx, SVT-AV1, Opus, LAME, libwebp, GnuTLS, ALSA, libxcb",
    "and what they need), as the av wheel does; their licences are in packaging/bin/licences/pyav-ffmpeg",
    "and their source is found by the versions of their Debian packages. The written offer covers them.",
]


def read_pin(path: str) -> dict[str, str]:
    """The KEY=value lines of a pin.env file."""
    with open(path, encoding="utf-8") as f:
        pairs = [line.strip().split("=", 1) for line in f if "=" in line and not line.lstrip().startswith("#")]
    return {k: v for k, v in pairs}


def programs(pin: dict[str, str]) -> list[tuple[str, str, str, str]]:
    """The fetched and built programs with the versions pinned: name, version, licence, source."""
    rows = []
    for name, key, licence, source in PROGRAMS:
        version = pin.get(key, "").removeprefix("v")
        if version:
            rows.append((name, version, licence, source.format(v=version)))
    return rows


def debian_packages() -> list[tuple[str, str]]:
    """The image's Debian packages and their versions; none where there is no dpkg (a test)."""
    if not shutil.which("dpkg-query"):
        return []
    done = subprocess.run(  # noqa: S603,S607
        ["dpkg-query", "-W", "-f=${binary:Package} ${Version}\\n"], capture_output=True, text=True, check=False
    )
    rows = [tuple(line.split(" ", 1)) for line in done.stdout.splitlines() if " " in line]
    return sorted((name, version) for name, version in rows)


OS_NOTICE = [
    "The operating system in this image is Debian 13. Debian and the software in it are free",
    "software under their own licences, mostly the GNU General Public License; each package's",
    "licence is in /usr/share/doc/<package>/copyright inside the image. Debian publishes the source",
    "code of every package it has published, by version: https://snapshot.debian.org/",
    "",
    "Two parts come from outside Debian's main section:",
    "- the ZFS tools (zfsutils-linux and its libraries, full image only), from Debian's",
    "  trixie-backports, under the CDDL;",
    "- Intel's media driver (intel-media-va-driver-non-free, amd64 only), for converting videos",
    "  with Intel Quick Sync. Its own licence is Expat (MIT-style); Debian files it as non-free",
    "  because its GPU kernels come without source. It is used only when /dev/dri is passed in.",
    "",
    "LibRaw (Debian's libraw-bin and libraw23t64, every image): Kiboto runs its dcraw_emu program to",
    "develop RAW photos when the household turns that on. LibRaw is Copyright LibRaw LLC and is",
    "under the GNU Lesser General Public License 2.1 or the Common Development and Distribution",
    "License 1.0, at your choice; its licence text is in /usr/share/doc/libraw-bin/copyright and in",
    "packaging/bin/licences/libraw/copyright. Its source is at https://snapshot.debian.org/package/libraw/",
    "(by the version listed below) and https://www.libraw.org/download; the written offer below",
    "covers it too.",
    "",
    "compsize (Debian's btrfs-compsize, every image): Kiboto runs it to measure what compression saves",
    "on a btrfs pool, only when an administrator asks. compsize is Copyright 2017 Adam Borowski and is",
    "under the GNU General Public License 2.0 or later; two files it carries from the Linux kernel and",
    "btrfs-progs (radix-tree, kerncompat.h) are under the GNU General Public License 2.0. The licence",
    "text is in /usr/share/doc/btrfs-compsize/copyright. Its source is at",
    "https://snapshot.debian.org/package/btrfs-compsize/ (by the version listed below) and",
    "https://github.com/kilobyte/compsize; the written offer below covers it too.",
    "",
    "Written offer: for three years after a Kiboto release carrying this image was published, the",
    "Kiboto project gives anyone who asks the complete corresponding source code of the GPL and LGPL",
    "software in this image, for no more than the cost of making and sending the copy. Ask in an",
    'issue titled "Source request" at https://github.com/fr0styx/kiboto/issues, naming the Kiboto',
    "release. Kiboto adds no change to any of that software.",
    "",
]


def render(
    python: list[tuple[str, str, str]],
    frontend: list[tuple[str, str, str]],
    debian: list[tuple[str, str]] | None = None,
    built: list[tuple[str, str, str, str]] | None = None,
) -> str:
    out = [
        "Third-party software in this Kiboto image",
        "",
        "Kiboto itself is under the MIT licence (LICENSE in its repository).",
        "",
        *OS_NOTICE,
    ]
    for title, rows in (("Python packages", python), ("Frontend packages", frontend)):
        out += [f"{title} ({len(rows)})", ""]
        out += [f"{name} {version}: {licence}" for name, version, licence in rows]
        out.append("")
    out += [f"Frontend code kept as published ({len(VENDORED)})", ""]
    out += [
        f"{name} {version}: {licence}, from {source}, sha256 {digest}"
        for name, version, licence, source, _, digest in VENDORED
    ]
    out += [*VENDORED_NOTICE, ""]
    built = built or []
    out += [f"Programs fetched or built for this image ({len(built)}), in packaging/bin", ""]
    out += [f"{name} {version}: {licence}, {source}" for name, version, licence, source in built]
    out += [*(PROGRAMS_NOTICE if built else []), ""]
    debian = debian or []
    out += [f"Debian packages ({len(debian)}), with the versions to find their source by", ""]
    out += [f"{name} {version}" for name, version in debian]
    out.append("")
    return "\n".join(out)


def main(argv: list[str]) -> int:
    frontend = frontend_packages(argv[1]) if len(argv) > 1 else []
    pin = {k: v for path in argv[2:4] for k, v in read_pin(path).items()}
    built = programs(pin) if pin else []
    sys.stdout.write(render(python_packages(), frontend, debian_packages(), built))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
