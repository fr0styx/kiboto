#!/bin/sh
# Installs Kiboto OS from its install image (the USB image) in a virtual machine and checks it:
#
#   sh scripts/iso_install_check.sh <kiboto image>@sha256:<digest>
#
# The install image is built as a release builds it (scripts/build_release_image.sh: Debian's netinst
# image, checked against Debian's CD signing key), with three answers added for this run only: the
# system disk, yes to writing it, and root's password locked (root signs in with a key made for this
# run). Debian's installer then runs with no questions; the machine starts from its new disk, installs
# Kiboto at its first start as a real one does, and is looked at. The installer's screen goes to the
# serial console here (console=ttyS0), so a failure shows what it said.
# During the install the machine has a second disk, which comes first (sda, the system's is vda) and
# holds a storage pool: it must be the same afterwards, byte for byte.
#
# Needs Docker, /dev/kvm, ssh, ssh-keygen and openssl; xorriso, gpg and curl too, or Docker builds the image
# in a Debian container. Nothing outside the work folder is touched.
#   KB_ISO_DIR    the work folder (default: a new temporary one, removed at the end)
#   KB_ISO_PORT   the port on this machine's loopback for SSH into the machine (default 2250)
#   KB_ISO_KEEP=1 leave the machine running at the end, to look at it
#   KB_ISO_MAIN=1 the image is a build of the main branch, signed for main and not for a release: the
#                 installed machine is told to take such builds (it is a test machine then)
#   KB_ISO_FROM   a checkout of the release being checked: its install script, its installer answers
#                 and its first-start script go on the image, built with this checkout's tools
#   KB_ISO_BUNDLE the native bundle of that image (scripts/native_bundle.sh, ADR 0027): it goes in the
#                 install image's offline folder, and the install script names it with its checksum, as
#                 a release's names its own; the machine must then take Kiboto from it. Without it,
#                 Kiboto comes out of the image. Either way the check says which path installed it.
#   KB_ISO_POOL=0 no Debian packages on the image (scripts/offline_pool.sh, ADR 0027 option 4): an image
#                 that needs the network, as before. With them (the default, as a release's image), the
#                 check says where Debian's packages came from: the stick or the network.
#   KB_ISO_OFFLINE=1 the machine has no way out after Debian's installer, as a home network without
#                 internet: QEMU runs in a container with no network (docker --network none), so its user
#                 network still gives the machine an address, a router that answers and a name server,
#                 but nothing gets beyond them; SSH comes in through the container. (QEMU's restrict=on
#                 is not used: with it QEMU's DHCP hands out no router at all, and the machine has no
#                 default route.) Its first start must install everything from the stick,
#                 the native bundle (KB_ISO_BUNDLE, needed) and the image's signature (put on the stick
#                 for this, scripts/offline_signature.sh), and every check must still pass.
#   KB_ISO_ROOT   the folder scripts/os_image_root.sh made: the image-based install image is built from it
#                 (scripts/build_os_image.sh, a prototype: ADR 0027 option 7) and checked in place of the
#                 release's, with every check the same and seven more: dpkg --audit with apt-get check, the
#                 machine's own ids, every file of Kiboto on the stick checked (once), the copy on the disk
#                 checked file by file, Kiboto's unpacked bundle gone once Kiboto runs, no file or folder
#                 open for everyone to write to, and the start-up look written whole, with nothing of it
#                 still waiting
#   KB_ISO_FACTS  a file to write what this machine is made of and starts from to (names and checksums:
#                 scripts/os_image_compare.py)
#   KB_ISO_SAME_AS such a file of another machine: this one must be the same, but for what that script names
#   KB_ISO_FILE   an install image as it was published, of either kind: it is installed from as it is, and
#                 nothing is built. This run's answers come from outside it, in one more archive the virtual
#                 machine gives to the installer (scripts/iso_start_files.sh); the image must install the
#                 Kiboto image named above. A release's image-based one must have passed the check of
#                 Kiboto's signature. (The image's own start menu is not used: it takes no more archives.)
#   KB_ISO_DISK   the system disk: plain (the default, the first menu entry) or luks (the encrypted entry's
#                 answers, on the first entry so that it starts by itself; its passphrase is typed at
#                 each start, through the virtual keyboard)
#   KB_ISO_TAMPER the install image (KB_ISO_ROOT) is spoiled in these ways, one after the other (cases of
#                 scripts/os_image_tamper.sh, or all), and the disk holds data already: each time the
#                 installer must refuse, on the right page, before it writes to the disk, which must be the
#                 same afterwards, byte for byte. Nothing else is checked then.
#                 (An install image made here is one of our own, not Kiboto's release: the start menu
#                 answers the installer's question about that, but in the case that tries the question.)
#   KB_ISO_OWN=1  the preview's entry of the image-based install image (KB_ISO_ROOT): Kiboto's own questions,
#                 answered as a person would (scripts/own_questions.py, over a serial line); with KB_ISO_DISK=luks
#                 the disk is encrypted there. Nothing is answered ahead, and a second disk with data stands
#                 beside the chosen one: it must be the same afterwards, byte for byte
#   KB_ISO_UEFI=1 the machine starts with UEFI firmware (OVMF, of the Kiboto image) instead of a BIOS
#   KB_ISO_COPIES=1 last, a copy of the system is kept as before an update, started once from its entry in
#                 the boot menu, and left again with the next start (the choice for one start is kept on
#                 the EFI partition, so this takes KB_ISO_UEFI=1 along)
set -eu
IMAGE=${1:-}
case "$IMAGE" in *@sha256:*) ;; *) echo "usage: iso_install_check.sh <image>@sha256:<digest>" >&2; exit 2 ;; esac
HERE=$(cd "$(dirname "$0")/.." && pwd)
PORT=${KB_ISO_PORT:-2250}
NAME=kb-iso-check-$PORT
made=""
if [ -n "${KB_ISO_DIR:-}" ]; then WORK=$KB_ISO_DIR; mkdir -p "$WORK"; else WORK=$(mktemp -d); made=1; fi
KEY=$WORK/id_ed25519
SSH_CTL=/tmp/kb-iso-ssh-$PORT.sock
SSH="ssh -i $KEY -p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5 -o ServerAliveInterval=15 -o ControlMaster=auto -o ControlPath=$SSH_CTL -o ControlPersist=120 root@127.0.0.1"
ssh_close() { ssh -O exit -o ControlPath="$SSH_CTL" root@127.0.0.1 >/dev/null 2>&1 || true; }
# Without the network, SSH reaches QEMU's port inside the machine's container, through this relay
# (the container has no network this machine could reach it by)
cat > "$WORK/relay.py" <<'RELAY'
import socket, sys, threading
try:
    s = socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=8)
except OSError:
    sys.exit(255)
s.settimeout(None)
def up():
    while True:
        data = sys.stdin.buffer.read1(65536)
        if not data:
            s.shutdown(socket.SHUT_WR)
            return
        s.sendall(data)
threading.Thread(target=up, daemon=True).start()
while True:
    data = s.recv(65536)
    if not data:
        break
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
RELAY
if [ "${KB_ISO_OFFLINE:-0}" = 1 ]; then
  printf 'Host *\n  ProxyCommand docker exec -i %s python3 /vm/relay.py %s\n' "$NAME" "$PORT" > "$WORK/ssh_config"
  SSH="ssh -F $WORK/ssh_config ${SSH#ssh }"
fi
failed=0
DISK=${KB_ISO_DISK:-plain}
case $DISK in plain | luks) ;; *) echo "KB_ISO_DISK is plain or luks" >&2; exit 2 ;; esac
TAMPER=${KB_ISO_TAMPER:-}
case $TAMPER in
  0) TAMPER="" ;;
  1) TAMPER=system ;;
  all) TAMPER="system late added missing ask unsigned list signature version other-list" ;;
