#!/bin/sh
# Builds the finished root filesystem of Kiboto OS for the image-based install image (prototype,
# docs/adr/0027-fast-os-install.md, option 7):
#
#   sh scripts/os_image_root.sh <native bundle> <its sha256> <kiboto image>@sha256:<digest> <output folder>
#
# The folder gets filesystem.squashfs (the system Debian's own live-installer copies to the disk),
# filesystem.packages (each package with its version), live-installer.udeb (that part of Debian's
# installer, which Debian's netinst image does not carry), filesystem.record (what went in: Debian's
# signed lists, and every package with its checksum), filesystem.sums (the checksum of each file) and
# filesystem.built (what they came from).
# The system is Debian 13 of one moment, from snapshot.debian.org (packaging/image/os-image/snapshot),
# its lists checked with Debian's keys and every package against them: Debian's standard system and SSH
# server, one kernel, firmware for network cards (os-image/firmware), the splash, install.sh's TOOLS
# (Docker among them), Kiboto's start-up look, and Kiboto's files with their Python packages from its
# native bundle, whose checksum is checked before anything of it is unpacked. ZFS is not in it (Kiboto adds it with the first ZFS pool), nor
# systemd-resolved: install.sh installs that at the network move, so that its way back works as today.
#
# Nothing of one machine is in it: no machine id, SSH host keys, random seed, passwords or keys of any
# kind. Each is made on the installed machine (packaging/image/os-image/installer.sh, Debian's
# installer and the first start); the build stops when it finds one (audit, below).
# Runs in Debian 13 as root, without mounts or extra rights: here when KIBOTO_ROOT_HERE=1, else in a
# debian:13 container. KIBOTO_SNAPSHOT=<YYYYMMDDTHHMMSSZ> takes another moment.
set -eu
umask 022  # folders and files made here go into the image as they are
bundle=${1:-} sum=${2:-} image=${3:-} out=${4:-}
usage="usage: os_image_root.sh <native bundle> <its sha256> <image>@sha256:<digest> <output folder>"
[ -n "$out" ] || { echo "$usage" >&2; exit 2; }
case "$image" in *@sha256:*) ;; *) echo "$usage" >&2; exit 2 ;; esac
here=$(cd "$(dirname "$0")/.." && pwd)
case $out in /*) ;; *) out=$PWD/$out ;; esac
case $bundle in /*) ;; *) bundle=$PWD/$bundle ;; esac
say() { printf '%s\n' "$*"; }
die() { printf 'os_image_root.sh: %s\n' "$*" >&2; exit 1; }
[ -s "$bundle" ] || die "no native bundle at $bundle"
snapshot=${KIBOTO_SNAPSHOT:-$(cat "$here/packaging/image/os-image/snapshot")}
case $snapshot in
  [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z) ;;
  *) die "not a moment of snapshot.debian.org: $snapshot" ;;
esac
mkdir -p "$out"

if [ "${KIBOTO_ROOT_HERE:-}" != 1 ]; then
  exec docker run --rm -v "$here:/src:ro" -v "$bundle:/bundle/${bundle##*/}:ro" -v "$out:/out" \
    -e KIBOTO_ROOT_HERE=1 -e KIBOTO_SNAPSHOT="$snapshot" -e "KB_OWNER=$(id -u):$(id -g)" debian:13 sh -c '
      apt-get update -qq >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends mmdebstrap squashfs-tools zstd ca-certificates >/dev/null 2>&1
      exec sh /src/scripts/os_image_root.sh "$@"' sh "/bundle/${bundle##*/}" "$sum" "$image" /out
fi

