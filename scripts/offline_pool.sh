#!/bin/sh
# Puts Debian's own packages for a Kiboto OS install into an install image's offline folder
# (docs/adr/0027-fast-os-install.md, option 4):
#
#   sh scripts/offline_pool.sh <offline folder> [<file naming the .deb files on Debian's netinst image>]
#
# The folder gets, in Debian's own layout, the packages the installer's upgrade and Kiboto's first
# start install (packaging/install.sh: TOOLS and FIRST_START; the kernel, boot loader, splash and SSH
# server the installer adds; Debian's standard system) with everything they need, and Debian's own
# signed lists of the same moment (InRelease, and Packages.xz exactly as InRelease names it). Nothing
# in it is made or signed here: apt on the machine checks the lists with Debian's keys and every
# package against them, as for Debian's servers (packaging/image/stick-source.sh, install.sh).
# Packages Debian's netinst image already carries at the same version, and which its installer always
# installs from there (priority required or important, and the kernel), are left out.
# Before it ends, apt reads the folder as the machine will (its signature, the lists, every file the
# first start needs) and stops the build when anything is missing or does not match.
# Runs Debian 13's own apt: here when this is Debian 13 and root, else in a debian:13 container.
set -eu
out=${1:-}
netinst=${2:-}
[ -n "$out" ] || { echo "usage: offline_pool.sh <offline folder> [<netinst .deb list>]" >&2; exit 2; }
here=$(cd "$(dirname "$0")/.." && pwd)
case $out in /*) ;; *) out=$PWD/$out ;; esac
case $netinst in "" | /*) ;; *) netinst=$PWD/$netinst ;; esac
DEBIAN=${KIBOTO_POOL_DEBIAN:-http://deb.debian.org/debian}
SECURITY=${KIBOTO_POOL_SECURITY:-http://security.debian.org/debian-security}
KEYS=/usr/share/keyrings/debian-archive-keyring.gpg
APT_HELPER=${KIBOTO_APT_HELPER:-/usr/lib/apt/apt-helper}

say() { printf '%s\n' "$*"; }
die() { printf 'offline_pool.sh: %s\n' "$*" >&2; exit 1; }

# what install.sh installs: an install script from before this step lists no FIRST_START and takes
# nothing from the medium, so its image gets no packages
install_sh=$here/packaging/install.sh
FIRST=$(sed -n 's/^FIRST_START="\(.*\)"$/\1/p' "$install_sh")
if [ -z "$FIRST" ]; then
  say "This install script takes no Debian packages from the install medium: none are put on it."
  exit 0
fi
TOOLS=$(sed -n '/^TOOLS="/,/"$/p' "$install_sh" | sed 's/^TOOLS=//' | tr -d '"\\' | tr '\n' ' ')
[ -n "$TOOLS" ] || die "install.sh names no TOOLS"
# what Debian's installer adds beside its standard system: the answer file's own packages, the kernel,
# the boot loader with Secure Boot's, SSH, and what the encrypted entry needs
INCLUDE=$(sed -n 's/^d-i pkgsel\/include string //p' "$here/packaging/image/preseed.cfg")
DI="$INCLUDE linux-image-amd64 grub-efi-amd64 grub-efi-amd64-signed shim-signed openssh-server task-ssh-server btrfs-progs cryptsetup-initramfs lvm2"

if [ "${KIBOTO_POOL_HERE:-}" != 1 ] && ! { [ "$(id -u)" = 0 ] && command -v apt-get >/dev/null 2>&1 && grep -qs '^13\.' /etc/debian_version; }; then
  mkdir -p "$out"
  set -- docker run --rm -v "$here:/src:ro" -v "$out:/out" -e "KB_OWNER=$(id -u):$(id -g)"
  [ -z "$netinst" ] || set -- "$@" -v "$netinst:/netinst.txt:ro"
  set -- "$@" debian:13 sh /src/scripts/offline_pool.sh /out
  [ -z "$netinst" ] || set -- "$@" /netinst.txt
  exec "$@"
fi

work=$(mktemp -d)
done_() {
  rm -rf "$work"
  [ -z "${KB_OWNER:-}" ] || chown -R "$KB_OWNER" "$out/debian" "$out/debian-security" 2>/dev/null || true
}
trap done_ EXIT
rm -rf "$out/debian" "$out/debian-security"
mkdir -p "$out" "$work/conf.d" "$work/sources.d" "$work/preferences.d" "$work/lists/partial" \
  "$work/archives/partial" "$work/cache" "$work/state" "$work/log" "$work/check/lists/partial"
: > "$work/status"

# apt of its own, with nothing of this machine's settings (no installed packages either, so it names
# everything a package needs)
conf() {  # conf <sources file> <lists folder>
  cat <<CONF
Dir::Etc::main "/dev/null";
Dir::Etc::parts "$work/conf.d";
Dir::Etc::sourcelist "$1";
Dir::Etc::sourceparts "$work/sources.d";
Dir::Etc::preferences "$work/preferences";
Dir::Etc::preferencesparts "$work/preferences.d";
Dir::State "$work/state";
Dir::State::lists "$2";
Dir::State::status "$work/status";
Dir::Cache "$work/cache";
Dir::Cache::archives "$work/archives";
Dir::Log "$work/log";
APT::Architecture "amd64";
APT::Architectures { "amd64"; };
APT::Install-Recommends "false";
APT::Sandbox::User "root";
Acquire::Languages "none";
Acquire::Retries "3";
CONF
}
cat > "$work/debian.sources" <<SRC
Types: deb
URIs: $DEBIAN
Suites: trixie trixie-updates
Components: main contrib non-free non-free-firmware
Signed-By: $KEYS

Types: deb
URIs: $SECURITY
Suites: trixie-security
Components: main contrib non-free non-free-firmware
Signed-By: $KEYS
SRC
conf "$work/debian.sources" "$work/lists" > "$work/apt.conf"
APT_CONFIG=$work/apt.conf
export APT_CONFIG

say "Reading Debian's lists (checked with Debian's keys)..."
apt-get -q update >/dev/null
at() {  # how apt names the files it keeps for a server: deb.debian.org_debian
  printf '%s' "$1" | sed 's#^[a-z]*://##; s#/*$##; s#/#_#g'
}
lists() {  # the list file apt keeps for a suite's InRelease
  printf '%s/lists/%s_dists_%s_InRelease' "$work" "$(at "$1")" "$2"
}
for s in "$DEBIAN trixie" "$DEBIAN trixie-updates" "$SECURITY trixie-security"; do
  # shellcheck disable=SC2086
  f=$(lists $s)
  [ -s "$f" ] || die "Debian's list for ${s#* } did not arrive (no network, or not signed with Debian's keys)"
done

# Debian's package lists of every part the image carries (trixie, trixie-updates, trixie-security),
# as apt checked them with Debian's keys. From them: each package's checksum, keyed by its path in
# its archive as the image holds it (debian/pool/... or debian-security/pool/updates/...), and
# Debian's standard system (what the installer's standard task installs) and base (what it installs
# from its own image before anything else).
deb_at=$(at "$DEBIAN")_dists_
sec_at=$(at "$SECURITY")_dists_
: > "$work/Packages"
: > "$work/sums"
for f in $(apt-get indextargets --format '$(FILENAME)' 'Created-By: Packages'); do
  [ -f "$f" ] || continue
  case ${f##*/} in
    "$deb_at"*) top=debian ;;
    "$sec_at"*) top=debian-security ;;
    *) continue ;;
  esac
  "$APT_HELPER" cat-file "$f" > "$work/list"
  cat "$work/list" >> "$work/Packages"
  awk -v top="$top" 'BEGIN { RS = ""; FS = "\n" }
    {
      fn = ""; s = ""
      for (i = 1; i <= NF; i++) {
        if ($i ~ /^Filename: /) fn = substr($i, 11)
        else if ($i ~ /^SHA256: /) s = substr($i, 9)
      }
      if (fn != "" && s ~ /^[0-9a-f]+$/ && length(s) == 64) print top "/" fn, s
    }' "$work/list" >> "$work/sums"