esac
FILE=${KB_ISO_FILE:-}
if [ -n "$FILE" ]; then
  [ -s "$FILE" ] || { echo "KB_ISO_FILE: there is no install image at $FILE" >&2; exit 2; }
  if [ -n "${KB_ISO_ROOT:-}${KB_ISO_FROM:-}${KB_ISO_BUNDLE:-}$TAMPER" ]; then
    echo "KB_ISO_FILE is installed as it is: KB_ISO_ROOT, KB_ISO_FROM, KB_ISO_BUNDLE and KB_ISO_TAMPER are for an image built here" >&2
    exit 2
  fi
fi
if [ -n "$TAMPER" ] && [ -z "${KB_ISO_ROOT:-}" ]; then echo "KB_ISO_TAMPER is for the image-based install image (KB_ISO_ROOT)" >&2; exit 2; fi
OWN=${KB_ISO_OWN:-0}
if [ "$OWN" = 1 ] && { [ -z "${KB_ISO_ROOT:-}" ] || [ -n "$TAMPER" ]; }; then echo "KB_ISO_OWN is for a whole image-based install image (KB_ISO_ROOT)" >&2; exit 2; fi
COPIES=${KB_ISO_COPIES:-0}
UEFI=${KB_ISO_UEFI:-$COPIES}
if [ "$COPIES" = 1 ] && { [ "$DISK" = luks ] || [ "$UEFI" != 1 ]; }; then
  echo "KB_ISO_COPIES needs UEFI and a disk whose boot menu starts copies (not the encrypted one: its /boot is apart)" >&2
  exit 2
fi
BUILDER=build_release_image.sh
KERNEL_ARGS="console=ttyS0,115200"
if [ -n "${KB_ISO_ROOT:-}" ]; then
  BUILDER=build_os_image.sh
  KERNEL_ARGS="$KERNEL_ARGS kiboto/own-build=go"
fi
if [ "$OWN" = 1 ]; then KERNEL_ARGS="$KERNEL_ARGS kiboto/screen=ttyS2"; fi
# the image-based install image has checks of its own; what its installer must have said of the stick
FAST=${KB_ISO_ROOT:+1}
STICK="kiboto: whole: every file of Kiboto on the install stick is as it was made"

say() { printf '%s\n' "$*"; }
stage() { printf '\n== %s (%s s)\n' "$*" "$(( $(date +%s) - T0 ))"; }
# The times for the table at the end (ADR 0027): each part's seconds, measured here
PHASES=$WORK/phases.md
since() { echo "$(( $(date +%s) - $1 ))"; }
took() { printf '| %s | %s s |\n' "$1" "$2" >> "$PHASES"; }
# a first-sign-in code may be in what the machine prints: it is never shown
hide() { sed 's/[A-Z0-9]\{4\}-[A-Z0-9]\{4\}-[A-Z0-9]\{4\}/(code not shown)/g'; }
end() {
  rc=$?
  ssh_close
  if [ "${KB_ISO_KEEP:-0}" = 1 ] && [ "$rc" = 0 ]; then
    say "left running: $SSH"
  else
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    [ -n "$made" ] && docker run --rm -v "$WORK":/vm --entrypoint sh "$IMAGE" -c 'rm -rf /vm/* /vm/.[!.]*' >/dev/null 2>&1 && rmdir "$WORK" 2>/dev/null
  fi
  exit "$rc"
}
trap end EXIT
T0=$(date +%s)
rm -f "$PHASES"
[ -e /dev/kvm ] || { say "This machine has no /dev/kvm: a virtual machine cannot be started here."; exit 1; }

if [ -n "$FILE" ]; then stage "The install image as it was published, with this run's answers beside it"
else stage "The install image, built as a release builds it, with this run's answers"; fi
rm -f "$KEY" "$KEY.pub"
ssh-keygen -q -t ed25519 -N "" -C kb-iso-check -f "$KEY"
# root's password: random, made for this run and never shown (Debian's installer wants one; a key signs in)
crypted=$(head -c 24 /dev/urandom | base64 | openssl passwd -6 -stdin)
cat > "$WORK/answers.cfg" <<ANSWERS
# For this check only: the keyboard, the system disk, the overview finished, yes to writing it, and
# root's password (random, hashed)
d-i keyboard-configuration/xkb-keymap select us
d-i partman-auto/disk string /dev/vda
d-i partman/choose_partition select finish
d-i partman/confirm boolean true
d-i partman/confirm_nooverwrite boolean true
d-i passwd/root-password-crypted password $crypted
ANSWERS
# The test's second disk has a partition table but no EFI partition. Debian then
# asks whether a BIOS installation must still boot. Only this VM has no other OS.
if [ "$UEFI" = 1 ]; then
  printf '%s\n' 'd-i partman-efi/non_efi_system boolean true' >> "$WORK/answers.cfg"
fi
# the encrypted entry: a passphrase for this run, typed at each start (small letters, the same on every
# keyboard layout, and without c and e: a round typed while the boot menu shows would open GRUB's
# command line or its editor with them), and yes to the questions that entry leaves to the person
PASSPHRASE=""
if [ "$DISK" = luks ]; then PASSPHRASE=$(head -c 400 /dev/urandom | LC_ALL=C tr -dc 'bdf-hj-lnopr-v' | cut -c1-16); fi
if [ "$OWN" = 1 ]; then
  : > "$WORK/answers.cfg"  # every answer is given on the pages
  (umask 077; head -c 400 /dev/urandom | LC_ALL=C tr -dc 'a-km-z2-9' | cut -c1-18 > "$WORK/root.pass")
elif [ "$DISK" = luks ]; then
  cat >> "$WORK/answers.cfg" <<ANSWERS
d-i partman-crypto/passphrase password $PASSPHRASE
d-i partman-crypto/passphrase-again password $PASSPHRASE
d-i partman-auto-crypto/erase_disks boolean false
d-i partman-lvm/confirm boolean true
d-i partman-lvm/confirm_nooverwrite boolean true
ANSWERS
fi
# the installer's last step: this run's key, which a published image does not carry; and for a build of the
# main branch (not a release) the installed machine is a test machine that takes those
late="sh /cdrom/kiboto/late.sh"
if [ "$OWN" = 1 ]; then late=$(sed -n 's/^d-i preseed\/late_command string //p' "$HERE/packaging/image/os-image/preseed-own.cfg"); fi
if [ -n "$FILE" ]; then late="$late; mkdir -p /target/root/.ssh; chmod 700 /target/root/.ssh; cp /kiboto-answers/authorized_keys /target/root/.ssh/; chmod 600 /target/root/.ssh/authorized_keys"; fi
if [ "${KB_ISO_MAIN:-0}" = 1 ]; then late="$late; mkdir -p /target/etc/kiboto; echo KIBOTO_ACCEPT_MAIN_BUILDS=1 >> /target/etc/kiboto/kiboto.env"; fi
if [ "$late" != "sh /cdrom/kiboto/late.sh" ]; then printf '%s\n' "d-i preseed/late_command string $late" >> "$WORK/answers.cfg"; fi
# the image's offline folder: Debian's packages (build_release_image.sh puts them there), the native
# bundle named by the install script with its checksum (as a release's is), and for a machine without
# the network the image's signature
OFFLINE_RUN=${KB_ISO_OFFLINE:-0}
POOL=${KB_ISO_POOL:-1}
BUNDLE_NAME="" BUNDLE_SUM="" OFFLINE=$WORK/offline
# (a kept work folder's from an earlier run may be root's, from the build's Debian container)
rm -rf "$OFFLINE" 2>/dev/null || docker run --rm -v "$WORK":/vm debian:13 rm -rf /vm/offline
mkdir -p "$OFFLINE"
if [ -n "${KB_ISO_BUNDLE:-}" ]; then
  [ -s "$KB_ISO_BUNDLE" ] || { say "FAILED: no native bundle at $KB_ISO_BUNDLE"; exit 1; }
  BUNDLE_NAME=$(basename "$KB_ISO_BUNDLE")
  BUNDLE_SUM=$(sha256sum "$KB_ISO_BUNDLE" | cut -d' ' -f1)
  cp "$KB_ISO_BUNDLE" "$OFFLINE/$BUNDLE_NAME"
  say "  the native bundle $BUNDLE_NAME ($BUNDLE_SUM) on the image"