printf '%s  %s\n' "$sum" "$bundle" | sha256sum -c --status || die "the native bundle is not the one named (its checksum differs)"
install_sh=$here/packaging/install.sh
TOOLS=$(sed -n '/^TOOLS="/,/"$/p' "$install_sh" | sed 's/^TOOLS=//' | tr -d '"\\' | tr '\n' ' ')
[ -n "$TOOLS" ] || die "install.sh names no TOOLS"
INCLUDE=$(sed -n 's/^d-i pkgsel\/include string //p' "$here/packaging/image/preseed.cfg")
OWN=$(sed 's/#.*//' "$here/packaging/image/os-image/packages" | tr '\n' ' ')
FIRMWARE=$(sed 's/#.*//' "$here/packaging/image/os-image/firmware" | tr '\n' ' ')
KEYS=/usr/share/keyrings/debian-archive-keyring.gpg

work=$(mktemp -d)
done_() {
  rm -rf "${work:?}"
  [ -z "${KB_OWNER:-}" ] || chown -R "$KB_OWNER" "$out" 2>/dev/null || true
}
trap done_ EXIT
root=$work/root
# Debian's lists of the updates and security parts end after a week; the moment is pinned here, so
# their age today is not held against them. Their signature and every checksum are checked as always, and
# below that they were the current ones at the pinned moment.
cat > "$work/debian.sources" <<SRC
Types: deb
URIs: https://snapshot.debian.org/archive/debian/$snapshot
Suites: trixie trixie-updates
Components: main contrib non-free non-free-firmware
Signed-By: $KEYS
Check-Valid-Until: no

Types: deb
URIs: https://snapshot.debian.org/archive/debian-security/$snapshot
Suites: trixie-security
Components: main contrib non-free non-free-firmware
Signed-By: $KEYS
Check-Valid-Until: no
SRC
# live-installer, from the installer's part of the same archive: apt checks it as any package
mkdir -p "$work/udeb/lists/partial" "$work/udeb/parts"
printf 'deb [signed-by=%s] https://snapshot.debian.org/archive/debian/%s trixie main/debian-installer\n' "$KEYS" "$snapshot" > "$work/udeb/sources.list"
udeb() {
  (cd "$work/udeb" && apt-get -qq -o Dir::Etc::sourcelist="$work/udeb/sources.list" -o Dir::Etc::sourceparts="$work/udeb/parts" \
    -o Dir::State::lists="$work/udeb/lists" -o Dir::Cache::pkgcache= -o Dir::Cache::srcpkgcache= -o APT::Sandbox::User=root "$@" >>"$work/log" 2>&1) \
    || { tail -5 "$work/log" >&2; die "live-installer could not be fetched from Debian's archive"; }
}
udeb update
udeb download live-installer
cp "$work"/udeb/live-installer_*_amd64.udeb "$out/live-installer.udeb"

# no file in the image is newer than the pinned moment. Given to the packing alone: with
# SOURCE_DATE_EPOCH set, Python's compiled files check their source's content at every import, which is
# slower than the time and size they check on a machine installed package by package
pinned=$(date -u -d "$(echo "$snapshot" | sed 's/^\(....\)\(..\)\(..\)T\(..\)\(..\)\(..\)Z$/\1-\2-\3 \4:\5:\6/')" +%s)
unset SOURCE_DATE_EPOCH

say "Debian 13 as of $snapshot, with Debian's standard system and what Kiboto uses..."
# (a list that cannot be fetched or checked stops the build: apt alone would only warn)
mmdebstrap --mode=root --variant=important --include=ca-certificates --skip=cleanup/apt --aptopt='APT::Update::Error-Mode "any"' trixie "$root" "$work/debian.sources" >"$work/log" 2>&1 \
  || { tail -30 "$work/log" >&2; die "the base system could not be built"; }
