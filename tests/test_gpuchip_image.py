"""FFmpeg with VA-API and PyAV from source for the amd64 image (packaging/pyav, the Dockerfile's
pyav-build stage): pinned and checked like the other things the image builds, the same av version as
requirements.lock, the wheel's FFmpeg options with VA-API added, and the libraries put beside av the way
the wheel does. The build itself runs in the image build (CI), which checks VA-API and Quick Sync are in."""

import importlib.util
import os
import re
import shlex
import stat

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYAV = os.path.join(ROOT, "packaging", "pyav")

spec = importlib.util.spec_from_file_location("pyav_vendor", os.path.join(PYAV, "vendor.py"))
vendor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vendor)

# The PyAV 19.0.2 wheel's FFmpeg configure options (its libavutil's avutil_configuration())
WHEEL_OPTIONS = (
    "--disable-static --enable-shared --disable-programs --disable-doc --disable-libxml2 --disable-lzma "
    "--disable-libtheora --disable-libfreetype --disable-libfontconfig --disable-libbluray --disable-libopenjpeg "
    "--disable-mediafoundation --enable-version3 --enable-alsa --enable-gnutls --enable-libdav1d --enable-libmp3lame "
    "--enable-libopus --enable-libsvtav1 --enable-libvmaf --enable-libvpx --enable-libwebp --enable-libxcb "
    "--enable-zlib --enable-libx265 --enable-libx264 --enable-nvenc --enable-nvdec --enable-amf --enable-libvpl "
    "--disable-encoder='avui,dca,mlp,opus,s302m,sonic,sonic_ls,truehd' --disable-decoder=sonic --disable-libjack "
    "--disable-indev=jack --disable-filter=gfxcapture"
)


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def _pin():
    return dict(
        line.strip().split("=", 1) for line in _read("packaging", "pyav", "pin.env").splitlines() if "=" in line
    )


def _configure_options():
    script = _read("packaging", "pyav", "build.sh")
    call = re.search(r"\./configure (.*?)\n  make", script, re.S).group(1)
    return shlex.split(call.replace("\\\n", " "))


def test_pyav_is_the_version_and_source_requirements_lock_pins():
    pin = _pin()
    lock = _read("requirements.lock")
    block = re.search(r"^av==(\S+) \\\n((?:\s+--hash=sha256:\w+ ?\\?\n?)+)", lock, re.M)
    assert block.group(1) == pin["PYAV_VERSION"]
    assert f"--hash=sha256:{pin['PYAV_SHA256']}" in block.group(2)
    assert re.fullmatch(r"[0-9a-f]{64}", pin["FFMPEG_SHA256"]) and re.fullmatch(
        r"\d+\.\d+(\.\d+)?", pin["FFMPEG_VERSION"]
    )


def test_the_build_tools_are_pinned_with_hashes_inside_what_pyav_asks_for():
    lock = _read("packaging", "pyav", "build-requirements.lock")
    pins = dict(re.findall(r"^([a-z]+)==(\S+) \\", lock, re.M))
    assert set(pins) == {"cython", "setuptools"}
    version = lambda v: tuple(int(x) for x in v.split(".")[:2])  # noqa: E731
    assert (3, 3) <= version(pins["cython"]) < (4, 0) and version(pins["setuptools"]) >= (78, 0)
    for name in pins:
        assert re.search(rf"^{name}==\S+ \\\n\s+--hash=sha256:[0-9a-f]{{64}}", lock, re.M)


def test_ffmpeg_gets_the_wheel_s_options_with_va_api_and_the_gpl_said():
    ours = _configure_options()
    wheel = shlex.split(WHEEL_OPTIONS)
    left_out = {"--enable-libvmaf", "--enable-amf"}  # not in Debian 13; Kiboto uses neither
    assert [o for o in wheel if o not in ours] == sorted(left_out, key=wheel.index)
    added = [o for o in ours if o not in wheel and not o.startswith("--prefix=")]
    assert added == ["--disable-debug", "--disable-xlib", "--enable-gpl", "--enable-vaapi"]


def test_the_sources_are_checked_before_anything_of_them_is_used():
    script = _read("packaging", "pyav", "build.sh")
    assert script.index("sha256sum -c") < script.index("tar -xJf")
    assert script.index('"$PYAV_SHA256" "$work/av.tar.gz" | sha256sum -c') < script.index('tar -xzf "$work/av.tar.gz"')
    assert script.index('--require-hashes -r "$here/build-requirements.lock"') < script.index('pip" wheel')
    assert 'cd generated && patch -p1 < "$here/buffersrc-hw-frames.patch"' in script
    assert "'vaapi' in d and 'qsv' in d" in script


