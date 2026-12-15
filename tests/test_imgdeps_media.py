"""IMGDEPS: the image carries Chromaprint's fpcalc, Google's libultrahdr (ultrahdr_app) and the VA-API
video drivers with vainfo, each pinned (packaging/media/pin.env) and each download checked, and
backend.media_tools says whether each one can be used. The Dockerfile checks below fail when a later
change drops one of them."""

import hashlib
import io
import os
import pathlib
import re
import shutil
import subprocess
import tarfile

import pytest

from backend import media_tools

ROOT = pathlib.Path(__file__).resolve().parents[1]
MEDIA = ROOT / "packaging" / "media"


def _pin() -> dict[str, str]:
    out = {}
    for line in (MEDIA / "pin.env").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


def _dockerfile() -> str:
    return (ROOT / "Dockerfile").read_text(encoding="utf-8")


def _exe(path: pathlib.Path, body: str) -> str:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return str(path)


# --- what is pinned ----------------------------------------------------------------------------
def test_every_download_is_pinned_by_version_and_sha256():
    pin = _pin()
    assert re.fullmatch(r"v\d+\.\d+\.\d+", pin["FPCALC_VERSION"])
    assert re.fullmatch(r"v\d+\.\d+\.\d+", pin["ULTRAHDR_VERSION"])
    for key in ("FPCALC_SHA256_AMD64", "FPCALC_SHA256_ARM64", "ULTRAHDR_SHA256"):
        assert re.fullmatch(r"[0-9a-f]{64}", pin[key]), key
    assert pin["FPCALC_SHA256_AMD64"] != pin["FPCALC_SHA256_ARM64"]
    for key in ("VAINFO_UPSTREAM", "INTEL_MEDIA_UPSTREAM", "MESA_VA_UPSTREAM", "LIBRAW_UPSTREAM"):
        assert re.fullmatch(r"\d+\.\d+\.\d+", pin[key]), key


def test_the_scripts_check_each_download_against_the_pin():
    fetch = (MEDIA / "fetch-fpcalc.sh").read_text(encoding="utf-8")
    assert "sha256sum -c" in fetch and "$FPCALC_SHA256_AMD64" in fetch and "$FPCALC_SHA256_ARM64" in fetch
    assert "https://github.com/acoustid/chromaprint/releases/download/$FPCALC_VERSION/" in fetch
    build = (MEDIA / "build-ultrahdr.sh").read_text(encoding="utf-8")
    assert "sha256sum -c" in build and "$ULTRAHDR_SHA256" in build
    assert "https://github.com/google/libultrahdr/archive/refs/tags/$ULTRAHDR_VERSION.tar.gz" in build
    assert "-DUHDR_BUILD_DEPS=OFF" in build and "-DUHDR_ENABLE_HEIF=OFF" in build  # no download in the build
    assert build.index("sha256sum -c") < build.index("cmake -S")


# --- the image keeps all three -----------------------------------------------------------------
def test_the_image_builds_fpcalc_and_ultrahdr_and_keeps_them_beside_the_code():
    docker = _dockerfile()
    stage = re.search(r"^FROM debian:13-slim@sha256:[0-9a-f]{64} AS media-tools$", docker, re.M)
    assert stage, "the media-tools stage is pinned by digest like every other base image"
    assert "--platform" not in docker[docker.rfind("\n", 0, stage.start()) : stage.end()]  # built per processor
    assert "RUN sh /media/fetch-fpcalc.sh /out && sh /media/build-ultrahdr.sh /out" in docker
    assert "COPY packaging/media/ /media/" in docker
    final = docker.index("# Stage 2: Production runtime image")
    copy = docker.index("COPY --from=media-tools /out/ ./packaging/bin/")
    assert copy > docker.index("COPY packaging/ ./packaging/") > final
    assert 'RUN sh packaging/media/check-debian.sh "$TARGETARCH" "$VARIANT"' in docker[copy:]


def test_the_image_installs_the_vaapi_drivers_and_vainfo_for_each_processor():
    docker = _dockerfile()
    intel = re.search(r'RUN if \[ "\$TARGETARCH" = "amd64" \]; then \\\n(.*?)\n    fi\n', docker, re.S)
    assert intel, "Intel's driver is installed for amd64 only (there is no arm64 package)"
    for pkg in ("intel-media-va-driver-non-free", "libvpl2", "vainfo"):
        assert pkg in intel.group(1).split(), pkg
    full = re.search(r'RUN if \[ "\$VARIANT" = "full" \]; then \\\n    apt-get update(.*?)rm -rf', docker, re.S)
    assert full
    packages = re.findall(r"^\s+([a-z0-9][a-z0-9.+-]+) \\$", full.group(1), re.M)
    assert "mesa-va-drivers" in packages and "vainfo" in packages
    assert "intel-media-va-driver-non-free" not in docker[full.start() :]  # never asked of arm64