# An older signed list would pass Debian's keys too, and bring packages with faults since fixed
for f in "$root"/var/lib/apt/lists/*_InRelease; do
  sh "$here/scripts/os_image_dates.sh" "$f" "$pinned" || die "Debian's lists are not those of $snapshot"
done
printf '#!/bin/sh\nexit 101\n' > "$root/usr/sbin/policy-rc.d"  # nothing starts while it is built
chmod 755 "$root/usr/sbin/policy-rc.d"
rm -f "$root/etc/apt/apt.conf.d/99mmdebstrap"
apt() {
  DEBIAN_FRONTEND=noninteractive chroot "$root" apt-get -y -q -o Dpkg::Use-Pty=0 "$@" >>"$work/log" 2>&1 \
    || { tail -40 "$work/log" >&2; die "apt-get $1 failed"; }
}
# the kernel's links as Debian's installer sets them, before the kernel comes
printf '# Kernel image management overrides\n# See kernel-img.conf(5) for details\ndo_symlinks = yes\ndo_bootloader = no\ndo_initrd = yes\nlink_in_boot = no\n' > "$root/etc/kernel-img.conf"
# as on a machine installed package by package: Debian's tasks bring what they recommend, the rest does not
# shellcheck disable=SC2086
apt install --no-install-recommends $OWN
apt install '?and(?priority(standard),?not(?name(-microcode$)))' task-ssh-server
# shellcheck disable=SC2086
apt install --no-install-recommends $INCLUDE
# as Debian's installer answers it: Kiboto itself sets when Debian's fixes install
echo 'unattended-upgrades unattended-upgrades/enable_auto_updates boolean false' | chroot "$root" debconf-set-selections
# shellcheck disable=SC2086
apt install --no-install-recommends $TOOLS
# shellcheck disable=SC2086
apt install --no-install-recommends $FIRMWARE
for p in $FIRMWARE; do
  [ -s "$root/usr/share/doc/$p/copyright" ] || die "$p is in the image without its licence"
done
[ "$(ls "$root"/boot/vmlinuz-* | wc -l)" = 1 ] || die "not exactly one kernel in the image"
for p in zfs-dkms zfsutils-linux dkms gcc systemd-resolved; do
  if chroot "$root" dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q ' installed$'; then die "$p must not be in the image"; fi
done

# What went in: the signed lists, and each package with its checksum from them. Every package installed
# must be one of those lists' (apt checked the file it unpacked against that checksum)
record=$out/filesystem.record
{
  echo "# Debian's signed lists (their signature checked with Debian's keys when this was built)"
  (cd "$root/var/lib/apt/lists" && for f in *_InRelease; do
    printf '%s  %s  %s\n' "$(sha256sum "$f" | cut -d' ' -f1)" "$(sed -n 's/^Date: //p' "$f" | head -1)" "$f"
  done)
  echo "# live-installer, and Kiboto's native bundle"
  (cd "$out" && sha256sum live-installer.udeb)
  printf '%s  %s\n' "$sum" "${bundle##*/}"
  echo "# Debian's packages"
} > "$record"
[ "$(grep -c '_InRelease$' "$record")" = 3 ] || die "not all of Debian's three lists are here"
chroot "$root" sh -c "dpkg-query -W -f='\${Package}=\${Version}\n' | xargs apt-cache show" | awk '
  /^Package: / { p = $2 } /^Version: / { v = $2 } /^SHA256: / { h = $2 }
  /^$/ { if (h != "" && !seen[p, v]++) print h "  " p " " v; p = v = h = "" }' | LC_ALL=C sort -k2 > "$work/debs"
chroot "$root" dpkg-query -W -f='${Package} ${Version}\n' | LC_ALL=C sort -u > "$work/installed"
cut -c67- "$work/debs" | LC_ALL=C sort -u | LC_ALL=C comm -13 - "$work/installed" > "$work/unknown"
[ ! -s "$work/unknown" ] || { cat "$work/unknown" >&2; die "packages that are in none of Debian's signed lists"; }
cat "$work/debs" >> "$record"