done
[ -s "$work/sums" ] || die "Debian's lists name no package checksums"
awk -v std="$work/standard" -v base="$work/base" 'BEGIN { RS = ""; FS = "\n" }
  {
    n = ""; p = ""; a = ""
    for (i = 1; i <= NF; i++) {
      if ($i ~ /^Package: /) n = substr($i, 10)
      else if ($i ~ /^Priority: /) p = substr($i, 11)
      else if ($i ~ /^Architecture: /) a = substr($i, 15)
    }
    if (n == "" || (a != "amd64" && a != "all")) next
    if (p == "required" || p == "important" || p == "standard") print n > std
    if (p == "required" || p == "important") print n > base
  }' "$work/Packages"
[ -s "$work/standard" ] && [ -s "$work/base" ] || die "Debian's lists name no standard system"
sort -u -o "$work/standard" "$work/standard"
sort -u -o "$work/base" "$work/base"

# one set, so that where a package may take one of several others, it is the one the machine takes
want="$FIRST $TOOLS $DI $(tr '\n' ' ' < "$work/standard")"
# shellcheck disable=SC2086
if ! apt-get -q -y install --print-uris $want > "$work/uris.raw" 2> "$work/why"; then
  say "Debian's standard system and Kiboto's packages could not be taken together ($(tail -1 "$work/why")): only Kiboto's and the installer's own go on the image."
  want="$FIRST $TOOLS $DI"
  # shellcheck disable=SC2086
  apt-get -q -y install --print-uris $want > "$work/uris.raw"