def test_the_image_installs_libraw_and_keeps_its_licence_beside_the_other_programs():
    docker = _dockerfile()
    install = re.search(
        r"^RUN apt-get update && apt-get install -y --no-install-recommends libraw-bin \\\n", docker, re.M
    )
    assert install and install.start() < docker.index("ARG VARIANT=full")  # every image, core too
    assert "test -x /usr/bin/dcraw_emu" in docker
    copy = docker.index("COPY --from=media-tools /out/ ./packaging/bin/")
    assert "cp /usr/share/doc/libraw-bin/copyright packaging/bin/licences/libraw/copyright" in docker[copy:]
    tools = re.search(r'^TOOLS="(.*?)"$', (ROOT / "packaging" / "install.sh").read_text(encoding="utf-8"), re.M | re.S)
    assert tools and "libraw-bin" in tools.group(1).split()  # Kiboto OS: installs and updates add it


def test_the_licence_list_is_made_with_the_pinned_programs():
    docker = _dockerfile()
    assert "third_party.py /tmp/licences/package-lock.json /app/packaging/media/pin.env" in docker
    assert (MEDIA / "licences" / "chromaprint-LICENSE.md").is_file()
    assert "LGPL 2.1" in (MEDIA / "licences" / "chromaprint-LICENSE.md").read_text(encoding="utf-8")


# --- fetch-fpcalc.sh ---------------------------------------------------------------------------
def _fake_curl(bin_dir: pathlib.Path, serve: pathlib.Path) -> None:
    """A curl that hands out `serve` for any address, written to its -o path, and records the address."""
    _exe(
        bin_dir / "curl",
        f'while [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift ;; http*) echo "$1" >> "{bin_dir}/asked" ;; esac; shift; done\n'
        f'cp "{serve}" "$out"\n',
    )


def _fpcalc_archive(tmp_path: pathlib.Path, version: str, said: str) -> pathlib.Path:
    folder = f"chromaprint-fpcalc-{version}-linux-x86_64"
    program = f"#!/bin/sh\necho '{said}'\n".encode()
    archive = tmp_path / f"{folder}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo(f"{folder}/fpcalc")
        info.size, info.mode = len(program), 0o755
        tar.addfile(info, io.BytesIO(program))
    return archive


def _script_copy(tmp_path: pathlib.Path, name: str, **pins: str) -> pathlib.Path:
    """The script beside a pin.env with some values changed (the script reads the one beside it)."""
    here = tmp_path / "media"
    shutil.copytree(MEDIA, here)
    text = (MEDIA / "pin.env").read_text(encoding="utf-8")
    for key, value in pins.items():
        text = re.sub(rf"^{key}=.*$", f"{key}={value}", text, flags=re.M)
    (here / "pin.env").write_text(text, encoding="utf-8")
    return here / name


def _run(script: pathlib.Path, bin_dir: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}
    return subprocess.run(["sh", str(script), *args], capture_output=True, text=True, env=env, timeout=60)


def test_fpcalc_is_kept_only_when_the_archive_is_the_pinned_one(tmp_path):
    version = _pin()["FPCALC_VERSION"].removeprefix("v")
    archive = _fpcalc_archive(tmp_path, version, f"fpcalc version {version} (FFmpeg Lavc62.11.100)")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_curl(bin_dir, archive)
    out = tmp_path / "out"

    refused = _run(MEDIA / "fetch-fpcalc.sh", bin_dir, str(out), "amd64")  # the real pin: other bytes
    assert refused.returncode == 1 and "does not match its pinned checksum" in refused.stderr
    assert not out.exists()

    script = _script_copy(
        tmp_path, "fetch-fpcalc.sh", FPCALC_SHA256_AMD64=hashlib.sha256(archive.read_bytes()).hexdigest()
    )
    kept = _run(script, bin_dir, str(out), "amd64")
    assert kept.returncode == 0, kept.stderr
    assert os.access(out / "fpcalc", os.X_OK)
    assert (out / "licences" / "chromaprint" / "LICENSE.md").read_bytes() == (
        MEDIA / "licences" / "chromaprint-LICENSE.md"
    ).read_bytes()
    asked = (bin_dir / "asked").read_text().split()
    assert asked[-1].endswith(f"/v{version}/chromaprint-fpcalc-{version}-linux-x86_64.tar.gz")