say "Kiboto's start-up look, and Kiboto itself from its native bundle..."
cp -r "$here/packaging/brand" "$root/tmp/kiboto-brand"
# only its files: this system has no disk of its own, so the boot menu cannot be made here (grub-probe finds
# no device for /), and a start-up file made here would be taken out again below. What is still to be
# written stays noted in the system, and late.sh's run of the same script writes it on the machine, as on
# one installed package by package
chroot "$root" sh /tmp/kiboto-brand/apply.sh /tmp/kiboto-brand files >>"$work/log" 2>&1 \
  || { tail -20 "$work/log" >&2; die "the start-up look could not be put in place"; }
for f in grub initramfs; do
  [ -e "$root/var/lib/kiboto-brand/todo/$f" ] || die "the system does not say that its start-up files ($f) are still to be written"
done
# the image's install script (scripts/os_image_installer.sh) takes Kiboto from here, once it sees
# that this is the bundle and the image it names
kb=$root/var/cache/kiboto/image-bundle
mkdir -p "$kb"
zstd -dcq -- "$bundle" | tar -x -C "$kb" --no-same-owner -f -
for part in backend static app.py requirements.lock packaging native.env site-packages; do
  [ -e "$kb/$part" ] || die "the native bundle has no $part"
done
grep -qx "IMAGE=$image" "$kb/native.env" || die "the native bundle was not packed from $image"
[ "$(sed -n 's/^PYTHON=//p' "$kb/native.env")" = "$(chroot "$root" python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')" ] \
  || die "the native bundle's Python packages are not for this Debian's Python"
rm -f "$kb/native.env"
# which bundle this is, and each of its files as it is now, for install.sh; inside the folder, which it
# takes away once Kiboto runs
(cd "$kb" && find . -type f | LC_ALL=C sort | tr '\n' '\0' | xargs -0 sha256sum) > "$work/ready.sums"
cp "$work/ready.sums" "$kb/image-bundle.sums"
printf '%s %s\n' "$sum" "$image" > "$kb/image-bundle.from"
# The packages are the ones install.sh installs, so the machine is one its run has begun on: without
# this mark it would take the Samba here for one a person set up, and refuse
mkdir -p "$root/etc/kiboto"
: > "$root/etc/kiboto/install-started"
# as install.sh leaves them: it starts Docker itself, once its address range is set, and tgt never
chroot "$root" systemctl disable docker.service tgt.service >>"$work/log" 2>&1 || true

# Nothing of this build, and nothing that must differ between machines (inside the new system: every
# path below is its own)
cat > "$root/tmp/tidy.sh" <<'TIDY'
set -eu
apt-get clean
find /var/lib/apt/lists /var/lib/apt/periodic /var/cache/apt /var/tmp /var/lib/samba/private /var/lib/docker \
  /var/lib/swtpm-localca -mindepth 1 -delete 2>/dev/null || true
