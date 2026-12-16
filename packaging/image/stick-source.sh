#!/bin/sh
# Debian's own packages on the install medium (docs/adr/0027-fast-os-install.md, option 4). A release's
# install image carries, in kiboto/offline, the packages the installer's upgrade and Kiboto's first
# start need, with Debian's own signed lists of the day it was built (InRelease and Packages, as
# Debian's servers give them). They are a package source like any other: apt checks the lists with
# Debian's keys (debian-archive-keyring) and every package against them, so a changed file is refused
# and the installer goes on with Debian's servers, as without them.
# Run by Kiboto's install image only, inside Debian's installer:
#
#   stick-source.sh hooks              preseed/early_command: the step below in the installer's own hooks
#   stick-source.sh generator <file>   apt-setup: the packages into the new system, and their lines
#                                      first in its package sources, before Debian's servers
#   stick-source.sh late               late.sh: those lines go again (the folder stays for the first
#                                      start, which removes it once Kiboto runs); Debian's servers stay
#
# Debian's lists of the security and updates parts say they are valid for a week (Valid-Until): an
# install image is older than that, so for these two lines only apt does not hold their age against
# them. Their signature and every checksum are checked as always; whatever is newer comes from
# Debian's servers, which stay the machine's package sources, and its security fixes as before.
set -eu
T=${KIBOTO_TARGET:-/target}
I=${KIBOTO_INSTALLER_ROOT:-}  # the installer's own root ("" = /); tests point it elsewhere
MEDIUM=${KIBOTO_MEDIUM:-/cdrom/kiboto/offline}
OFF=/var/cache/kiboto/offline
KEYS=/usr/share/keyrings/debian-archive-keyring.gpg
MARK="# Kiboto's install medium:"
LOG=/var/log/kiboto-install-medium.log

say() { printf 'Kiboto: %s\n' "$*"; logger -t kiboto "$*" 2>/dev/null || true; }

# the medium holds Debian's signed lists for each part
has_packages() {
  [ -f "$1/debian/dists/trixie/InRelease" ] && [ -f "$1/debian/dists/trixie-updates/InRelease" ] \
    && [ -f "$1/debian-security/dists/trixie-security/InRelease" ]
}

hooks() {
  has_packages "$MEDIUM" || return 0
  mkdir -p "$I/usr/lib/apt-setup/generators"
  cp "$0" "$I/usr/lib/kiboto-stick-source.sh"
  # apt-setup runs its generators in order and checks each line it is given with apt-get update in the
  # new system; a line that does not pass is written commented out. 05 comes before Debian's own (the
  # install medium 40, the mirror 50, security 91, updates 92), so apt takes a package from the medium
  # when it has that very version.
  printf '#!/bin/sh\nexec sh /usr/lib/kiboto-stick-source.sh generator "$1"\n' > "$I/usr/lib/apt-setup/generators/05kiboto-stick"
  chmod 755 "$I/usr/lib/apt-setup/generators/05kiboto-stick"
}

# the medium's lines, for the folder as the new system sees it ($1)
lines() {
  printf '%s %s\n' "$MARK" "Debian's packages of the day the image was built, checked with Debian's keys (removed at the end of the install)"
  printf 'deb [signed-by=%s by-hash=no lang=none] file:%s/debian trixie main contrib non-free-firmware\n' "$KEYS" "$1"
  printf 'deb [signed-by=%s by-hash=no lang=none check-valid-until=no] file:%s/debian trixie-updates main contrib non-free-firmware\n' "$KEYS" "$1"
  printf 'deb [signed-by=%s by-hash=no lang=none check-valid-until=no] file:%s/debian-security trixie-security main contrib non-free-firmware\n' "$KEYS" "$1"
}

generator() {
  file=$1
  root=${ROOT:-$T}
  # the folder goes into the new system now (late.sh no longer copies it then), whole or not at all
  if ! has_packages "$root$OFF"; then
    rm -rf "$root$OFF" "$root$OFF.part"
    mkdir -p "$root${OFF%/*}"
    cp -a "$MEDIUM" "$root$OFF.part"
    mv "$root$OFF.part" "$root$OFF"
  fi
  lines "$OFF" >> "$file"
  say "Debian's packages on the install medium are offered first; apt checks them with Debian's keys"
}

late() {
  list=$T/etc/apt/sources.list
  [ -f "$list" ] && grep -qs "file:$OFF/" "$list" || return 0
  # in use only when apt-setup's own check passed (a line that failed it is written commented out)
  if grep -qs "^deb .*file:$OFF/debian " "$list"; then
    result="Debian's installer used the install medium's packages: Debian's keys checked their lists"
  else
    result="Debian's installer did not use the install medium's packages: their lists did not pass apt's check, so Debian's servers were used"
  fi
  # the medium's lines go, with the comment apt-setup put above a line that failed its check
  awk -v off="file:$OFF/" -v mark="$MARK" '
    { line[NR] = $0 }
    END {
      for (i = 1; i <= NR; i++) {
        if (index(line[i], off) || index(line[i], mark) == 1) continue
        if (line[i] ~ /^# Line commented out by installer/ && index(line[i + 1], off)) continue
        print line[i]
      }
    }' "$list" > "$list.kiboto"
  cat "$list.kiboto" > "$list"
  rm -f "$list.kiboto"
  mkdir -p "$T${LOG%/*}"
  printf '%s\n' "$result" >> "$T$LOG"
  say "$result"
}

case "${1:-}" in
  hooks) hooks ;;
  generator) generator "${2:?the file apt-setup gives}" ;;
  late) late ;;
  *) echo "usage: stick-source.sh hooks|generator <file>|late" >&2; exit 2 ;;
esac
