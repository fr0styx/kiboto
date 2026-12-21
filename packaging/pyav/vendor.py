"""Puts the libraries PyAV built from source needs into av.libs beside it, the way PyAV's own wheel does.

    python3 vendor.py <site-packages folder> <FFmpeg's lib folder> <licence folder>

Every library the av package's modules load, except the system ones in SYSTEM, is copied to
<site>/av.libs under a name with part of its SHA-256 in it (libx264-1a2b3c4d.so.164), so no other
copy of it in the same process (Pillow brings its own libwebp) can stand in for it. Each module and
library is stripped, then told that name and where av.libs is ($ORIGIN), and RECORD is written
again. SYSTEM stays with the machine: the C library, zlib, and VA-API, libdrm and oneVPL, which must
be the ones the graphics driver came with (libva2, libva-drm2, libdrm2 and libvpl2 are in Kiboto's
image and its install script). The Debian copyright file of each library copied goes into the licence
folder. Needs ldd, patchelf, strip and dpkg."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import shutil
import subprocess
import sys

SYSTEM = re.compile(
    r"^(linux-vdso|ld-linux-x86-64|libc|libm|libmvec|libdl|libpthread|librt|libresolv|libgcc_s|libstdc\+\+"
    r"|libz|libva|libva-drm|libdrm|libvpl)\.so"
)
LDD = re.compile(r"^\s*(\S+)\s+=>\s+(\S+)")


def run(*cmd: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, env=env).stdout


def needed(path: str) -> list[str]:
    return run("patchelf", "--print-needed", path).split()


def resolved(path: str, lib_dir: str) -> dict[str, str]:
    """Every library the file loads (all the way down), by its name, with where ldd found it."""
    out = run("ldd", path, env={**os.environ, "LD_LIBRARY_PATH": lib_dir})
    if "not found" in out:
        raise SystemExit(f"{path} needs a library that is not here:\n{out}")
    return {
        m.group(1): os.path.normpath(m.group(2))  # $ORIGIN/../av.libs comes back as written
        for m in map(LDD.match, out.splitlines())
        if m and m.group(2).startswith("/")
    }


def keep_licence(path: str, licences: str) -> None:
    """Copies the copyright file of the Debian package the library came from (none: FFmpeg's own)."""
    for candidate in (path, os.path.realpath(path)):
        done = subprocess.run(["dpkg", "-S", candidate], capture_output=True, text=True, check=False)
        if done.returncode == 0:
            package = done.stdout.split(":", 1)[0]
            shutil.copyfile(f"/usr/share/doc/{package}/copyright", os.path.join(licences, f"{package}-copyright"))
            return


def hashed_name(soname: str, path: str) -> str:
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()[:8]
    stem, _, rest = soname.partition(".so")
    return f"{stem}-{digest}.so{rest}"


def record_line(site: str, rel: str) -> str:
    with open(os.path.join(site, rel), "rb") as f:
        data = f.read()
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    return f"{rel},sha256={digest},{len(data)}"


def rewrite_record(site: str) -> None:
    infos = [d for d in os.listdir(site) if d.startswith("av-") and d.endswith(".dist-info")]
    if len(infos) != 1:
        raise SystemExit(f"expected one av dist-info in {site}, found {infos}")
    record = f"{infos[0]}/RECORD"
    rows = []
    for top in ("av", "av.libs", infos[0]):
        for folder, _, files in os.walk(os.path.join(site, top)):
            for name in files:
                rel = os.path.relpath(os.path.join(folder, name), site)
                if rel != record:
                    rows.append(record_line(site, rel))
    rows.append(f"{record},,")
    with open(os.path.join(site, record), "w", encoding="utf-8") as f:
        f.write("\n".join(sorted(rows)) + "\n")


def main(site: str, lib_dir: str, licences: str) -> None:
    site = os.path.abspath(site)
    os.makedirs(licences, exist_ok=True)
    modules = [
        os.path.join(folder, name)
        for folder, _, files in os.walk(os.path.join(site, "av"))
        for name in files
        if name.endswith(".so")
    ]
    if not modules:
        raise SystemExit(f"no av modules in {site}")
    found: dict[str, str] = {}
    for module in modules:
        found.update(resolved(module, lib_dir))
    libs = os.path.join(site, "av.libs")
    os.makedirs(libs, exist_ok=True)
    names = {}
    for soname, path in sorted(found.items()):
        if SYSTEM.match(soname):
            continue
        names[soname] = hashed_name(soname, path)
        copy = os.path.join(libs, names[soname])
        shutil.copyfile(os.path.realpath(path), copy)
        os.chmod(copy, 0o755)
        keep_licence(path, licences)
    vendored = [os.path.join(libs, n) for n in names.values()]
    for path in modules + vendored:  # stripped before patchelf moves their sections
        run("strip", "--strip-unneeded", path)
    for path in vendored:
        run("patchelf", "--set-soname", os.path.basename(path), path)
    for path in modules + vendored:
        for soname in needed(path):
            if soname in names:
                run("patchelf", "--replace-needed", soname, names[soname], path)
        where = "$ORIGIN" if path in vendored else "$ORIGIN/" + os.path.relpath(libs, os.path.dirname(path))
        run("patchelf", "--set-rpath", where, path)
    for path in modules + vendored:  # with no help now: each finds its libraries on its own
        left = [s for s, p in resolved(path, "").items() if not SYSTEM.match(s) and not p.startswith(libs)]
        if left:
            raise SystemExit(f"{path} still loads {left} from outside av.libs")
    rewrite_record(site)
    print(f"av.libs: {len(names)} libraries: {', '.join(sorted(names))}")


if __name__ == "__main__":
    main(*sys.argv[1:4])