mkdir -p /var/lib/apt/lists/partial /var/cache/apt/archives/partial
rm -f /usr/sbin/policy-rc.d /etc/apt/sources.list /etc/apt/sources.list.d/*
rm -f /etc/resolv.conf /etc/hostname /etc/hosts /boot/initrd.img-* /boot/grub/grub.cfg
rm -f /etc/machine-id /var/lib/dbus/machine-id /etc/ssh/ssh_host_* /var/lib/systemd/random-seed \
  /var/lib/systemd/credential.secret /etc/nvme/hostid /etc/nvme/hostnqn /etc/popularity-contest.conf
find /var/log -type f -exec sh -c ': > "$1"' _ {} \;
TIDY
chroot "$root" sh /tmp/tidy.sh || die "the build's own files could not be taken out"
find "${root:?}/tmp" "${root:?}/run" -mindepth 1 -delete

# The build stops when anything of the kind is still there
bad=0
no() { say "  in the image, and must not be: $1" >&2; bad=1; }
for f in etc/machine-id var/lib/dbus/machine-id var/lib/systemd/random-seed var/lib/systemd/credential.secret \
  etc/nvme/hostid etc/nvme/hostnqn etc/popularity-contest.conf etc/hostname etc/resolv.conf etc/docker/key.json \
  root/.ssh root/.bash_history etc/iscsi/initiatorname.iscsi; do
  if [ -e "$root/$f" ] || [ -L "$root/$f" ]; then no "/$f"; fi
done
for f in "$root"/etc/ssh/ssh_host_* "$root"/var/lib/samba/private/* "$root"/var/lib/docker/* \
  "$root"/var/lib/swtpm-localca/* "$root"/boot/initrd.img-*; do
  if [ -e "$f" ]; then no "${f#"$root"}"; fi
done
# no account has a password (every second field is empty of anything but ! and *)
if awk -F: '$2 !~ /^[!*]+$/ { f = 1 } END { exit !f }' "$root/etc/shadow"; then no "a password, or none asked for, in /etc/shadow"; fi
# no private key: its first line with a key's text under it (programs that read keys hold the line
# alone). Kiboto's bundle is left out: it is the published file, its checksum checked above, the same
# for everyone, and a library in it carries the sample keys of its own self-test
keys=$(grep -rlPz -e '-----BEGIN [A-Z ]*PRIVATE KEY-----\r?\n(Proc-Type:|[A-Za-z0-9+/]{32})' "$root/etc" "$root/var" "$root/root" \
  "$root/home" "$root/opt" "$root/srv" "$root/usr/local" 2>/dev/null | sed "s#^$root##" | grep -v '^/var/cache/kiboto/image-bundle/' || true)
if [ -n "$keys" ]; then no "$keys"; fi
[ "$bad" = 0 ] || die "the image holds something of one machine"
# nothing everyone may write to (but folders like /tmp, where each file stays its owner's)
open=$(find "$root" -xdev ! -type l -perm -0002 ! \( -type d -perm -1000 \) ! -path "$root/dev/*" | sed "s#^$root##")
[ -z "$open" ] || { printf '%s\n' "$open" >&2; die "the image holds files or folders everyone may write to"; }
[ -z "$(chroot "$root" dpkg --audit)" ] || die "dpkg finds a package half installed"
chroot "$root" apt-get check >/dev/null 2>&1 || die "apt-get check fails in the image"

chroot "$root" dpkg-query -W -f='${Package} ${Version} ${Architecture}\n' | LC_ALL=C sort > "$out/filesystem.packages"
say "Packing it..."
rm -f "$out/filesystem.squashfs"
# each file of it, for the check of the copy on the disk (but those the installer keeps as it wrote them)
(cd "$root" && find . -xdev -type f ! -path './proc/*' ! -path './sys/*' ! -path './dev/*' ! -path './run/*' ! -path ./etc/fstab ! -path ./etc/crypttab \
  | LC_ALL=C sort | tr '\n' '\0' | xargs -0 sha256sum) > "$out/filesystem.sums"
SOURCE_DATE_EPOCH=$pinned mksquashfs "$root" "$out/filesystem.squashfs" -comp zstd -Xcompression-level "${KIBOTO_ROOT_LEVEL:-19}" -b 1M -no-progress -quiet \
  -wildcards -e 'proc/*' 'sys/*' 'dev/*' 'run/*' >/dev/null
of() { sha256sum "$1" | cut -d' ' -f1; }
printf 'SNAPSHOT=%s\nIMAGE=%s\nBUNDLE_SHA256=%s\nREADY_SHA256=%s\nSHA256=%s\nSUMS_SHA256=%s\nSIZE_KB=%s\n' "$snapshot" "$image" "$sum" \
  "$(of "$work/ready.sums")" "$(of "$out/filesystem.squashfs")" "$(of "$out/filesystem.sums")" \
  "$(du -sk "$root" | cut -f1)" > "$out/filesystem.built"
cp "$work/log" "$out/filesystem.log"
say "the system: $(wc -l < "$out/filesystem.packages" | tr -d ' ') packages, $(du -sm "$root" | cut -f1) MB, packed $(du -sm "$out/filesystem.squashfs" | cut -f1) MB"
