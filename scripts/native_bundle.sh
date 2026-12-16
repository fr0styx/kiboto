#!/bin/sh
# Packs Kiboto's native bundle (ADR 0027 option 3) out of a built image:
#
#   sh scripts/native_bundle.sh <kiboto image>@sha256:<digest> <out.tar.zst>
#
# The bundle holds exactly what install.sh (code_from_image) and the updater
# (backend/services/native_update.extract) copy out of the image for a machine of its own: /app's
# backend, static, app.py, requirements.lock and packaging, the build values (build.env) and the
# image's Python packages (site-packages). native.env says which Python those packages are for and
# which image they came from. It is the amd64 image's content: the bundle is for 64-bit PCs, as
# Kiboto OS is. Nothing of the image runs: a container is made from it, read and removed.
# Needs Docker, tar and zstd.
set -eu
image=${1:-}
out=${2:-}
case "$image" in *@sha256:*) ;; *) echo "usage: native_bundle.sh <image>@sha256:<digest> <out.tar.zst>" >&2; exit 2 ;; esac
[ -n "$out" ] || { echo "usage: native_bundle.sh <image>@sha256:<digest> <out.tar.zst>" >&2; exit 2; }
case $out in /*) ;; *) out=$PWD/$out ;; esac
work=$(mktemp -d)
cid=""
done_() {
  [ -z "$cid" ] || docker rm "$cid" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap done_ EXIT
docker pull -q --platform linux/amd64 "$image" >/dev/null
cid=$(docker create --platform linux/amd64 "$image" true)
mkdir "$work/b"
for part in backend static app.py requirements.lock packaging; do
  docker cp "$cid:/app/$part" "$work/b/" || { echo "the image has no /app/$part: it is not a Kiboto version" >&2; exit 1; }
done
env_of() { docker inspect "$cid" --format '{{range .Config.Env}}{{println .}}{{end}}'; }
env_of | grep -E '^(BUILD_COMMIT|BUILD_DATE|KIBOTO_IMAGE_VARIANT|KIBOTO_CHANNEL)=' > "$work/b/build.env" || true
site=$(env_of | sed -n 's/^KIBOTO_SITE=//p')
python=$(printf '%s\n' "$site" | sed -n 's#^/opt/kiboto/.*/python\([0-9][0-9]*\.[0-9][0-9]*\)/site-packages$#\1#p')
[ -n "$python" ] || { echo "the image does not say where its Python packages are (KIBOTO_SITE=$site)" >&2; exit 1; }
docker cp "$cid:$site" "$work/b/site-packages"
printf 'PYTHON=%s\nIMAGE=%s\n' "$python" "$image" > "$work/b/native.env"
# the same bytes for the same image: names in order, owned by root, no machine's user names
(cd "$work/b" && find . -mindepth 1 -maxdepth 1 | LC_ALL=C sort | sed 's#^\./##' > "$work/list")
tar -C "$work/b" --sort=name --owner=0 --group=0 --numeric-owner -cf - -T "$work/list" | zstd -q -12 -T0 -o "$out" -f
echo "$out: $(du -h "$out" | cut -f1), $(sha256sum "$out" | cut -d' ' -f1)"