fi
if [ "$OFFLINE_RUN" = 1 ] && [ -z "$FILE" ]; then
  [ "$POOL" != 0 ] && [ -n "$BUNDLE_NAME" ] \
    || { say "FAILED: a machine without the network needs Debian's packages and the native bundle on the stick (KB_ISO_BUNDLE)"; exit 1; }
  sh "$HERE/scripts/offline_signature.sh" "$IMAGE" "$OFFLINE/kiboto-image.sigstore.json" $( [ "${KB_ISO_MAIN:-0}" = 1 ] && echo --main ) \
    || { say "FAILED: the image's signature could not be put on the stick"; exit 1; }
fi
EXTRA=KIBOTO_EXTRA_PRESEED
if [ "$OWN" = 1 ]; then EXTRA=KIBOTO_OWN_PRESEED; fi
build() {
  env KIBOTO_ROOT_KEYS="$1/id_ed25519.pub" "$EXTRA=$1/answers.cfg" KIBOTO_EXTRA_ARGS="$KERNEL_ARGS" \
    KIBOTO_OFFLINE_DIR="$OFFLINE" KIBOTO_OFFLINE_POOL="$POOL" KIBOTO_NATIVE_BUNDLE="$BUNDLE_NAME" KIBOTO_NATIVE_BUNDLE_SHA256="$BUNDLE_SUM" \
    KIBOTO_OS_ROOT="${KB_ISO_ROOT:-}" sh "$2/scripts/$BUILDER" "$IMAGE" "$1/kiboto.iso"
}
# the release's own files on the image, with this checkout's tools to build and answer it
SRC=$HERE
if [ -n "${KB_ISO_FROM:-}" ]; then
  SRC=$WORK/src
  rm -rf "$SRC" && mkdir -p "$SRC/packaging/image"
  cp -r "$HERE/scripts" "$SRC/"
  cp "$HERE/packaging/image/build-image.sh" "$SRC/packaging/image/"
  cp "$KB_ISO_FROM/packaging/install.sh" "$SRC/packaging/"
  # everything build-image.sh reads: the release's own where it has it, else this checkout's (the
  # branding and the encrypted entry came later; v2.1.1's promotion stopped on the missing branding)
  for f in preseed.cfg preseed-mirror-luks.cfg late.sh boot-files.sh stick-source.sh NOTICE.txt; do
    if [ -f "$KB_ISO_FROM/packaging/image/$f" ]; then from=$KB_ISO_FROM; else from=$HERE; fi
    cp "$from/packaging/image/$f" "$SRC/packaging/image/"
  done
  if [ -d "$KB_ISO_FROM/packaging/brand" ]; then from=$KB_ISO_FROM; else from=$HERE; fi
  cp -r "$from/packaging/brand" "$SRC/packaging/"
  say "  the install script and the installer's files of $KB_ISO_FROM"
fi
# Debian's installer's own log goes to a second serial port (syslog.log), beside its screen: a check
# that stops in the installer shows why, not only the last screen. The image's own first step stays;
# the reader holds none of the installer's own channels (debconf's are 3 and up).
LOG_OUT='(tail -n +1 -f /var/log/syslog </dev/null >/dev/ttyS1 2>/dev/null 3>&- 4>&- 5>&- 6>&- &)'
# a published image's own install script and answers, and what the machine starts it with
START=""
if [ -n "$FILE" ]; then
  SRC=$WORK/start
  rm -f "$WORK/kiboto.iso"
  ln "$FILE" "$WORK/kiboto.iso" 2>/dev/null || cp "$FILE" "$WORK/kiboto.iso"
  mkdir -p "$WORK/answers"
  cp "$KEY.pub" "$WORK/answers/authorized_keys"
  { cat "$WORK/answers.cfg"; printf 'd-i preseed/early_command string @FIRST@; %s\n' "$LOG_OUT"; } > "$WORK/answers/answers.cfg"
  if command -v xorriso >/dev/null && command -v cpio >/dev/null; then
    sh "$HERE/scripts/iso_start_files.sh" "$WORK/kiboto.iso" "$DISK" "$WORK/answers" "$SRC"
  else
    docker run --rm -v "$HERE":/src:ro -v "$WORK":/work debian:13 sh -c "
      apt-get update -qq >/dev/null && apt-get install -y -qq --no-install-recommends xorriso cpio >/dev/null 2>&1
      sh /src/scripts/iso_start_files.sh /work/kiboto.iso $DISK /work/answers /work/start"
  fi || { say "FAILED: the install image could not be read"; exit 1; }
  named() { sed -n "s/^$1=\"\(.*\)\"\$/\1/p" "$SRC/packaging/install.sh" | head -1; }
  if [ "$(named KIBOTO_IMAGE)" != "$IMAGE" ]; then
    say "FAILED: this install image installs $(named KIBOTO_IMAGE), not $IMAGE"; exit 1
  fi
  BUNDLE_NAME=$(basename "$(named KIBOTO_BUNDLE)")
  if [ "$(cat "$SRC/kind")" = image ]; then
    FAST=1
    STICK="kiboto: signed for v[0-9.]*: every file of Kiboto on the install stick is as it was made"
  fi
  say "  $(basename "$FILE"), sha256 $(sha256sum "$FILE" | cut -d' ' -f1), which installs $BUNDLE_NAME"
  # shellcheck disable=SC2016  # read by the shell in the machine's container
  START='-kernel /vm/start/vmlinuz -initrd /vm/start/initrd -append "$(cat /vm/start/args)"'
# the encrypted entry's own answer file, in the place of the one this run's answers go with
elif [ "$DISK" = luks ] && [ "$OWN" != 1 ]; then
  if [ "$SRC" = "$HERE" ]; then
    SRC=$WORK/src
    rm -rf "$SRC" && mkdir -p "$SRC"
    cp -r "$HERE/scripts" "$HERE/packaging" "$SRC/"
  fi
  cp "$SRC/packaging/image/preseed-mirror-luks.cfg" "$SRC/packaging/image/preseed.cfg"
fi
FIRST=$SRC/packaging/image/preseed.cfg
if [ "$OWN" = 1 ]; then FIRST=$SRC/packaging/image/os-image/preseed-own.cfg; fi
early=$(sed -n 's/^d-i preseed\/early_command string //p' "$FIRST" | tail -1)
printf 'd-i preseed/early_command string %s%s%s\n' "$early" "${early:+; }" "$LOG_OUT" >> "$WORK/answers.cfg"
installer_log() {  # the installer's screen and its log, last lines (no passwords, no sign-in codes)
  tail -c 3000 "$WORK/install.log" | tr -d '\033' | tail -25
  if [ -s "$WORK/syslog.log" ]; then
    if [ "$OWN" = 1 ]; then say "  Kiboto's steps in the installer's log:"; grep 'kiboto: ' "$WORK/syslog.log" | grep -iv 'passw' | tail -60 | hide; fi
    say "  The installer's log said last:"
    grep -iv 'passw' "$WORK/syslog.log" | tail -40 | hide
  fi
}
# What the install script said (its own lines in /var/log/kiboto-install.log): the network move's lines
# (which way it went), then its last lines
install_said() {
  say "  The install script said about the network:"
  $SSH "grep -E 'network|ifupdown|router|systemd-resolved' /var/log/kiboto-install.log | tail -8" 2>/dev/null | hide | sed 's/^/    /' || true
  say "  The install script said last:"
  $SSH "grep -v '^[[:space:]]*\$' /var/log/kiboto-install.log | tail -25" 2>/dev/null | hide | sed 's/^/    /' || true
}
# Debian's packages go on the image only with an install script that takes them (an older release's does not)
grep -q '^FIRST_START="' "$SRC/packaging/install.sh" || POOL=0
# the build's own lines shown: what Debian's packages on the image come to, the sizes, the image built
SHOWN="^(Debian's packages |size: |built )"
if [ -n "$FILE" ]; then :
elif command -v xorriso >/dev/null && command -v gpg >/dev/null && command -v cpio >/dev/null; then
  build "$WORK" "$SRC" | grep -E "$SHOWN" || true
