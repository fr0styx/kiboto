#!/bin/sh
# The Sigstore signature of a Kiboto image as one file, for an install image's offline folder
# (docs/adr/0027-fast-os-install.md, option 4):
#
#   sh scripts/offline_signature.sh <kiboto image>@sha256:<digest> <out.json> [--main]
#
# install.sh checks that Kiboto's build service signed the version it installs (must_be_signed). With
# this file in the offline folder as kiboto-image.sigstore.json, it checks it there, against the trust
# root Kiboto carries, so the first start needs no network for it; the check itself is the same. The
# signature is fetched from the registry and checked here with the image's own signature code before it
# is written: for a version tag only, or with --main for a build of the main branch too. Nothing of the
# image runs but that check. Needs Docker.
set -eu
image=${1:-}
out=${2:-}
case "$image" in
  *@sha256:????????????????????????????????????????????????????????????????) ;;
  *) echo "usage: offline_signature.sh <image>@sha256:<digest> <out.json> [--main]" >&2; exit 2 ;;
esac
[ -n "$out" ] || { echo "usage: offline_signature.sh <image>@sha256:<digest> <out.json> [--main]" >&2; exit 2; }
tags=1
[ "${3:-}" = --main ] && tags=0
check='import sys
from backend.services import image_signature as s
digest, tags_only = sys.argv[1], sys.argv[2] == "1"
verifier = s.trust_verifier()
for bundle in s.fetch_bundles(digest):
    try:
        s.verify_bundle(bundle, digest, verifier, tags_only)
    except Exception as exc:
        print(f"not this one: {exc}", file=sys.stderr)
        continue
    sys.stdout.buffer.write(bundle)
    sys.exit(0)
sys.exit("no signature of this image by the build service verifies")'
rm -f "$out.part"
if ! docker run --rm --entrypoint python3 "$image" -c "$check" "${image#*@}" "$tags" > "$out.part" || [ ! -s "$out.part" ]; then
  rm -f "$out.part"
  echo "offline_signature.sh: the signature of $image could not be fetched or does not verify" >&2
  exit 1
fi
mv "$out.part" "$out"
echo "$out: the signature of $image, checked"