def test_the_patch_touches_only_the_buffer_source_and_says_it_is_offered_upstream():
    patch = _read("packaging", "pyav", "buffersrc-hw-frames.patch")
    assert re.findall(r"^\+\+\+ b/(\S+)$", patch, re.M) == ["av/filter/graph.py", "include/avfilter.pxd"]
    assert "av_buffersrc_parameters_set" in patch and "hw_frames_ctx" in patch
    readme = _read("packaging", "pyav", "README.md")
    assert "offered upstream" in readme and "buffersrc-hw-frames.patch" in readme


def test_the_image_builds_it_on_amd64_only_and_swaps_it_in_the_same_layer_as_the_wheel():
    docker = _read("Dockerfile")
    stage = docker[docker.index("AS pyav-build") : docker.index("# Stage 2: Production runtime image")]
    assert "COPY packaging/pyav/ /pyav/" in stage and stage.count("COPY ") == 1  # cached until it changes
    assert 'if [ "$TARGETARCH" = "amd64" ]' in stage and "mkdir -p /out/licences" in stage
    assert "APT_DAY" not in stage
    install = docker[docker.index("from=pyav-build,source=/out") :]
    install = install[: install.index("\nCOPY ")]
    assert install.index("pip install --no-compile --require-hashes -r requirements.lock") < install.index(
        'cp -a /tmp/pyav/site/. "$KIBOTO_SITE/"'
    )
    assert 'rm -rf "$KIBOTO_SITE/av" "$KIBOTO_SITE/av.libs"' in install and "'qsv' in d" in install
    assert "COPY --from=pyav-build /out/licences/ ./packaging/bin/licences/" in docker
    assert '[ "$TARGETARCH" = "amd64" ] && echo /app/packaging/pyav/pin.env' in docker


# --- vendor.py: the libraries beside av ----------------------------------------------------------


@pytest.mark.parametrize(
    "soname,kept",
    [
        ("libc.so.6", True),
        ("libm.so.6", True),
        ("libstdc++.so.6", True),
        ("libz.so.1", True),
        ("libva.so.2", True),
        ("libva-drm.so.2", True),
        ("libdrm.so.2", True),
        ("libvpl.so.2", True),
        ("ld-linux-x86-64.so.2", True),
        ("libx264.so.164", False),
        ("libavcodec.so.63", False),
        ("libgnutls.so.30", False),
        ("libvaapi-other.so.1", False),
        ("libzstd.so.1", False),
    ],
)
def test_the_machine_keeps_its_c_library_and_its_va_api(soname, kept):
    assert bool(vendor.SYSTEM.match(soname)) is kept


def test_a_library_copied_gets_part_of_its_hash_in_its_name(tmp_path):
    lib = tmp_path / "libx264.so.164"
    lib.write_bytes(b"x264")
    assert re.fullmatch(r"libx264-[0-9a-f]{8}\.so\.164", vendor.hashed_name("libx264.so.164", str(lib)))
    assert vendor.hashed_name("libavcodec.so.63", str(lib)).startswith("libavcodec-")


def _site(tmp_path):
    site = tmp_path / "site"
    (site / "av" / "codec").mkdir(parents=True)
    (site / "av" / "_core.so").write_bytes(b"core")
    (site / "av" / "codec" / "codec.so").write_bytes(b"codec")
    (site / "av" / "__init__.py").write_text("")
    info = site / "av-19.0.2.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Name: av\n")
    (info / "RECORD").write_text("old\n")
    lib = tmp_path / "ffmpeg"
    lib.mkdir()
    (lib / "libavcodec.so.63").write_bytes(b"avcodec")
    (tmp_path / "libx264.so.164").write_bytes(b"x264")
    return site, lib