else
  # shellcheck disable=SC2086
  docker run --rm -v "$SRC":/src:ro -v "$WORK":/work ${KB_ISO_ROOT:+-v "$KB_ISO_ROOT:/osroot:ro" -e KIBOTO_OS_ROOT=/osroot} -e BUILDER="$BUILDER" -e KIBOTO_EXTRA_ARGS="$KERNEL_ARGS" \
    -e IMAGE="$IMAGE" -e KIBOTO_OFFLINE_DIR=/work/offline -e KIBOTO_OFFLINE_POOL="$POOL" \
    -e KIBOTO_NATIVE_BUNDLE="$BUNDLE_NAME" -e KIBOTO_NATIVE_BUNDLE_SHA256="$BUNDLE_SUM" debian:13 sh -c "
    apt-get update -qq >/dev/null && apt-get install -y -qq --no-install-recommends xorriso cpio gnupg curl ca-certificates dirmngr >/dev/null
    env KIBOTO_ROOT_KEYS=/work/id_ed25519.pub $EXTRA=/work/answers.cfg \
      sh /src/scripts/\$BUILDER \"\$IMAGE\" /work/kiboto.iso" | grep -E "$SHOWN" || true
fi
[ -s "$WORK/kiboto.iso" ] || { say "FAILED: the install image was not built"; exit 1; }

docker pull -q "$IMAGE" >/dev/null
VM_NET="--network host"
# the encrypted disk's virtual keyboard (QEMU's monitor, in the work folder); the UEFI firmware
MORE=""
[ "$DISK" != luks ] && [ "$OWN" != 1 ] || MORE="-monitor unix:/vm/monitor.sock,server,nowait"
if [ "$UEFI" = 1 ]; then
  MORE="$MORE -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd -drive if=pflash,format=raw,file=/vm/vars.fd"
fi
# (the preview refuses a disk without a serial number, as this one is without its own device line)
DRIVE="-drive file=/vm/disk.qcow2,if=virtio,format=qcow2,cache=unsafe"
if [ "$OWN" = 1 ]; then DRIVE="-drive file=/vm/disk.qcow2,if=none,id=own,format=qcow2,cache=unsafe -device virtio-blk-pci,drive=own,serial=KBCHECK7Q2X"; fi
vm() {  # vm <qemu args...>: the machine, with the QEMU of the Kiboto image (in the container's network: VM_NET)
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  # shellcheck disable=SC2086
  docker run -d --name "$NAME" --no-healthcheck $VM_NET --device /dev/kvm -v "$WORK":/vm --entrypoint sh "$IMAGE" -c "
    exec qemu-system-x86_64 -enable-kvm -machine q35 -cpu host -smp 4 -m 4096 -display none \
      $DRIVE $MORE $*" >/dev/null
}
# The passphrase, typed until the machine answers over SSH: the start-up screen that asks for it says
# nothing on the serial line, so it is typed again every fifteen seconds (what is typed before the
# question is there is wiped first: Ctrl+U). Runs beside the wait for SSH, and ends with it.
# $1: before a restart, the running system's boot id: while that one still answers nothing is typed
unlock() {
  [ "$DISK" = luks ] || return 0
  cat > "$WORK/type.py" <<'TYPE'
import socket, sys, time
s = socket.socket(socket.AF_UNIX)
s.connect("/vm/monitor.sock")
for k in ["ctrl-u", *sys.stdin.read().strip(), "ret"]:
    s.sendall(f"sendkey {k}\n".encode())
    time.sleep(0.12)
TYPE
  (
    n=0
    while [ "$n" -lt 24 ]; do
      n=$((n + 1))
      sleep 15
      if now=$($SSH "cat /proc/sys/kernel/random/boot_id" 2>/dev/null) && [ -n "$now" ]; then
        if [ "$now" = "${1:-}" ]; then continue; fi
        exit 0
      fi
      printf '%s' "$PASSPHRASE" | docker exec -i "$NAME" python3 /vm/type.py 2>/dev/null || true
    done
  ) </dev/null >/dev/null 2>&1 &
}

took "The install image, built" "$(since "$T0")"
if [ "$UEFI" = 1 ]; then docker run --rm -v "$WORK":/vm --entrypoint cp "$IMAGE" /usr/share/OVMF/OVMF_VARS_4M.fd /vm/vars.fd; fi
# The install image spoiled in one way ($1): what the installer must say in its log and on its screen, and
# that the disk stays as it was
refused() {
  damaged="The install stick is damaged or was changed"
  unsigned="This is not a Kiboto release"
  case $1 in
    system) log="refused: the system on the install stick is not the one" page=$damaged ;;
    late) log="refused: changed on the install stick: .*kiboto/late.sh" page=$damaged ;;
    added) log="refused: on the install stick, and not of this install image: .*kiboto/slipped_in_keys" page=$damaged ;;
    missing) log="refused: missing on the install stick: .*kiboto/check.sh" page=$damaged ;;
    ask) log="this install image was not made by Kiboto" page="This install image was not made by Kiboto" ;;
    unsigned) log="refused: the list of the stick's files has no signature" page=$unsigned ;;
    list | signature) log="refused: the checksums of v2.1.6 are not signed by Kiboto's build service" page=$unsigned ;;
    version) log="refused: the checksums of v2.1.7 are not signed by Kiboto's build service.*refs/tags/v2.1.6" page=$unsigned ;;
    other-list) log="refused: the list of the stick's files is not of this install image" page=$damaged ;;
    *) say "  FAILED  no such case: $1"; return 1 ;;
  esac
  if command -v xorriso >/dev/null && command -v cpio >/dev/null; then
    sh "$HERE/scripts/os_image_tamper.sh" "$WORK/kiboto.iso" "$1" "$WORK/spoiled.iso" "$WORK/release"
  else
    docker run --rm -v "$HERE":/src:ro -v "$WORK":/work debian:13 sh -c "
      apt-get update -qq >/dev/null && apt-get install -y -qq --no-install-recommends xorriso cpio >/dev/null 2>&1
      sh /src/scripts/os_image_tamper.sh /work/kiboto.iso $1 /work/spoiled.iso /work/release"
  fi || { say "  FAILED  the install image could not be spoiled this way"; return 1; }
  docker run --rm -v "$WORK":/vm --entrypoint sh "$IMAGE" -c "cp /vm/before.qcow2 /vm/disk.qcow2; rm -f /vm/install.log /vm/syslog.log"
  vm "-serial file:/vm/install.log -serial file:/vm/syslog.log -no-reboot -cdrom /vm/spoiled.iso -boot d -netdev user,id=n0 -device virtio-net-pci,netdev=n0"
  i=0
  until grep -q "iboto: $log" "$WORK/syslog.log" 2>/dev/null; do
    i=$((i + 1))
    if [ "$i" -gt 150 ]; then say "  FAILED  the installer did not say in 5 minutes: $log"; installer_log; return 1; fi
    sleep 2
  done
  sleep 60  # it must stay there, with every other answer given
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  bad=0
  say "  ok      it says: $(grep -o "iboto: $log.*" "$WORK/syslog.log" | head -1 | cut -c8-240)"
  # the page, on the installer's screen: words without what places and colours them
  if tr -d '\r' < "$WORK/install.log" | sed 's/\x1b\[[0-9;?]*[A-Za-z]//g; s/\x1b[()][A-Z0-9]//g' | tr -s '\n ' '  ' | grep -aqF "$page"; then
    say "  ok      its page: $page"
  else say "  FAILED  not on its screen: $page"; bad=1; fi
  if [ "$1" != ask ]; then
    if grep -q "iboto: no disk was changed" "$WORK/syslog.log"; then say "  ok      it says that no disk was changed"; else say "  FAILED  it does not say that no disk was changed"; bad=1; fi
  fi
  if grep -q "main-menu.*'live-installer' selected" "$WORK/syslog.log"; then say "  FAILED  the installer went on to the copy"; bad=1; else say "  ok      it went no further"; fi
  if docker run --rm -v "$WORK":/vm --entrypoint qemu-img "$IMAGE" compare /vm/before.qcow2 /vm/disk.qcow2 | grep -q "Images are identical"; then
    say "  ok      the disk is as it was, byte for byte"
  else say "  FAILED  the disk was changed"; bad=1; fi
  return "$bad"
}
if [ -n "$TAMPER" ] || [ "$OWN" = 1 ]; then
  # a disk with something on it: a pattern at its start, in its middle and at its end
  cat > "$WORK/before.py" <<'BEFORE'