fi
grep "^'" "$work/uris.raw" > "$work/uris" || die "apt named no packages"
say "Fetching $(wc -l < "$work/uris" | tr -d ' ') packages (checked against Debian's lists)..."
# shellcheck disable=SC2086
apt-get -q -y install --download-only $want >/dev/null

# each package where Debian's own list says it is (apt: 'URI' file size hash, the URI's path
# escaped), with the SHA-256 that list names for that very path. A package no list names, or whose
# checksum apt gives otherwise, stops the build.
awk -v deb="$DEBIAN/" -v sec="$SECURITY/" '
  function hexv(x) { x = tolower(x); return index("0123456789abcdef", substr(x, 1, 1)) * 16 + index("0123456789abcdef", substr(x, 2, 1)) - 17 }
  function dec(s,   o) {
    o = ""
    while (match(s, /%[0-9A-Fa-f][0-9A-Fa-f]/)) { o = o substr(s, 1, RSTART - 1) sprintf("%c", hexv(substr(s, RSTART + 1, 2))); s = substr(s, RSTART + 3) }
    return o s
  }
  FNR == NR { listed[$1] = $2; next }
  {
    uri = $1; gsub(/\047/, "", uri)
    if (index(uri, deb) == 1) dest = "debian/" dec(substr(uri, length(deb) + 1))
    else if (index(uri, sec) == 1) dest = "debian-security/" dec(substr(uri, length(sec) + 1))
    else { print "not from Debian: " uri > "/dev/stderr"; exit 1 }
    if (dest ~ /\.\./ || dest !~ /^[A-Za-z0-9\/._+~-]+$/) { print "an odd path in the list of Debian: " dest > "/dev/stderr"; exit 1 }
    if (!(dest in listed)) { print "no checksum in the lists of Debian for " dest " (apt gave: " $4 ")" > "/dev/stderr"; exit 1 }
    given = tolower($4)
    if (index(given, "sha256:") == 1 && substr(given, 8) != listed[dest]) { print "apt and the list of Debian disagree on " dest > "/dev/stderr"; exit 1 }
    print dest, $2, "sha256", listed[dest]
  }' "$work/sums" "$work/uris" > "$work/plan"
kept=0
left=0
: > "$work/left-out"
while read -r dest store kind sum; do
  case $dest in *..* | /* | *[!A-Za-z0-9/._+~-]*) die "an odd path in Debian's list: $dest" ;; esac
  case $kind in sha256 | sha512) ;; *) die "no SHA-256 or SHA-512 checksum for $dest" ;; esac
  name=${store%%_*}
  file=${dest##*/}
  if [ -n "$netinst" ] && grep -qxF "$file" "$netinst"; then
    case $name in linux-image-*) base=1 ;; *) base=0 ;; esac
    if grep -qxF "$name" "$work/base"; then base=1; fi
    if [ "$base" = 1 ]; then
      printf '%s\n' "$file" >> "$work/left-out"
      left=$((left + 1))
      continue
    fi
  fi
  mkdir -p "$out/${dest%/*}"
  cp "$work/archives/$store" "$out/$dest"
  printf '%s  %s\n' "$sum" "$out/$dest" | "${kind}sum" -c - >/dev/null || die "$dest is not the package Debian's list names"
  kept=$((kept + 1))