def test_vendoring_copies_renames_points_each_file_at_av_libs_and_writes_record(tmp_path, monkeypatch):
    site, lib = _site(tmp_path)
    x264 = str(tmp_path / "libx264.so.164")
    calls = []

    def run(*cmd, env=None):
        calls.append(cmd)
        if cmd[:2] == ("patchelf", "--print-needed"):
            return "libavcodec.so.63\nlibc.so.6\n" if cmd[2].endswith(".so") else "libx264.so.164\nlibva.so.2\n"
        return ""

    def resolved(path, lib_dir):
        libs = str(site / "av.libs")
        if lib_dir:  # before: where ldd finds them with FFmpeg's folder
            return {
                "libavcodec.so.63": str(lib / "libavcodec.so.63"),
                "libx264.so.164": x264,
                "libc.so.6": "/lib/libc.so.6",
            }
        return {"libavcodec.so.63": f"{libs}/libavcodec-x.so.63", "libc.so.6": "/lib/libc.so.6"}

    monkeypatch.setattr(vendor, "run", run)
    monkeypatch.setattr(vendor, "resolved", resolved)
    monkeypatch.setattr(vendor, "keep_licence", lambda path, licences: calls.append(("licence", path)))
    vendor.main(str(site), str(lib), str(tmp_path / "licences"))

    copied = sorted(os.listdir(site / "av.libs"))
    assert [re.sub(r"-[0-9a-f]{8}", "-H", n) for n in copied] == ["libavcodec-H.so.63", "libx264-H.so.164"]
    assert all(os.stat(site / "av.libs" / n).st_mode & stat.S_IXUSR for n in copied)
    new = {n.split("-")[0]: n for n in copied}
    rpaths = {os.path.relpath(c[3], site): c[2] for c in calls if c[:2] == ("patchelf", "--set-rpath")}
    assert rpaths["av/_core.so"] == "$ORIGIN/../av.libs" and rpaths["av/codec/codec.so"] == "$ORIGIN/../../av.libs"
    assert rpaths[f"av.libs/{new['libx264']}"] == "$ORIGIN"
    replaced = {(os.path.relpath(c[4], site), c[2], c[3]) for c in calls if c[:2] == ("patchelf", "--replace-needed")}
    assert ("av/_core.so", "libavcodec.so.63", new["libavcodec"]) in replaced
    assert (f"av.libs/{new['libavcodec']}", "libx264.so.164", new["libx264"]) in replaced
    assert not any("libva.so.2" in c or "libc.so.6" in c for c in replaced)
    order = [c[0] for c in calls if c[0] in ("strip", "patchelf") and c[1] != "--print-needed"]
    assert order.index("patchelf") > max(i for i, c in enumerate(order) if c == "strip")  # strip first
    assert ("licence", x264) in calls

    record = (site / "av-19.0.2.dist-info" / "RECORD").read_text().splitlines()
    assert "av-19.0.2.dist-info/RECORD,," in record and "old" not in record
    assert any(r.startswith(f"av.libs/{new['libx264']},sha256=") for r in record)
    assert any(r.startswith("av/codec/codec.so,sha256=") and r.endswith(",5") for r in record)


def test_vendoring_stops_when_a_module_still_loads_a_library_from_elsewhere(tmp_path, monkeypatch):
    site, lib = _site(tmp_path)
    monkeypatch.setattr(vendor, "run", lambda *cmd, env=None: "")
    monkeypatch.setattr(vendor, "keep_licence", lambda path, licences: None)
    x264 = str(tmp_path / "libx264.so.164")
    monkeypatch.setattr(vendor, "resolved", lambda path, lib_dir: {"libx264.so.164": x264})
    with pytest.raises(SystemExit, match="still loads"):
        vendor.main(str(site), str(lib), str(tmp_path / "licences"))


def test_vendoring_needs_the_av_modules_and_one_dist_info(tmp_path):
    with pytest.raises(SystemExit, match="no av modules"):
        vendor.main(str(tmp_path), str(tmp_path), str(tmp_path / "licences"))
    (tmp_path / "av").mkdir()
    with pytest.raises(SystemExit, match="one av dist-info"):
        vendor.rewrite_record(str(tmp_path))


def test_a_library_ldd_cannot_find_stops_the_build(monkeypatch):
    monkeypatch.setattr(vendor, "run", lambda *cmd, env=None: "\tlibx265.so.215 => not found\n")
    with pytest.raises(SystemExit, match="not here"):
        vendor.resolved("/x/av/_core.so", "/x/lib")
    out = (
        "\tlinux-vdso.so.1 (0x7ff)\n\tlibx264.so.164 => /usr/lib/libx264.so.164 (0x7f)\n"
        "\tlibavcodec-1a2b3c4d.so.63 => /s/av/../av.libs/libavcodec-1a2b3c4d.so.63 (0x7e)\n"
    )
    monkeypatch.setattr(vendor, "run", lambda *cmd, env=None: out)
    assert vendor.resolved("/x/av/_core.so", "/x/lib") == {
        "libx264.so.164": "/usr/lib/libx264.so.164",
        "libavcodec-1a2b3c4d.so.63": "/s/av.libs/libavcodec-1a2b3c4d.so.63",
    }