with open("/vm/before.raw", "wb") as f:
    f.truncate(24 << 30)
    for place in (0, 1 << 30, 12 << 30, (24 << 30) - (1 << 20)):
        f.seek(place)
        f.write(b"what a person kept on this disk " * 32768)
BEFORE
  docker run --rm -v "$WORK":/vm --entrypoint sh "$IMAGE" -c "python3 /vm/before.py && qemu-img convert -O qcow2 /vm/before.raw /vm/before.qcow2 && rm /vm/before.raw"
fi
if [ -n "$TAMPER" ]; then
  # a real release's signed list, for the cases of a release's image
  mkdir -p "$WORK/release"
  case " $TAMPER " in
    *" list "* | *" signature "* | *" version "* | *" other-list "*)
      for f in SHA256SUMS SHA256SUMS.sigstore.json; do
        curl -fsSL --retry 3 -o "$WORK/release/$f" "https://github.com/fr0styx/kiboto/releases/download/v2.1.6/$f"
      done ;;
  esac
  for one in $TAMPER; do
    stage "The install image spoiled ($one): the installer must refuse it"
    refused "$one" || failed=$((failed + 1))
  done
  stage "The spoiled install images"
  if [ "$failed" != 0 ]; then say "FAILED: $failed of the spoiled install images"; exit 1; fi
  say "Every spoiled install image was refused, and no disk was touched ($TAMPER)"
  exit 0
fi
if [ "$OWN" = 1 ]; then stage "Debian's installer, with Kiboto's own questions"; else stage "Debian's installer, with no questions"; fi
T1=$(date +%s)
docker run --rm -v "$WORK":/vm --entrypoint qemu-img "$IMAGE" create -q -f qcow2 /vm/disk.qcow2 24G
# Another disk of the machine, which its firmware and Linux name before the system disk, as a server's
# pool disks often are: a btrfs pool in the one part of an MBR table that begins at 1 MiB. Before that part
# there is room for a boot loader, so one that goes to the machine's first disk would be written there.
cat > "$WORK/pool.py" <<'POOL'
import shutil, struct
MIB = 1 << 20
with open("/vm/pool.raw", "wb") as disk, open("/vm/pool-part.raw", "rb") as part:
    disk.write(bytes(446) + struct.pack("<B3sB3sII", 0, b"\xfe\xff\xff", 0x83, b"\xfe\xff\xff", 2048, 255 * 2048))
    disk.write(bytes(48) + b"\x55\xaa" + bytes(MIB - 512))
    shutil.copyfileobj(part, disk, MIB)
POOL
docker run --rm -v "$WORK":/vm --entrypoint sh "$IMAGE" -ec '
  rm -f /vm/pool*.raw; truncate -s 255M /vm/pool-part.raw; mkfs.btrfs -q -L pool /vm/pool-part.raw
  python3 /vm/pool.py; rm /vm/pool-part.raw; cp /vm/pool.raw /vm/pool-before.raw' >/dev/null \
  || { say "FAILED: the machine's other disk, with a pool on it, could not be made"; exit 1; }
# (a release from before Kiboto named the boot loader's disk would write there: it is checked without. Its
# answers count too: with this checkout's tools an older one gets a boot-files.sh that it never calls)
if grep -qs '^boot_disk() {' "$SRC/packaging/image/boot-files.sh" && grep -qs 'boot-files.sh hooks' "$SRC/packaging/image/preseed.cfg"; then
  POOL_DISK="-drive file=/vm/pool.raw,if=none,id=pool,format=raw -device ide-hd,drive=pool,bus=ide.0,serial=KBPOOL1"
else POOL_DISK=""; fi
INSTALL_MORE=""
if [ "$OWN" = 1 ]; then
  docker run --rm -v "$WORK":/vm --entrypoint cp "$IMAGE" /vm/before.qcow2 /vm/other.qcow2
  INSTALL_MORE="-serial unix:/vm/own.sock,server,nowait -drive file=/vm/other.qcow2,if=none,id=other,format=qcow2 -device ide-hd,drive=other,bus=ide.1,serial=KBOTHER5M8N"
fi
vm "-serial file:/vm/install.log -serial file:/vm/syslog.log $POOL_DISK $INSTALL_MORE -no-reboot -cdrom /vm/kiboto.iso -boot d $START -netdev user,id=n0 -device virtio-net-pci,netdev=n0"
if [ "$OWN" = 1 ]; then
  cp "$HERE/scripts/own_questions.py" "$WORK/own_questions.py"
  # the preview's entry, by its key in the start menu: GRUB starts it at once, the BIOS menu goes to it
  cat > "$WORK/entry.py" <<'ENTRY'
import socket, time
s = socket.socket(socket.AF_UNIX)
s.connect("/vm/monitor.sock")
for key in ["p"] * 14 + ["ret"]:
    time.sleep(1)
    s.sendall(f"sendkey {key}\n".encode())
time.sleep(1)
ENTRY
  docker exec "$NAME" python3 /vm/entry.py
  (umask 077; { cat "$WORK/root.pass"; [ -z "$PASSPHRASE" ] || printf '%s\n' "$PASSPHRASE"; } > "$WORK/typed.pass")
  if ! docker exec -i "$NAME" python3 /vm/own_questions.py /vm/own.sock --disk 7Q2X $( [ "$DISK" != luks ] || echo --luks ) < "$WORK/typed.pass"; then
    say "FAILED: the questions could not be answered. The installer's screen said last:"; installer_log; exit 1
  fi
fi
i=0
while docker inspect "$NAME" --format '{{.State.Running}}' 2>/dev/null | grep -q true; do
  i=$((i + 1))
  if [ "$i" -gt 1800 ]; then  # an hour
    say "FAILED: the installer did not finish in an hour. Its screen said last:"
    installer_log
    exit 1
  fi
  sleep 2
done
grep -q "Installation complete\|Requesting system reboot\|reboot: Restarting system" "$WORK/install.log" \
  || { say "FAILED: the installer stopped before it finished. Its screen said last:"; installer_log; exit 1; }