done < "$work/plan"

# Debian's lists for each part, exactly as its InRelease names them
index_files() {  # index_files <folder> <suite> <server>
  d=$out/$1/dists/$2
  mkdir -p "$d"
  cp "$(lists "$3" "$2")" "$d/InRelease"
  for comp in main contrib non-free non-free-firmware; do
    sum=$(awk -v f="$comp/binary-amd64/Packages.xz" '/^SHA256:/ { s = 1; next } /^[^ ]/ { s = 0 } s && $3 == f { print $1; exit }' "$d/InRelease")
    [ -n "$sum" ] || die "Debian's $2 list names no $comp/binary-amd64/Packages.xz"
    mkdir -p "$d/$comp/binary-amd64"
    at=$3/dists/$2/$comp/binary-amd64
    "$APT_HELPER" download-file "$at/by-hash/SHA256/$sum" "$d/$comp/binary-amd64/Packages.xz" "SHA256:$sum" >/dev/null 2>&1 \
      || "$APT_HELPER" download-file "$at/Packages.xz" "$d/$comp/binary-amd64/Packages.xz" "SHA256:$sum" >/dev/null \
      || die "Debian's $2 $comp list could not be fetched as its InRelease names it"
    printf '%s  %s\n' "$sum" "$d/$comp/binary-amd64/Packages.xz" | sha256sum -c - >/dev/null \
      || die "Debian's $2 $comp list is not the one its InRelease names"
  done
}
index_files debian trixie "$DEBIAN"
index_files debian trixie-updates "$DEBIAN"
index_files debian-security trixie-security "$SECURITY"

# The folder read as the machine reads it (the same source as install.sh's): Debian's keys, the
# lists, and every package the first start installs there, or left out as already on Debian's image
cat > "$work/medium.sources" <<SRC
Types: deb
URIs: file:$out/debian
Suites: trixie
Components: main contrib non-free non-free-firmware
Signed-By: $KEYS
By-Hash: no
Languages: none

Types: deb
URIs: file:$out/debian
Suites: trixie-updates
Components: main contrib non-free non-free-firmware
Signed-By: $KEYS
By-Hash: no
Languages: none
Check-Valid-Until: no

Types: deb
URIs: file:$out/debian-security
Suites: trixie-security
Components: main contrib non-free non-free-firmware
Signed-By: $KEYS
By-Hash: no
Languages: none
Check-Valid-Until: no
SRC
conf "$work/medium.sources" "$work/check/lists" > "$work/check.conf"
APT_CONFIG=$work/check.conf apt-get -q update >/dev/null || die "apt does not take the folder as a package source"
# shellcheck disable=SC2086
APT_CONFIG=$work/check.conf apt-get -q -y install --print-uris $FIRST $TOOLS > "$work/check.raw" \
  || die "the folder does not hold what the first start installs"
missing=0
for uri in $(grep "^'" "$work/check.raw" | cut -d"'" -f2); do
  case $uri in
    "file:$out/"*) ;;
    *) die "the folder's own lists point elsewhere: $uri" ;;
  esac
  path=$(printf '%s\n' "${uri#file:}" | awk '{ while (match($0, /%[0-9A-Fa-f][0-9A-Fa-f]/)) { h = tolower(substr($0, RSTART + 1, 2)); c = sprintf("%c", index("0123456789abcdef", substr(h, 1, 1)) * 16 + index("0123456789abcdef", substr(h, 2, 1)) - 17); $0 = substr($0, 1, RSTART - 1) c substr($0, RSTART + 3) } print }')
  [ -f "$path" ] || grep -qxF "${path##*/}" "$work/left-out" || { say "  missing: ${path#"$out"/}"; missing=$((missing + 1)); }
done
[ "$missing" = 0 ] || die "$missing package(s) the first start installs are not in the folder"

mb=$(du -sm "$out/debian" "$out/debian-security" | awk '{ s += $1 } END { print s }')
say "Debian's packages on the install image: $kept files, $mb MB, with Debian's signed lists ($left left out: already on Debian's own image)"