def test_fpcalc_that_says_another_version_is_not_kept(tmp_path):
    version = _pin()["FPCALC_VERSION"].removeprefix("v")
    archive = _fpcalc_archive(tmp_path, version, "fpcalc version 1.5.1")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_curl(bin_dir, archive)
    script = _script_copy(
        tmp_path, "fetch-fpcalc.sh", FPCALC_SHA256_AMD64=hashlib.sha256(archive.read_bytes()).hexdigest()
    )
    done = _run(script, bin_dir, str(tmp_path / "out"), "amd64")
    assert done.returncode == 1 and "not fpcalc" in done.stderr
    assert not (tmp_path / "out" / "fpcalc").exists()
    other = _run(script, bin_dir, str(tmp_path / "out"), "riscv64")
    assert other.returncode == 2 and "no pinned fpcalc" in other.stderr


def test_libultrahdr_source_that_is_not_the_pinned_one_is_never_built(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    other = tmp_path / "other.tar.gz"
    other.write_bytes(b"not the release")
    _fake_curl(bin_dir, other)
    _exe(bin_dir / "cmake", f'echo cmake >> "{bin_dir}/built"\n')
    done = _run(MEDIA / "build-ultrahdr.sh", bin_dir, str(tmp_path / "out"))
    assert done.returncode == 1 and "does not match its pinned checksum" in done.stderr
    assert not (bin_dir / "built").exists() and not (tmp_path / "out").exists()


# --- check-debian.sh ---------------------------------------------------------------------------
def _dpkg(bin_dir: pathlib.Path, versions: dict[str, str]) -> None:
    cases = "".join(f'  *" {pkg}") printf %s "{ver}" ;;\n' for pkg, ver in versions.items())
    _exe(bin_dir / "dpkg-query", f'case " $*" in\n{cases}  *) exit 1 ;;\nesac\n')


def test_debian_fixes_of_a_pinned_version_pass_and_another_version_stops_the_build(tmp_path):
    pin = _pin()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    good = {
        "vainfo": f"{pin['VAINFO_UPSTREAM']}+ds1-2",
        "intel-media-va-driver-non-free": f"{pin['INTEL_MEDIA_UPSTREAM']}+ds1-1",
        "mesa-va-drivers": f"1:{pin['MESA_VA_UPSTREAM']}-2+deb13u3",
        "libraw-bin": f"{pin['LIBRAW_UPSTREAM']}-2+deb13u1",
    }
    _dpkg(bin_dir, good)
    for arch in ("amd64", "arm64"):
        for variant in ("full", "core"):
            done = _run(MEDIA / "check-debian.sh", bin_dir, arch, variant)
            assert done.returncode == 0, (arch, variant, done.stderr)

    _dpkg(bin_dir, {**good, "mesa-va-drivers": "26.0.1-1"})
    moved = _run(MEDIA / "check-debian.sh", bin_dir, "arm64", "full")
    assert moved.returncode == 1 and "mesa-va-drivers is 26.0.1-1" in moved.stderr
    assert _run(MEDIA / "check-debian.sh", bin_dir, "amd64", "core").returncode == 0  # core has no Mesa

    _dpkg(bin_dir, {**good, "libraw-bin": "0.22.0-1"})
    moved = _run(MEDIA / "check-debian.sh", bin_dir, "arm64", "core")
    assert moved.returncode == 1 and "libraw-bin is 0.22.0-1" in moved.stderr  # LibRaw in every image

    _dpkg(bin_dir, {"mesa-va-drivers": good["mesa-va-drivers"], "libraw-bin": good["libraw-bin"]})
    missing = _run(MEDIA / "check-debian.sh", bin_dir, "amd64", "core")
    assert missing.returncode == 1 and "vainfo is not installed" in missing.stderr
    assert _run(MEDIA / "check-debian.sh", bin_dir, "arm64", "core").returncode == 0  # LibRaw alone


# --- backend.media_tools: presence from the files alone, no program started -------------------
@pytest.fixture
def no_programs(tmp_path, monkeypatch):
    own = tmp_path / "own"
    own.mkdir()
    monkeypatch.setattr(media_tools, "OWN_BIN", str(own))
    monkeypatch.setattr(media_tools.shutil, "which", lambda name, **_kw: None)
    monkeypatch.setattr(media_tools, "DRI", str(tmp_path / "dri"))
    monkeypatch.setattr(media_tools, "DRIVERS", str(tmp_path / "lib" / "*" / "dri" / "*_drv_video.so"))
    return own


@pytest.fixture
def nothing_starts(monkeypatch):
    def refuse(*_a, **_kw):
        raise AssertionError("media_tools started a program")

    for name in ("run", "Popen", "check_output", "call"):
        monkeypatch.setattr(subprocess, name, refuse)


def test_its_own_program_comes_first_then_the_one_on_path(no_programs, monkeypatch):
    assert media_tools.program("fpcalc") == ""
    monkeypatch.setattr(media_tools.shutil, "which", lambda name, **_kw: f"/opt/x/{name}")
    assert media_tools.program("fpcalc") == "/opt/x/fpcalc"
    own = _exe(no_programs / "fpcalc", "exit 0\n")
    assert media_tools.program("fpcalc") == own
    (no_programs / "ultrahdr_app").write_text("")  # there but not executable
    (no_programs / "ultrahdr_app").chmod(0o644)
    assert media_tools.program("ultrahdr_app") == "/opt/x/ultrahdr_app"


def test_its_own_programs_and_pins_live_beside_the_code():
    assert str(ROOT / "packaging" / "bin") == media_tools.OWN_BIN
    assert str(MEDIA / "pin.env") == media_tools.PIN


def test_nothing_is_available_without_the_programs(no_programs, nothing_starts):
    assert media_tools.fpcalc_version() == ""
    assert media_tools.ultrahdr_version() == ""
    assert media_tools.vaapi_drivers() == [] and not media_tools.vaapi_ready()
    assert media_tools.libraw_version() == ""
    assert media_tools.available() == {"fpcalc": False, "vaapi": False, "ultrahdr": False, "libraw": False}


def test_the_versions_are_the_pinned_ones_and_no_program_is_run(no_programs, nothing_starts):
    pin = _pin()
    _exe(no_programs / "fpcalc", "exit 1\n")  # never run: what it would say does not count
    _exe(no_programs / "ultrahdr_app", "exit 1\n")
    assert media_tools.pinned() == pin
    assert media_tools.fpcalc_version() == pin["FPCALC_VERSION"].removeprefix("v")
    assert media_tools.ultrahdr_version() == pin["ULTRAHDR_VERSION"].removeprefix("v")
    assert media_tools.available()["fpcalc"] and media_tools.available()["ultrahdr"]
    assert not media_tools.available()["libraw"]
    _exe(no_programs / "dcraw_emu", "exit 1\n")
    assert media_tools.libraw_version() == pin["LIBRAW_UPSTREAM"] and media_tools.available()["libraw"]


def test_without_the_pin_file_no_version_is_claimed(no_programs, nothing_starts, tmp_path, monkeypatch):
    _exe(no_programs / "fpcalc", "exit 0\n")
    monkeypatch.setattr(media_tools, "PIN", str(tmp_path / "missing.env"))
    assert media_tools.pinned() == {} and media_tools.fpcalc_version() == ""


def test_vaapi_needs_a_gpu_passed_in_a_driver_and_vainfo(tmp_path, no_programs, nothing_starts):
    assert not media_tools.vaapi_ready()
    dri = pathlib.Path(media_tools.DRI)
    dri.mkdir()
    (dri / "card0").write_text("")
    (dri / "renderD129").write_text("")
    (dri / "renderD128").write_text("")
    assert media_tools.render_nodes() == [str(dri / "renderD128"), str(dri / "renderD129")]
    assert not media_tools.vaapi_ready()  # no driver installed yet
    drivers = tmp_path / "lib" / "x86_64-linux-gnu" / "dri"
    drivers.mkdir(parents=True)
    for name in ("radeonsi_drv_video.so", "iHD_drv_video.so", "radeonsi_dri.so"):
        (drivers / name).write_text("")
    assert media_tools.vaapi_drivers() == ["iHD", "radeonsi"]
    assert not media_tools.vaapi_ready()  # vainfo missing
    _exe(no_programs / "vainfo", "exit 1\n")
    assert media_tools.vaapi_ready()
    assert media_tools.available() == {"fpcalc": False, "vaapi": True, "ultrahdr": False, "libraw": False}
    for node in dri.glob("renderD*"):
        node.unlink()
    assert not media_tools.vaapi_ready()  # the GPU is not passed in


def test_media_tools_starts_no_program():
    """ADR 0006: presence is read from files; the batch that first uses the tools runs them."""
    import ast

    tree = ast.parse((ROOT / "backend" / "media_tools.py").read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    modules = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not {"subprocess", "asyncio"} & (imported | modules)
    assert "os.system" not in ast.unparse(tree) and "popen" not in ast.unparse(tree).lower()