say "  installed in $(( $(date +%s) - T0 )) s"
took "**Debian's installer, to its restart**" "$(since "$T1")"
# the other disk: the installer saw it, and it is as it was. Where the boot loader went is in its log
[ -z "$POOL_DISK" ] || grep -q "\[sda\]" "$WORK/syslog.log" \
  || { say "FAILED: the installer did not see the machine's other disk (sda): nothing is proven about it"; exit 1; }
if [ "$UEFI" != 1 ]; then  # with UEFI the boot loader is a file on the EFI partition, and no disk is chosen for it
  loader=$(sed -n "s/.*grub-installer: info: Installing grub on '\([^']*\)'.*/\1/p" "$WORK/syslog.log" | tail -1)
  say "  the boot loader went to: ${loader:-not in the log}"
fi
same() { cmp -s "$@" "$WORK/pool-before.raw" "$WORK/pool.raw"; }
if [ -z "$POOL_DISK" ]; then say "  this release's installer was checked without another disk in the machine"
elif same; then say "  ok      the other disk, which holds a pool, is as it was, byte for byte"
else
  if same -n 1048576; then where="after its first MiB"; else where="in its first MiB, where a boot loader goes"; fi
  say "FAILED: the installer changed the machine's other disk, which holds a pool ($where)"
  grep "grub-installer: info: \(Installing\|Running\)" "$WORK/syslog.log" | tail -5
  exit 1
fi
if [ "$UEFI" != 1 ] && [ "$loader" != /dev/vda ]; then say "FAILED: the boot loader did not go to the system's disk (/dev/vda)"; exit 1; fi
rm -f "$WORK/pool.raw" "$WORK/pool-before.raw"
if [ "$OWN" = 1 ]; then
  if docker run --rm -v "$WORK":/vm --entrypoint qemu-img "$IMAGE" compare /vm/before.qcow2 /vm/other.qcow2 | grep -q "Images are identical"; then
    say "  ok      the other disk is as it was, byte for byte"
  else failed=$((failed + 1)); say "  FAILED  the other disk was changed"; fi
fi

# without the network from here on (KB_ISO_OFFLINE): the container has none, so nothing the machine
# sends gets beyond QEMU's own router and name server; SSH comes in through the relay
if [ "$OFFLINE_RUN" = 1 ]; then VM_NET="--network none"; fi
stage "The machine starts from its disk and installs Kiboto$( [ "$OFFLINE_RUN" = 1 ] && echo ", without the network" )"
T1=$(date +%s)
vm "-serial file:/vm/console.log -netdev user,id=n0,hostfwd=tcp:127.0.0.1:$PORT-:22 -device virtio-net-pci,netdev=n0"
unlock
i=0
until $SSH true 2>/dev/null; do
  i=$((i + 1))
  [ "$i" -gt 180 ] && { say "FAILED: no SSH after 6 minutes. The screen said last:"; tail -c 2000 "$WORK/console.log" | tr -d '\033' | tail -15; exit 1; }
  sleep 2
done
# Kiboto installs itself at the first start (late.sh's kiboto-firstboot), which takes a few minutes
i=0
until $SSH "curl -fs -m 5 http://127.0.0.1:8082/api/health" 2>/dev/null | grep -q '"status": *"ok"'; do
  i=$((i + 1))
  if [ "$i" -gt 2400 ]; then  # forty minutes
    say "FAILED: Kiboto did not answer within forty minutes of the first start. What the machine logged:"
    $SSH "journalctl -u kiboto-firstboot -u kiboto -u kiboto-door -n 40 --no-pager | cut -c1-220" | hide || true
    install_said
    exit 1
  fi
  sleep 1  # often: the moment the page first answers is one of the times below
done
took "**First start, to the page's first answer**" "$(since "$T1")"

# /api/health answers before the first start has finished: the network still moves to networkd
# after it. What is checked below is the machine once that setup is over.
i=0
until [ "$($SSH 'systemctl show -p ActiveState --value kiboto-firstboot' 2>/dev/null)" = inactive ]; do
  i=$((i + 1))
  [ "$i" -gt 300 ] && { say "FAILED: the first start's setup was still running ten minutes after Kiboto answered."; exit 1; }
  sleep 2
done
took "**First start, to setup finished**" "$(since "$T1")"

check() {
  what=$1; shift
  if out=$($SSH "$@" 2>&1); then say "  ok      $what"; else
    failed=$((failed + 1)); say "  FAILED  $what"; printf '%s\n' "$out" | hide | tail -6 | sed 's/^/            /'
  fi
}
stage "The machine installed from the image"
check "Kiboto's service and its root service are running" "systemctl is-active -q kiboto kiboto-door"
check "Kiboto answers and says it is healthy" "curl -fs -m 10 http://127.0.0.1:8082/api/health | grep -q '\"status\": *\"ok\"'"
check "the web process runs as its own user, not as root" "test \"\$(ps -o user= -p \$(systemctl show -p MainPID --value kiboto))\" = kiboto"
check "the machine is marked as installed from the image" "test -f /etc/kiboto/managed && test -f /etc/kiboto/from-install-image"
check "the firewall is on, with Kiboto's rules" "nft list table inet kiboto >/dev/null"
check "SSH takes the root password until the first sign-in to Kiboto" "test -f /etc/ssh/sshd_config.d/kiboto.conf"
check "Debian's security fixes are set to install by themselves" "grep -q Debian-Security /etc/apt/apt.conf.d/52kiboto-security"
# ZFS is added when the first ZFS pool is made, not at the install (ADR 0027 option 5)
check "ZFS is not installed: no ZFS package, kernel headers, DKMS or compiler, no module" "for p in zfs-dkms zfsutils-linux zfs-zed dkms; do dpkg -s \$p >/dev/null 2>&1 && { echo \"installed: \$p\"; exit 1; }; done; dpkg -l 'linux-headers-*' 2>/dev/null | grep '^ii' && exit 1; command -v gcc && exit 1; ! lsmod | grep -q '^zfs '"
check "no service of the machine has failed" "test -z \"\$(systemctl --failed --no-legend --plain)\" || { systemctl --failed --no-legend --plain; false; }"
check "Kiboto waits for its first sign-in" "curl -fs -m 10 http://127.0.0.1:8082/api/auth/first-run | grep -q '\"waiting\": *true'"
check "the first start's setup finished and was turned off" "test \"\$(systemctl show -p Result --value kiboto-firstboot)\" = success && test ! -e /etc/kiboto/install-started"
check "systemd-networkd manages the network port" "iface=\$(ip -4 route show default | sed -n \"s/.* dev \\([^ ]*\\).*/\\1/p\" | head -1); networkctl list --no-legend \"\$iface\" | grep -q configured"
# The start-up files (initramfs): built once by the installer, for its one kernel (packaging/image/
# boot-files.sh), and once more at the end of the first start, after the network move (install.sh)
check "one kernel, its start-up file built once in the installer" "test \$(ls /boot/vmlinuz-* | wc -l) = 1 && test \$(grep -c 'update-initramfs: Generating' /var/log/installer/syslog) = 1"
check "the start-up file has the splash and the network port's name" "f=/boot/initrd.img-\$(uname -r); lsinitramfs \$f | grep -q plymouth/themes/kiboto/kiboto.plymouth && lsinitramfs \$f | grep -q 'systemd/network/10-kiboto-.*\\.link'"
# Which path put Kiboto's files in place (ADR 0027): the native bundle the image carried, or the image
path=$($SSH "grep -o 'files: from the [a-z ]*' /var/log/kiboto-install.log | tail -1" 2>/dev/null | hide | sed 's/^files: from the //')
say "  Kiboto's files came from: $( [ "$path" = "native bundle" ] && echo bundle || echo "${path:-not said}" )"
if [ -n "$BUNDLE_NAME" ]; then
  check "Kiboto's files came from the native bundle, its checksum checked (path: bundle)" "grep -q 'files: from the native bundle $BUNDLE_NAME' /var/log/kiboto-install.log"
