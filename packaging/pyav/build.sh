#!/bin/sh
# Builds FFmpeg with VA-API and PyAV from its source against it (the versions pin.env pins), with
# Kiboto's buffersrc patch, for the amd64 image (packaging/pyav/README.md).
#
#   sh build.sh <folder>    puts av, av.libs and av's dist-info in <folder>/site, for the image to put
#                           in place of the av wheel's, and the licences of what is in them in
#                           <folder>/licences/pyav-ffmpeg
#
# Each download must match the SHA-256 pinned in pin.env before anything of it is used. FFmpeg gets
# the configure options of the PyAV 19.0.2 wheel's own FFmpeg, with VA-API added (--enable-vaapi:
# frames decoded, resized and encoded on an Intel graphics chip stay there). Two of the wheel's options
# are left out because Debian 13 has nothing for them, and Kiboto uses neither: libvmaf (a picture
# quality metric) and AMD AMF. --enable-gpl says what the wheel's build hides: libx264 and libx265 are
# GPL, so FFmpeg built with them is under the GPL version 3 or later. --disable-xlib keeps X11 out.
# Needs curl, xz, sha256sum, a C compiler, nasm, pkg-config, python3-dev and python3-venv, patch,
# patchelf, dpkg and the -dev packages of the libraries in the options below (the Dockerfile's
# pyav-build stage installs them).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
. "$here/pin.env"

out=${1:?the folder to put the build in}
mkdir -p "$out"
out=$(cd "$out" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
prefix="$work/ffmpeg"

curl -fsSL --retry 3 -o "$work/ffmpeg.tar.xz" "https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz"
printf '%s  %s\n' "$FFMPEG_SHA256" "$work/ffmpeg.tar.xz" | sha256sum -c - >/dev/null 2>&1 \
  || { echo "FFmpeg $FFMPEG_VERSION's source does not match its pinned checksum" >&2; exit 1; }
tar -xJf "$work/ffmpeg.tar.xz" -C "$work"
src="$work/ffmpeg-$FFMPEG_VERSION"
(
  cd "$src"
  ./configure --prefix="$prefix" --disable-static --enable-shared --disable-programs --disable-doc --disable-debug \
    --disable-libxml2 --disable-lzma --disable-libtheora --disable-libfreetype --disable-libfontconfig \
    --disable-libbluray --disable-libopenjpeg --disable-mediafoundation --disable-xlib \
    --enable-gpl --enable-version3 --enable-alsa --enable-gnutls --enable-libdav1d --enable-libmp3lame \
    --enable-libopus --enable-libsvtav1 --enable-libvpx --enable-libwebp --enable-libxcb --enable-zlib \
    --enable-libx265 --enable-libx264 --enable-nvenc --enable-nvdec --enable-libvpl --enable-vaapi \
    --disable-encoder='avui,dca,mlp,opus,s302m,sonic,sonic_ls,truehd' --disable-decoder=sonic \
    --disable-libjack --disable-indev=jack --disable-filter=gfxcapture
  make -j"$(nproc)"
  make install
)

curl -fsSL --retry 3 -o "$work/av.tar.gz" "https://files.pythonhosted.org/packages/source/a/av/av-$PYAV_VERSION.tar.gz"
printf '%s  %s\n' "$PYAV_SHA256" "$work/av.tar.gz" | sha256sum -c - >/dev/null 2>&1 \
  || { echo "PyAV $PYAV_VERSION's source does not match its pinned checksum" >&2; exit 1; }
tar -xzf "$work/av.tar.gz" -C "$work"
python3 -m venv "$work/venv"
"$work/venv/bin/pip" install --no-cache-dir --require-hashes -r "$here/build-requirements.lock"
(
  cd "$work/av-$PYAV_VERSION"
  # PyAV 19.1 compiles the Cython sources under generated/ (not the Nim sources).
  (cd generated && patch -p1 < "$here/buffersrc-hw-frames.patch")
  PKG_CONFIG_PATH="$prefix/lib/pkgconfig" "$work/venv/bin/pip" wheel --no-cache-dir --no-build-isolation --no-deps -w "$work/wheel" .
)
rm -rf "$out/site"
"$work/venv/bin/pip" install --no-cache-dir --no-deps --no-compile --target "$out/site" "$work"/wheel/av-*.whl
rm -rf "$out/site/bin"
python3 "$here/vendor.py" "$out/site" "$prefix/lib" "$out/licences/pyav-ffmpeg"
cp "$src/LICENSE.md" "$src/COPYING.GPLv3" "$src/COPYING.LGPLv3" "$out/licences/pyav-ffmpeg/"
cp "$work/av-$PYAV_VERSION/LICENSE.txt" "$out/licences/pyav-ffmpeg/PyAV-LICENSE.txt"
cp "$here/buffersrc-hw-frames.patch" "$out/licences/pyav-ffmpeg/"

# with nothing to help it find its libraries: what the image will load
env -u LD_LIBRARY_PATH PYTHONPATH="$out/site" python3 -I -c "
import sys; sys.path.insert(0, '$out/site')
import av, av.filter
d = av.codec.hwaccel.hwdevices_available()
assert av.__version__ == '$PYAV_VERSION', av.__version__
assert 'vaapi' in d and 'qsv' in d, d
av.Codec('h264_qsv', 'w'), av.Codec('libx264', 'w'), av.Codec('hevc_qsv', 'r'), av.filter.Filter('vpp_qsv')
print('PyAV', av.__version__, 'with FFmpeg', av.ffmpeg_version_info, 'devices', ' '.join(d))
"
echo "FFmpeg $FFMPEG_VERSION and PyAV $PYAV_VERSION built: sources sha256 $FFMPEG_SHA256 $PYAV_SHA256"
