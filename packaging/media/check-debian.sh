#!/bin/sh
# Checks that the VA-API video packages and LibRaw (libraw-bin) Debian 13 installed in the image are
# the upstream versions pinned in pin.env. Debian's own fixes of a pinned version pass (25.0.7-2+deb13u1 is 25.0.7); a move
# to another upstream version stops the build until pin.env is raised after reading its notes.
#
#   sh check-debian.sh <amd64|arm64> <full|core>
#
# Intel's driver is in every amd64 image (Intel makes no arm64 GPU), Mesa's in the full image of both
# processors; vainfo comes with either, so the core arm64 image, with no driver, has neither. LibRaw
# is in every image.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
. "$here/pin.env"

arch=${1:?amd64 or arm64}
variant=${2:?full or core}
want="libraw-bin=$LIBRAW_UPSTREAM"
[ "$arch" = amd64 ] && want="$want vainfo=$VAINFO_UPSTREAM intel-media-va-driver-non-free=$INTEL_MEDIA_UPSTREAM"
[ "$variant" = full ] && want="$want vainfo=$VAINFO_UPSTREAM mesa-va-drivers=$MESA_VA_UPSTREAM"
bad=0
for pair in $want; do
  pkg=${pair%%=*}
  pinned=${pair#*=}
  have=$(dpkg-query -W -f='${Version}' "$pkg" 2>/dev/null || true)
  # a Debian version is [epoch:]upstream[+ds1|+dfsg1]-revision
  upstream=${have#*:}
  upstream=${upstream%-*}
  upstream=${upstream%%+*}
  if [ -z "$have" ] || [ "$upstream" != "$pinned" ]; then
    echo "$pkg is ${have:-not installed}; pin.env pins upstream $pinned" >&2
    bad=1
  fi
done
[ "$bad" = 0 ] && echo "VA-API packages and LibRaw are the pinned versions ($arch, $variant)"
exit "$bad"