elif [ -z "${KB_ISO_FROM:-}" ]; then  # a release's own install script may be from before it said so
  check "Kiboto's files came out of the image (path: image)" "grep -q 'files: from the image' /var/log/kiboto-install.log"
fi
# Where Debian's packages came from (ADR 0027 option 4): the stick, its lists checked with Debian's keys,
# or Debian's servers. The stick's lines are gone afterwards and Debian's servers stay the sources.
counts=$($SSH "grep -o 'packages: [0-9]* from the install medium, [0-9]* from the network' /var/log/kiboto-install.log | tail -1" 2>/dev/null || true)
medium=$(printf '%s\n' "$counts" | sed -n 's/^packages: \([0-9]*\) from the install medium, [0-9]* from the network$/\1/p')
network=$(printf '%s\n' "$counts" | sed -n 's/^packages: [0-9]* from the install medium, \([0-9]*\) from the network$/\1/p')
if [ -z "$counts" ]; then came="not said (none from the stick)"
elif [ "$network" = 0 ]; then came="stick ($medium packages)"
elif [ "$medium" = 0 ]; then came="network ($network packages)"
else came="stick ($medium packages) and network ($network packages)"; fi
say "  Debian's packages for Kiboto came from: $came"
if [ "$POOL" = 1 ]; then
  if grep -q 'stick-source.sh hooks' "$SRC/packaging/image/preseed.cfg"; then
    check "Debian's installer took packages from the stick, their lists checked with Debian's keys" "grep -q 'installer used the install medium' /var/log/kiboto-install-medium.log"
  fi
  check "the stick's package lines are gone, Debian's servers stay the package sources" "! grep -rqs 'file:/var/cache/kiboto/offline' /etc/apt/sources.list /etc/apt/sources.list.d && grep -rqs 'deb.debian.org' /etc/apt/sources.list /etc/apt/sources.list.d"
  check "the stick's folder on the machine was removed once Kiboto ran" "test ! -e /var/cache/kiboto/offline"
  if [ "$OFFLINE_RUN" = 1 ]; then
    check "Debian's packages came from the stick, none from the network (path: stick)" "grep -q 'packages: [1-9][0-9]* from the install medium, 0 from the network' /var/log/kiboto-install.log"
  else
    check "Debian's packages for Kiboto came from the stick (path: stick)" "grep -q 'packages: [1-9][0-9]* from the install medium' /var/log/kiboto-install.log"
  fi
fi
# Kiboto's code is prepared when it is put in place, so no start does it again (prepared_code.py); a
# release from before that has no such file
if $SSH "test -f /opt/kiboto/current/backend/services/prepared_code.py" 2>/dev/null; then
  check "Kiboto's code was prepared when it was put in place" "cd /opt/kiboto/current && test -f backend/__pycache__/.prepared && test -f venv/.prepared && test \$(find backend -name '*.pyc' | wc -l) -ge \$(find backend -name '*.py' | wc -l)"
fi
check "update-initramfs is Debian's again and builds on its own" "grep -qx update_initramfs=yes /etc/initramfs-tools/update-initramfs.conf && test ! -e /etc/kiboto/initramfs-later && test ! -e /usr/sbin/update-initramfs.kiboto-real && ! grep -q kiboto /usr/sbin/update-initramfs"

if [ -n "$FAST" ]; then
  check "dpkg finds nothing half installed, and apt nothing missing" "test -z \"\$(dpkg --audit)\" && apt-get check"
  fw_pkgs=$(sed 's/#.*//' "$HERE/packaging/image/os-image/firmware" | tr '\n' ' ' | xargs)
  check "every firmware package and its copyright file are installed" "for p in $fw_pkgs; do dpkg-query -W -f='\${Status}\n' \"\$p\" 2>/dev/null | grep -qx 'install ok installed' && test -s \"/usr/share/doc/\$p/copyright\" || exit 1; done"
  check "the machine's own ids were made, and none is blank" "grep -Eqx '[0-9a-f]{32}' /etc/machine-id && test -s /etc/ssh/ssh_host_ed25519_key && grep -Eq ':uuid:[0-9a-f-]{36}\$' /etc/nvme/hostnqn && ! grep -q '00000000-0000' /etc/nvme/hostnqn /etc/nvme/hostid"
  check "the installer checked every file of Kiboto on the install stick, once" "test \"\$(grep -c '$STICK' /var/log/installer/syslog)\" = 1"
  if [ -z "$FILE" ]; then
    check "the installer asked about an image Kiboto did not make, and went on as answered" "grep -q 'kiboto: going on with an install image that Kiboto did not make, as chosen' /var/log/installer/syslog"
  fi
  check "the installer checked the copy on the disk, file by file" "grep -q 'every file of the system is on the disk as it was built' /var/log/installer/syslog && ! grep -q 'iboto: refused' /var/log/installer/syslog"
  check "Kiboto's unpacked bundle was removed once Kiboto ran" "test ! -e /var/cache/kiboto/image-bundle && test ! -e /var/cache/kiboto/image-bundle.copy"
  check "nothing of the system may be written by everyone" "test -z \"\$(find /etc /boot /usr /opt /root /srv /var -xdev ! -type l -perm -0002 ! \\( -type d -perm -1000 \\) -print -quit)\""
  # the build could put only the look's files in place; the installer's end writes the menu and the
  # start-up file from them, and nothing may be left for a later start (packaging/brand/apply.sh)
  check "the start-up look is whole: the new boot menu, the splash in the start-up file, nothing left to write" "test -d /var/lib/kiboto-brand/todo && test -z \"\$(ls /var/lib/kiboto-brand/todo)\" && grep -q \"^menuentry 'Kiboto OS'\" /boot/grub/grub.cfg && grep -q \"submenu 'More'\" /boot/grub/grub.cfg && grep -q themes/kiboto /boot/grub/grub.cfg && dpkg-divert --list /etc/grub.d/10_linux | grep -q /usr/lib/kiboto/grub/10_linux.debian && lsinitramfs /boot/initrd.img-\$(uname -r) | grep -q plymouth/themes/kiboto/kiboto.script"
fi
if [ "$OWN" = 1 ]; then
  check "root signs in with the password typed on the page, kept as a yescrypt hash" "perl -e 'chomp(my \$p = <STDIN>); my \$h = (getpwnam(\"root\"))[1]; exit(\$h =~ /^\\\$y\\\$/ && crypt(\$p, \$h) eq \$h ? 0 : 1)'" < "$WORK/root.pass"
  check "nothing that was typed is in the installer's logs" "! grep -rqF -f - /var/log/installer /var/log/kiboto-install.log" < "$WORK/typed.pass"
fi
if grep -q '@docker' "$SRC/packaging/image/late.sh" 2>/dev/null; then
  check "the Btrfs system disk mounts @rootfs at / and @docker at /var/lib/docker" "test \"\$(findmnt -no FSTYPE /)\" = btrfs && test \"\$(findmnt -no FSROOT /)\" = /@rootfs && test \"\$(findmnt -no FSTYPE /var/lib/docker)\" = btrfs && test \"\$(findmnt -no FSROOT /var/lib/docker)\" = /@docker"
fi
if [ "$DISK" = luks ]; then
  check "the system disk is encrypted: / is on LUKS" "lsblk -nrso TYPE \"\$(findmnt -nvo SOURCE / | sed 's/\[.*//')\" | grep -qx crypt"
fi

# The network moved from ifupdown to networkd at the first start; the next start is the first one
# on networkd alone. A broken .network or .link file cut every install-image machine off there.
stage "The same after a restart"
boot_before=$($SSH "cat /proc/sys/kernel/random/boot_id" 2>/dev/null || true)
# where the time went, from the machine's own logs, read before it restarts
$SSH "cat /var/log/installer/syslog" 2>/dev/null | grep -v passw > "$WORK/installer-syslog.log" || true
$SSH "journalctl -u kiboto-firstboot -b -o short-unix --no-pager" 2>/dev/null | hide > "$WORK/firstboot.log" || true
T1=$(date +%s)
$SSH "systemctl reboot" >/dev/null 2>&1 || true
ssh_close
unlock "$boot_before"
if [ -n "$boot_before" ]; then
  _w=0
  until boot_now=$($SSH "cat /proc/sys/kernel/random/boot_id" 2>/dev/null) && [ -n "$boot_now" ] && [ "$boot_now" != "$boot_before" ]; do
    ssh_close
    _w=$((_w + 1))
    [ "$_w" -gt 180 ] && break
    sleep 2
  done
fi
i=0
until $SSH "curl -fs -m 5 http://127.0.0.1:8082/api/health" 2>/dev/null | grep -q '"status": *"ok"'; do
  i=$((i + 1))
  if [ "$i" -gt 180 ]; then  # six minutes
    say "FAILED: after a restart the machine did not answer over SSH with Kiboto healthy. The screen said last:"
    tail -c 2000 "$WORK/console.log" | tr -d '\033' | tail -15
    exit 1
  fi
  sleep 2
done
took "**A restart, to the page's first answer**" "$(since "$T1")"
check "after a restart: Kiboto and its root service are running" "systemctl is-active -q kiboto kiboto-door"
check "after a restart: systemd-networkd manages the network port" "iface=\$(ip -4 route show default | sed -n \"s/.* dev \\([^ ]*\\).*/\\1/p\" | head -1); networkctl list --no-legend \"\$iface\" | grep -q configured"
check "after a restart: no service of the machine has failed" "test -z \"\$(systemctl --failed --no-legend --plain)\" || { systemctl --failed --no-legend --plain; false; }"

# Kiboto's own code for copies of the system, as root on the machine
envs() { $SSH "cd /opt/kiboto/current && DATA_DIR=/var/lib/kiboto ./venv/bin/python -c 'from backend.services import boot_environments as b; $1'" 2>&1; }
if [ -n "${KB_ISO_FACTS:-}${KB_ISO_SAME_AS:-}" ]; then
  stage "What the machine is made of and starts from"
  # Kiboto, just started, puts in its hook that keeps a copy of the system before packages change, while
  # the first start installs its last package (the network move). Which is first is chance, on either kind
  # of image: a copy kept then goes, as Kiboto's page deletes one, and with it the script that listed it
  # on the boot menu. Both machines are compared without one
  say "  $($SSH 'h=$(stat -c %Y /etc/apt/apt.conf.d/51kiboto-boot-env) p=$(stat -c %Y /var/lib/dpkg/info/systemd-resolved.list) && echo "the hook that keeps copies came $((h - p)) s after the first start'"'"'s last package"' 2>&1)"
  if $SSH "test -e /etc/grub.d/42_kiboto_boot_envs"; then
    envs '[b.delete_copy(c["name"], data_dir="/var/lib/kiboto") for c in b.list_boot_environments(data_dir="/var/lib/kiboto")]' >/dev/null || true
    $SSH "rm -f /etc/grub.d/42_kiboto_boot_envs && update-grub" >/dev/null 2>&1 || true
    say "  the first start had kept a copy of the system: deleted, to compare without it"
  fi
  facts=${KB_ISO_FACTS:-$WORK/facts}
  if $SSH "python3 - facts" < "$HERE/scripts/os_image_compare.py" > "$facts"; then
    say "  $(wc -l < "$facts" | tr -d ' ') files, services and settings listed"
    if [ -n "${KB_ISO_SAME_AS:-}" ]; then
      if out=$(python3 "$HERE/scripts/os_image_compare.py" compare "$KB_ISO_SAME_AS" "$facts"); then
        say "  ok      the same as a machine from the release's kind of image: $(printf '%s\n' "$out" | tail -1)"
        printf '%s\n' "$out" | sed '$d; s/^/            /'
      else
        failed=$((failed + 1)); say "  FAILED  not the same as a machine from the release's kind of image:"
        printf '%s\n' "$out" | tail -80 | sed 's/^/            /'
      fi
    fi
  else failed=$((failed + 1)); say "  FAILED  the machine's files could not be listed"; fi
fi

if [ "${KB_ISO_COPIES:-0}" = 1 ]; then
  stage "A copy of the system, started once from the boot menu"
  # as root's update step keeps one (backend/services/boot_environments.py), then the page's "Start from
  # this copy once"; a file written after the copy tells the two systems apart
  again() {  # a restart, until the machine is up again with Kiboto healthy
    was=$($SSH "cat /proc/sys/kernel/random/boot_id" 2>/dev/null || true)
    $SSH "systemctl reboot" >/dev/null 2>&1 || true
    ssh_close
    n=0
    until now=$($SSH "cat /proc/sys/kernel/random/boot_id" 2>/dev/null) && [ -n "$now" ] && [ "$now" != "$was" ] \
      && $SSH "curl -fs -m 5 http://127.0.0.1:8082/api/health" 2>/dev/null | grep -q '"status": *"ok"'; do
      n=$((n + 1))
      [ "$n" -gt 180 ] && return 1
      sleep 2
    done
  }
  said=$(envs 'r = b.before_update("check", "/var/lib/kiboto"); print(r.get("name") or r)')
  # the name alone, on a line of its own: SSH brings what is printed and what is logged in either order
  copy=$(printf '%s\n' "$said" | sed -n '/^@kiboto-[A-Za-z0-9._-]*$/p' | tail -1)
  say "  the copy: ${copy:-none. $said}"
  $SSH "touch /root/after-the-copy" || true
  check "a copy of the system was kept, and the boot menu lists it" "btrfs subvolume list / | grep -q ' path $copy\$' && grep -q 'kiboto-be-$copy' /boot/grub/grub.cfg"
  check "the next start can be from that copy" "cd /opt/kiboto/current && DATA_DIR=/var/lib/kiboto ./venv/bin/python -c 'from backend.services.boot_environments import start_once; start_once(\"$copy\", data_dir=\"/var/lib/kiboto\")'"
  again || true
  check "the machine started from the copy, as the system was then, with Kiboto healthy" "test \"\$(findmnt -no FSROOT /)\" = '/$copy' && test ! -e /root/after-the-copy && curl -fs -m 10 http://127.0.0.1:8082/api/health | grep -q '\"status\": *\"ok\"'"
  again || true
  check "the start after that is the usual system again, with Kiboto healthy" "test \"\$(findmnt -no FSROOT /)\" = /@rootfs && test -e /root/after-the-copy && curl -fs -m 10 http://127.0.0.1:8082/api/health | grep -q '\"status\": *\"ok\"'"
fi

stage "Where the time went"
printf '\n| Part | Time |\n|---|---|\n'
cat "$PHASES"
sh "$HERE/scripts/install_phases.sh" "$WORK/installer-syslog.log" "$WORK/firstboot.log" \
  || say "(the machine's own logs could not be read for the parts)"

stage "Result"
if [ "$failed" != 0 ]; then
  say "FAILED: $failed check(s). What the machine logged last:"
  $SSH "journalctl -u kiboto -u kiboto-door -n 30 --no-pager | cut -c1-220" | hide || true
  install_said
  exit 1
fi
say "Kiboto OS installs from its install image and runs ($IMAGE)"
