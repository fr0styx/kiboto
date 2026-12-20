#!/bin/sh
# Installs Kiboto OS for real and checks that it runs:
#
#   sh scripts/os_install_check.sh <kiboto image>@sha256:<digest>
#
# A fresh Debian 13 (Debian's own cloud image, checked against Debian's checksum file) is started as
# a virtual machine with the QEMU of that Kiboto image. packaging/install.sh of this checkout then
# installs that image in it, as it does on a real machine, and the result is looked at: the services,
# the web process and who it runs as, the storage tools, Docker, and the same again after a restart.
# The image is installed with --unsigned, because this runs before a build is signed.
#
# Needs Docker, /dev/kvm, curl, ssh and ssh-keygen. Nothing outside the work folder is touched.
#   KB_OS_DIR     the work folder (default: a new temporary one, removed at the end)
#   KB_OS_BASE    a Debian 13 cloud image already on this machine, instead of downloading one
#   KB_OS_PORT    the port on this machine's loopback for SSH into the virtual machine (default 2230)
#   KB_OS_KEEP=1  leave the virtual machine running at the end, to look at it
#   KB_OS_INSTALLER  another install script than this checkout's (to try the check itself against a broken one)
#   KB_OS_PREPARE=<file>  make a prepared disk instead of checking: a fresh Debian 13 in which the
#                 installer's packages, and ZFS's for when it is first needed, are downloaded (not
#                 installed: Debian's Samba would write a config, and the installer then refuses the
#                 machine; an installed ZFS would make the install keep ZFS), saved to <file>
#   KB_OS_UPDATE=1  after the restart, also update the machine to the same build through the root
#                 service and go back with Revert, checking it after each (the machine is then a test
#                 machine: it takes main builds and unsigned images, which a real one never does)
#   KB_OS_VM_IMAGE  start the virtual machine with the QEMU of this image instead of the one to install
#                 (CI boots with the last published build while the new one is still being made)
#   KB_OS_IMAGE_CMD with "--wait" in place of the image: a command that prints the image to install.
#                 It runs once the machine is up, so the boot overlaps whatever the command waits for.
#   KB_OS_FROM    an earlier release (image@sha256): it is installed first, a ZFS mirror, a shared folder
#                 and a file are made through Kiboto's API (scripts/os_upgrade_data.py) on two extra
#                 drives, then the machine updates to <image> through the root service and all three
#                 are checked again; this build then makes a new pool with a shared folder on a third
#                 drive, and everything is checked once more after a restart. The update a real
#                 machine takes.
#   KB_OS_SIGNED=1  with KB_OS_FROM: the update keeps the machine's own settings, so the earlier
#                 release takes <image> only as a real machine would: a release signed for its tag
#                 (promote.yml, once the release is signed). Without it the machine is told to take
#                 main builds and unsigned images, so CI can try a build that is not signed yet.
#   KB_OS_SECURE_BOOT=1  the machine starts with Secure Boot on (OVMF with Microsoft's keys): the
#                 install queues no key (it has no ZFS); ZFS is then added as for a first ZFS pool,
#                 which queues the machine's key, ZFS waits for it, and at the restart the firmware's
#                 key manager is answered through QEMU's monitor as a person at the screen would
#   KB_OS_PREPARED  such a disk, used instead of a fresh Debian: the install and the later ZFS skip
#                 their downloads. It belongs to one install.sh and one Debian image (the workflow
#                 keys it by both); anything else gets a fresh Debian.
# A fresh install has no ZFS (ADR 0027): that is checked, and at the end ZFS is added through the
# page's API, as for a first ZFS pool. An update run's earlier release made a ZFS mirror (adding ZFS
# first where that release adds it when first needed), and ZFS must stay as it was.
#   KB_OS_BUNDLE  the native bundle of <image> (scripts/native_bundle.sh, ADR 0027; CI keeps it as the
#                 run's native-bundle artifact): it is put in the machine's offline folder and this
#                 checkout's install script is stamped with <image> and the bundle's checksum, as a
#                 release's is; the install must then take Kiboto from the bundle. Not with KB_OS_FROM
#                 or KB_OS_INSTALLER. Either way the check says which path installed Kiboto.
set -eu
IMAGE=${1:-}
usage() { echo "usage: os_install_check.sh <image>@sha256:<digest> | --wait (with KB_OS_IMAGE_CMD and KB_OS_VM_IMAGE)" >&2; exit 2; }
if [ "$IMAGE" = --wait ]; then
  [ -n "${KB_OS_IMAGE_CMD:-}" ] && [ -n "${KB_OS_VM_IMAGE:-}" ] || usage
else
  case "$IMAGE" in *@sha256:*) ;; *) usage ;; esac
fi
# the image whose QEMU and qemu-img run the machine; the one installed in it is $IMAGE
VM_IMAGE=${KB_OS_VM_IMAGE:-$IMAGE}
HERE=$(cd "$(dirname "$0")/.." && pwd)
PORT=${KB_OS_PORT:-2230}
SEED_PORT=$((PORT + 5000))  # where the new machine reads its first-start settings from this one
NAME=kb-os-check-$PORT
DEBIAN=https://cloud.debian.org/images/cloud/trixie/latest
DEBIAN_IMAGE=debian-13-generic-amd64.qcow2
made=""
if [ -n "${KB_OS_DIR:-}" ]; then WORK=$KB_OS_DIR; mkdir -p "$WORK"; else WORK=$(mktemp -d); made=1; fi
KEY=$WORK/id_ed25519
SSH_CTL=/tmp/kb-os-ssh-$PORT.sock
SSH="ssh -i $KEY -p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5 -o ServerAliveInterval=15 -o ControlMaster=auto -o ControlPath=$SSH_CTL -o ControlPersist=120 root@127.0.0.1"
ssh_close() { ssh -O exit -o ControlPath="$SSH_CTL" root@127.0.0.1 >/dev/null 2>&1 || true; }
failed=0

say() { printf '%s\n' "$*"; }
stage() { printf '\n== %s (%s s)\n' "$*" "$(( $(date +%s) - T0 ))"; }
# a first-sign-in code may be in what the installer prints: it is never shown
hide() { sed 's/[A-Z0-9]\{4\}-[A-Z0-9]\{4\}-[A-Z0-9]\{4\}/(code not shown)/g'; }
end() {
  rc=$?
  ssh_close
  if [ "${KB_OS_KEEP:-0}" = 1 ] && [ "$rc" = 0 ]; then
    say "left running: $SSH"
  else
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    [ -n "$made" ] && docker run --rm -v "$WORK":/vm --entrypoint sh "$VM_IMAGE" -c 'rm -rf /vm/* /vm/.[!.]*' >/dev/null 2>&1 && rmdir "$WORK" 2>/dev/null
  fi
  exit "$rc"
}
trap end EXIT
T0=$(date +%s)

[ -e /dev/kvm ] || { say "This machine has no /dev/kvm: a virtual machine cannot be started here."; exit 1; }

stage "A fresh Debian 13"
if [ -n "${KB_OS_PREPARED:-}" ]; then
  BASE=$KB_OS_PREPARED
  [ -f "$BASE" ] || { say "$BASE is not there"; exit 1; }
  say "using the prepared disk $(basename "$BASE"): the packages are already downloaded in it"
elif [ -n "${KB_OS_BASE:-}" ]; then
  BASE=$KB_OS_BASE
  [ -f "$BASE" ] || { say "$BASE is not there"; exit 1; }
  say "using $BASE"
else
  BASE=$WORK/$DEBIAN_IMAGE
  curl -fsSL --retry 5 --retry-delay 10 -o "$WORK/SHA512SUMS" "$DEBIAN/SHA512SUMS"
  want=$(grep " $DEBIAN_IMAGE\$" "$WORK/SHA512SUMS" | cut -d' ' -f1)
  [ -n "$want" ] || { say "Debian's checksum file does not list $DEBIAN_IMAGE"; exit 1; }
  if [ ! -f "$BASE" ] || [ "$(sha512sum "$BASE" | cut -d' ' -f1)" != "$want" ]; then
    curl -fsSL --retry 5 --retry-delay 10 -o "$BASE" "$DEBIAN/$DEBIAN_IMAGE"
  fi
  [ "$(sha512sum "$BASE" | cut -d' ' -f1)" = "$want" ] || { say "the Debian image does not match Debian's checksum"; exit 1; }
  say "$DEBIAN_IMAGE matches Debian's checksum"
fi

# what the new machine is told at its first start (cloud-init reads it from this machine): root may
# sign in with a key made for this run only
rm -f "$KEY" "$KEY.pub"
ssh-keygen -q -t ed25519 -N "" -C kb-os-check -f "$KEY"
mkdir -p "$WORK/seed"
printf 'instance-id: kb-os-check-%s\nlocal-hostname: kiboto-check\n' "$(date +%s)" > "$WORK/seed/meta-data"
: > "$WORK/seed/vendor-data"
cat > "$WORK/seed/user-data" <<UD
#cloud-config
hostname: kiboto-check
disable_root: false
ssh_pwauth: false
users:
  - name: root
    ssh_authorized_keys:
      - $(cat "$KEY.pub")
growpart: {mode: auto, devices: ['/']}
UD

docker pull -q "$VM_IMAGE" >/dev/null
# the firmware: plain UEFI, or with Secure Boot on and Microsoft's keys (as a PC comes)
CODE=OVMF_CODE_4M.fd VARS=OVMF_VARS_4M.fd MACHINE=q35 SECURE=""
if [ "${KB_OS_SECURE_BOOT:-0}" = 1 ]; then
  CODE=OVMF_CODE_4M.secboot.fd VARS=OVMF_VARS_4M.ms.fd MACHINE=q35,smm=on
  SECURE="-global driver=cfi.pflash01,property=secure,value=on"
fi
DATA_DRIVES=""
if [ -n "${KB_OS_FROM:-}" ]; then  # empty 2 GB drives: two for the pool the update must keep, one for a new pool after
  for n in 1 2 3; do
    truncate -s 2G "$WORK/data$n.raw"
    DATA_DRIVES="$DATA_DRIVES -drive file=/vm/data$n.raw,if=none,id=data$n,format=raw,cache=unsafe -device virtio-blk-pci,drive=data$n,serial=KBUPGRADE$n"
  done
fi
docker rm -f "$NAME" >/dev/null 2>&1 || true
# The machine's own network view: QEMU's forward then listens on this machine's loopback, and the
# guest sees SSH come from its own gateway (through a Docker network it would see that network's
# address, which is the range the Docker inside the guest takes, and its answers would go nowhere).
docker run -d --name "$NAME" --no-healthcheck --network host --device /dev/kvm \
  -v "$WORK":/vm -v "$BASE":/base.qcow2:ro --entrypoint sh "$VM_IMAGE" -c "
    cd /vm/seed && python3 -m http.server $SEED_PORT --bind 127.0.0.1 >/vm/seed.log 2>&1 &
    rm -f /vm/os.qcow2 && qemu-img create -q -f qcow2 -F qcow2 -b /base.qcow2 /vm/os.qcow2 24G
    cp /usr/share/OVMF/$VARS /vm/vars.fd
    exec qemu-system-x86_64 -enable-kvm -machine $MACHINE -cpu host -smp ${KB_OS_CPUS:-4} -m ${KB_OS_MEM:-4096} -display none \
      -serial file:/vm/console.log -monitor unix:/vm/monitor.sock,server,nowait $SECURE \
      -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/$CODE \
      -drive if=pflash,format=raw,file=/vm/vars.fd \
      -drive file=/vm/os.qcow2,if=none,id=os,format=qcow2,cache=unsafe -device virtio-blk-pci,drive=os,serial=KBCHECKOS,bootindex=0 \
      -netdev user,id=n0,hostfwd=tcp:127.0.0.1:$PORT-:22 -device virtio-net-pci,netdev=n0,addr=0x9 \
      -smbios 'type=1,serial=ds=nocloud;s=http://10.0.2.2:$SEED_PORT/' -device virtio-rng-pci $DATA_DRIVES" >/dev/null

wait_ssh() {  # wait_ssh <minutes>: until the machine answers
  i=0
  until $SSH true 2>/dev/null; do
    i=$((i + 1))
    if [ "$i" -gt $(( $1 * 30 )) ]; then
      say "no SSH after $1 minutes. The machine's screen said last:"
      docker exec "$NAME" tail -c 1500 /vm/console.log 2>/dev/null | tr -d '\033' | tail -12
      docker logs "$NAME" 2>&1 | tail -5
      return 1
    fi
    docker inspect "$NAME" --format '{{.State.Running}}' 2>/dev/null | grep -q true || { say "the virtual machine stopped:"; docker logs "$NAME" 2>&1 | tail -8; return 1; }
    sleep 2
  done
}
wait_ssh 6
say "up: Debian $($SSH 'cat /etc/debian_version; uname -r' | tr '\n' ' ')"

if [ -n "${KB_OS_PREPARE:-}" ]; then
  stage "Preparing a disk: the packages install.sh and the first ZFS pool would download"
  $SSH "cat > /root/install.sh" < "$HERE/packaging/install.sh"
  # install.sh's own variables and functions (TOOLS, missing), without running it
  $SSH "sh -s" <<'PREP'
set -eu
sed '/^case "${1:-}" in$/,$d' /root/install.sh > /root/install-functions.sh
. /root/install-functions.sh
export DEBIAN_FRONTEND=noninteractive
contrib_sources
apt-get update -qq
# downloaded only: a fresh install has no ZFS (ADR 0027), and an installed ZFS would make it keep ZFS;
# ZFS's packages and this kernel's headers wait for when ZFS is added
# shellcheck disable=SC2086
need=$(missing $TOOLS $FIRST_START "linux-headers-$(uname -r)" $ZFS)
# shellcheck disable=SC2086
[ -z "$need" ] || apt-get install -y -qq --no-install-recommends --download-only $need >/dev/null
echo "$(ls /var/cache/apt/archives/*.deb | wc -l) packages downloaded"
# the next start is a first start again: a new machine id, and cloud-init reads its settings anew
cloud-init clean --logs >/dev/null 2>&1 || true
truncate -s 0 /etc/machine-id
rm -f /root/install.sh /root/install-functions.sh
sync
PREP
  $SSH "systemctl poweroff" 2>/dev/null || true
  ssh_close
  i=0
  while docker inspect "$NAME" --format '{{.State.Running}}' 2>/dev/null | grep -q true; do
    i=$((i + 1)); [ "$i" -gt 180 ] && { say "the machine did not shut down"; exit 1; }; sleep 1
  done
  out_dir=$(cd "$(dirname "$KB_OS_PREPARE")" && pwd); out_name=$(basename "$KB_OS_PREPARE")
  docker run --rm -v "$WORK":/vm -v "$BASE":/base.qcow2:ro -v "$out_dir":/out --entrypoint qemu-img "$VM_IMAGE" \
    convert -c -O qcow2 /vm/os.qcow2 "/out/$out_name"
  chmod 644 "$KB_OS_PREPARE" 2>/dev/null || true
  say "prepared disk: $KB_OS_PREPARE ($(du -h "$KB_OS_PREPARE" | cut -f1))"
  exit 0
fi

wait_for_build() {
  if [ "$IMAGE" = --wait ]; then
    stage "Waiting for the build to install"
    IMAGE=$(sh -c "$KB_OS_IMAGE_CMD") || { say "no build to install"; exit 1; }
    case "$IMAGE" in *@sha256:*) ;; *) say "not an image by digest: $IMAGE"; exit 1 ;; esac
    say "$IMAGE"
  fi
}
FIRST=$IMAGE
if [ -n "${KB_OS_FROM:-}" ]; then
  case "$KB_OS_FROM" in *@sha256:*) ;; *) say "KB_OS_FROM must name an image by digest"; exit 2 ;; esac
  FIRST=$KB_OS_FROM  # the earlier release first; this run's build is the update
else
  wait_for_build
  FIRST=$IMAGE
fi

stage "Kiboto installs itself"
INSTALLER=${KB_OS_INSTALLER:-$HERE/packaging/install.sh}
if [ -n "${KB_OS_FROM:-}" ] && [ -z "${KB_OS_INSTALLER:-}" ]; then
  # an earlier release is installed with its own installer, as a machine of that time was
  docker pull -q "$KB_OS_FROM" >/dev/null
  docker run --rm --entrypoint cat "$KB_OS_FROM" /app/packaging/install.sh > "$WORK/install-from.sh"
  INSTALLER=$WORK/install-from.sh
  say "with the installer of $(docker run --rm --entrypoint python3 "$KB_OS_FROM" -c 'from backend import __version__; print(__version__)' 2>/dev/null || echo 'that release')"
fi
# Stop only the timers. A daily job can already be starting on first boot.
# Stopping its service sends TERM and can leave a failed unit and a running apt-get.
$SSH "sh -s" <<'WAIT_FOR_APT'
set -eu
systemctl stop apt-daily.timer apt-daily-upgrade.timer
for _i in $(seq 1 120); do
  states=$(systemctl show --property=ActiveState --value apt-daily.service apt-daily-upgrade.service)
  if ! printf '%s\n' "$states" | grep -Eq '^(activating|active|reloading|deactivating)$' &&
     ! fuser /var/lib/dpkg/lock-frontend >/dev/null 2>&1; then
    exit 0
  fi
  sleep 5
done
echo "Timed out waiting for Debian package jobs before installation" >&2
exit 1
WAIT_FOR_APT
$SSH "cat > /root/install.sh" < "$INSTALLER"
# install.sh keeps a kiboto.env that is there: the test machine never sends the weekly report
if [ "${HEALTH_SIGNAL:-}" = off ]; then
  $SSH "mkdir -p /etc/kiboto && printf 'HEALTH_SIGNAL=off\n' >> /etc/kiboto/kiboto.env"
fi
# the native bundle, named with its checksum by the install script as a release names its own
BUNDLE_NAME=""
if [ -n "${KB_OS_BUNDLE:-}" ]; then
  [ -z "${KB_OS_FROM:-}" ] && [ -z "${KB_OS_INSTALLER:-}" ] || { say "KB_OS_BUNDLE goes with this checkout's install script only"; exit 2; }
  [ -s "$KB_OS_BUNDLE" ] || { say "no native bundle at $KB_OS_BUNDLE"; exit 1; }
  BUNDLE_NAME=$(basename "$KB_OS_BUNDLE")
  sh "$HERE/scripts/stamp_installer.sh" "$FIRST" "$BUNDLE_NAME" "$(sha256sum "$KB_OS_BUNDLE" | cut -d' ' -f1)" > "$WORK/install-bundle.sh"
  $SSH "cat > /root/install.sh" < "$WORK/install-bundle.sh"
  $SSH "mkdir -p /var/cache/kiboto/offline && cat > /var/cache/kiboto/offline/$BUNDLE_NAME" < "$KB_OS_BUNDLE"
  say "  with the native bundle $BUNDLE_NAME"
fi
rc=0
$SSH "sh /root/install.sh --image '$FIRST' --unsigned > /root/install.log 2>&1" || rc=$?
$SSH "tail -25 /root/install.log" | hide
if [ "$rc" != 0 ]; then
  say ""
  say "FAILED: the installer ended with $rc"
  $SSH "systemctl --failed --no-legend --plain | head -10; journalctl -u kiboto -u kiboto-door -n 30 --no-pager 2>/dev/null | cut -c1-240" | hide || true
  exit 1
fi

# one check: a name, and a command run in the machine that must succeed (SHOW: lines of its output
# said when it fails)
check() {
  what=$1; shift
  if out=$($SSH "$@" 2>&1); then
    say "  ok      $what"
  else
    failed=$((failed + 1))
    say "  FAILED  $what"
    printf '%s\n' "$out" | hide | tail -"${SHOW:-6}" | sed 's/^/            /'
  fi
}
# the machine's failed services (those whose names match $1 left out), and when one of Debian's daily
# package jobs is among them, what it logged: its failure is otherwise gone with the next restart
failed_units() {
  printf '%s' "f=\$(systemctl --failed --no-legend --plain | grep -v '${1:-^$}'); test -z \"\$f\" && exit 0; echo \"\$f\"; \
for u in apt-daily-upgrade apt-daily; do case \"\$f\" in *\$u.service*) echo \"-- journalctl -u \$u:\"; journalctl -u \$u -n 30 --no-pager | cut -c1-200;; esac; done; exit 1"
}
check_failed_units() {
  SHOW=45
  check "$1" "$(failed_units "${2:-}")"
  SHOW=6
}
look() {
  check "Kiboto's service is running" "systemctl is-active -q kiboto"
  check "Kiboto's root service is running" "systemctl is-active -q kiboto-door"
  check "Kiboto answers and says it is healthy" "curl -fs -m 10 http://127.0.0.1:8082/api/health | grep -q '\"status\": *\"ok\"'"
  check "the web process runs as its own user, not as root" "test \"\$(ps -o user= -p \$(systemctl show -p MainPID --value kiboto))\" = kiboto"
  check "the root service runs as root" "test \"\$(ps -o user= -p \$(systemctl show -p MainPID --value kiboto-door))\" = root"
  check "the machine is marked as Kiboto's, and the install as finished" "test -f /etc/kiboto/managed && test ! -e /etc/kiboto/install-started"
  if [ "${SB_WAITING:-0}" = 1 ]; then
    # Secure Boot, before the step at the screen: ZFS is built and signed but may not load yet
    check "ZFS waits for the Secure Boot key: queued, code kept, not loaded" "mokutil --list-new | grep -q 'DKMS module signing key' && test -s /etc/kiboto/secure-boot-code && test \"\$(stat -c %a /etc/kiboto/secure-boot-code)\" = 600 && ! lsmod | grep -q '^zfs '"
    check "the screen says what is left to do" "grep -q 'Enroll MOK' /etc/issue.d/kiboto-secure-boot.issue"
    check_failed_units "no other service of the machine has failed" zfs
    return 0
  fi
  check_failed_units "no service of the machine has failed"
  case "${ZFS_WANT:-absent}" in
    present) check "ZFS is loaded and its tools answer" "modprobe zfs && zpool list >/dev/null && zfs version | head -2" ;;
    # ADR 0027: added when the first ZFS pool is made, never at the install
    absent) check "ZFS is not installed: no ZFS package, kernel headers or DKMS, no module" "for p in zfs-dkms zfsutils-linux zfs-zed dkms; do dpkg -s \$p >/dev/null 2>&1 && { echo \"installed: \$p\"; exit 1; }; done; dpkg -l 'linux-headers-*' 2>/dev/null | grep '^ii' && exit 1; ! lsmod | grep -q '^zfs '" ;;
    *) say "  ZFS: $($SSH 'dpkg -s zfs-dkms >/dev/null 2>&1 && echo installed by that release || echo not installed by that release')" ;;
  esac
  check "btrfs, ext4 and the drive tools are there" "for t in mkfs.btrfs mkfs.ext4 smartctl hdparm nft; do command -v \$t >/dev/null || { echo \"missing: \$t\"; exit 1; }; done"
  check "Docker runs" "docker info >/dev/null"
  check "Samba and NFS are installed" "command -v smbd >/dev/null && command -v exportfs >/dev/null"
  if [ "${EARLIER:-0}" = 1 ]; then  # the release updated from held Docker too, before 2.1.1
    [ "${ZFS_WANT:-absent}" != present ] || check "ZFS is held at the tested version" "apt-mark showhold | grep -q zfs"
  elif [ "${ZFS_WANT:-absent}" = present ]; then
    check "ZFS is held at the tested version; Docker takes Debian's security fixes" "apt-mark showhold | grep -q zfs && ! apt-mark showhold | grep -q docker"
  else
    check "nothing of ZFS is held (it is not there); Docker takes Debian's security fixes" "! apt-mark showhold | grep -q zfs && ! apt-mark showhold | grep -q docker"
  fi
  check "the kernel takes Debian's security fixes (it is not held)" "! apt-mark showhold | grep -q linux-image"
  check "Debian's security fixes are set to install by themselves" "grep -q Debian-Security /etc/apt/apt.conf.d/52kiboto-security"
  # in an update run the administrator has signed in, and the install log is the earlier release's
  [ -n "${KB_OS_FROM:-}" ] || check "Kiboto waits for its first sign-in" "curl -fs -m 10 http://127.0.0.1:8082/api/auth/first-run | grep -q '\"waiting\": *true'"
  check "the page itself is served" "curl -fs -m 10 http://127.0.0.1:8082/ | grep -qi '<title'"
  # an earlier release may still build them on the machine; this build must not
  [ -n "${KB_OS_FROM:-}" ] || check "its Python packages came from the image or its bundle, nothing downloaded" "grep -Eq 'Python packages: taken from the (image|native bundle)' /root/install.log"
}

stage "Which path installed Kiboto's files"
path=$($SSH "grep -o 'files: from the [a-z ]*' /root/install.log | tail -1" 2>/dev/null | hide | sed 's/^files: from the //')
say "  Kiboto's files came from: $( [ "$path" = "native bundle" ] && echo bundle || echo "${path:-not said}" )"
if [ -n "$BUNDLE_NAME" ]; then
  check "Kiboto's files came from the native bundle, its checksum checked (path: bundle)" "grep -q 'files: from the native bundle $BUNDLE_NAME' /root/install.log"
elif [ -z "${KB_OS_FROM:-}" ] && [ -z "${KB_OS_INSTALLER:-}" ]; then
  check "Kiboto's files came out of the image (path: image)" "grep -q 'files: from the image' /root/install.log"
fi

stage "The installed machine"
ZFS_WANT=absent
if [ -n "${KB_OS_FROM:-}" ]; then
  EARLIER=1  # an update run looks at the earlier release first
  ZFS_WANT=any  # as that release's installer left it
fi
look
$SSH "readlink /opt/kiboto/current; /opt/kiboto/current/venv/bin/python --version; df -h / | tail -1" | sed 's/^/  /'

# the state of adding ZFS, once its job has ended (up to thirty minutes: it is built for the kernel)
zfs_added() {
  i=0
  while $SSH "systemctl is-active -q kiboto-zfs-add" 2>/dev/null; do
    i=$((i + 1)); [ "$i" -gt 360 ] && break; sleep 5
  done
  $SSH "python3 -c 'import json; print(json.load(open(\"/var/lib/kiboto/zfs_add.json\")).get(\"result\", \"\"))'" 2>/dev/null
}
if [ "${KB_OS_SECURE_BOOT:-0}" = 1 ]; then
  check "the install queued no Secure Boot key (it has no ZFS to sign)" "test ! -e /etc/kiboto/secure-boot-code && ! mokutil --list-new 2>/dev/null | grep -q 'DKMS module signing key'"
  stage "ZFS added when first needed, with Secure Boot on"
  # what the page asks when ZFS is picked for a new pool: the root service's packages.zfs, as Kiboto's
  # own web process asks it
  $SSH "cd /opt/kiboto/current && sudo -u kiboto env DATA_DIR=/var/lib/kiboto ./venv/bin/python -c 'from backend import door; print(door.call(\"packages.zfs\", timeout=60))'" \
    || say "  the root service refused or failed to add ZFS"
  result=$(zfs_added)
  check "ZFS was built and the machine's key queued: a restart is asked for (said: ${result:-nothing})" "test '$result' = restart"
  SB_WAITING=1
  look
fi

# hands the update to the root service of the installed version, old or new (scripts/update_start.py)
update_start() {
  $SSH "printf %s '$(base64 < "$(dirname "$0")/update_start.py" | tr -d '\n')' | base64 -d > /tmp/kb-update-start.py && chmod 644 /tmp/kb-update-start.py && cd /opt/kiboto/current && sudo -u kiboto env DATA_DIR=/var/lib/kiboto PYTHONPATH=/opt/kiboto/current ./venv/bin/python /tmp/kb-update-start.py '$IMAGE' \"\$(sudo -u kiboto ./venv/bin/python -c 'from backend import __version__; print(__version__)')\""
}

if [ -n "${KB_OS_FROM:-}" ]; then
  stage "A pool, a shared folder and a file on the earlier release"
  $SSH "cat > /root/os_upgrade_data.py" < "$HERE/scripts/os_upgrade_data.py"
  $SSH "python3 /root/os_upgrade_data.py make /dev/disk/by-id/virtio-KBUPGRADE1 /dev/disk/by-id/virtio-KBUPGRADE2" || failed=$((failed + 1))
  ZFS_WANT=present  # the mirror needs it: the update must keep it exactly as it is
  wait_for_build
  stage "The update to this build through the root service"
  EARLIER=0
  if [ "${KB_OS_SIGNED:-0}" = 1 ]; then
    say "  with the machine's own settings: only a signed release is taken"
  else
    $SSH "printf 'KIBOTO_ACCEPT_MAIN_BUILDS=1\nUPDATE_SIGNATURES=off\n' >> /etc/kiboto/kiboto.env && systemctl restart kiboto-door kiboto"
  fi
  i=0
  until $SSH "curl -fs -m 5 -o /dev/null http://127.0.0.1:8082/api/health" 2>/dev/null; do
    i=$((i + 1)); [ "$i" -gt 180 ] && break; sleep 1
  done
  before=$($SSH "readlink /opt/kiboto/current")
  $SSH "docker pull -q '$IMAGE' >/dev/null" || say "  the build could not be downloaded"
  update_start \
    || say "  the root service refused or failed the update"
  sleep 3
  i=0
  until $SSH "curl -fs -m 5 -o /dev/null http://127.0.0.1:8082/api/health" 2>/dev/null; do
    i=$((i + 1)); [ "$i" -gt 180 ] && break; sleep 1
  done
  check "the update switched to a new release folder" "test \"\$(readlink /opt/kiboto/current)\" != '$before'"
  look
  $SSH "python3 /root/os_upgrade_data.py look" || failed=$((failed + 1))
  stage "A new pool and shared folder on this build, without a restart"
  $SSH "python3 /root/os_upgrade_data.py after /dev/disk/by-id/virtio-KBUPGRADE3" || failed=$((failed + 1))
  stage "People, their own folders and shared folders (SMB, NFS, the page, a limit, the Recycle Bin)"
  $SSH "cat > /root/os_people_trials.py" < "$HERE/scripts/os_people_trials.py"
  $SSH "python3 /root/os_people_trials.py" || failed=$((failed + 1))
fi

# keys for the firmware's key manager, through QEMU's monitor, as a person at the screen types them
mok_keys() {
  for k in "$@"; do
    docker exec "$NAME" python3 -c "import socket,sys; s=socket.socket(socket.AF_UNIX); s.connect('/vm/monitor.sock'); s.recv(4096); s.sendall(('sendkey '+sys.argv[1]+'\\n').encode()); s.recv(4096)" "$k" >/dev/null 2>&1
    sleep 1
  done
}
# until the console shows these words (the key manager writes to the serial console too)
console_says() {
  i=0
  until docker exec "$NAME" sh -c "tr -d '\\033' < /vm/console.log | grep -q '$1'" 2>/dev/null; do
    i=$((i + 1)); [ "$i" -gt "${2:-60}" ] && return 1; sleep 1
  done
}

stage "The same after a restart"
boot_before=$($SSH "cat /proc/sys/kernel/random/boot_id" 2>/dev/null || true)
if [ "${SB_WAITING:-0}" = 1 ]; then
  # the code the install showed on the screen, read inside the machine: never printed here
  sb_code=$($SSH "cat /etc/kiboto/secure-boot-code" | tr -dc 0-9)
  docker exec "$NAME" sh -c ': > /vm/console.log' 2>/dev/null || true
  $SSH "systemctl reboot" 2>/dev/null || true
  if console_says "Press any key to perform MOK management" 90; then
    say "  the firmware's key manager asks: enrolling the machine's key as the person at the screen would"
    mok_keys ret
    console_says "Enroll MOK" 20 && mok_keys down ret       # Enroll MOK
    console_says "Continue" 20 && mok_keys down ret          # past "View key 0" to Continue
    console_says "Enroll the key" 20 && mok_keys down ret    # Yes
    console_says "Password" 20 && mok_keys $(printf '%s' "$sb_code" | sed 's/./& /g') ret
    console_says "Reboot" 20 && mok_keys ret
  else
    failed=$((failed + 1)); say "  FAILED  the firmware's key manager did not ask at the restart"
  fi
  SB_WAITING=0
  ZFS_WANT=present  # the firmware knows the key now: ZFS loads
else
  $SSH "systemctl reboot" 2>/dev/null || true
fi
ssh_close
if [ -n "$boot_before" ]; then
  _w=0
  until boot_now=$($SSH "cat /proc/sys/kernel/random/boot_id" 2>/dev/null) && [ -n "$boot_now" ] && [ "$boot_now" != "$boot_before" ]; do
    ssh_close
    _w=$((_w + 1))
    [ "$_w" -gt 180 ] && break
    sleep 2
  done
fi
wait_ssh 6
i=0
until $SSH "curl -fs -m 5 -o /dev/null http://127.0.0.1:8082/api/health" 2>/dev/null; do
  i=$((i + 1)); [ "$i" -gt 180 ] && break; sleep 1
done
look
if [ "${KB_OS_SECURE_BOOT:-0}" = 1 ]; then
  check "Secure Boot is on, and the firmware knows the machine's key" "mokutil --sb-state | grep -q 'SecureBoot enabled' && mokutil --test-key /var/lib/dkms/mok.pub | grep -q 'already enrolled'"
  check "the code and the note on the screen are gone" "test ! -e /etc/kiboto/secure-boot-code && test ! -e /etc/issue.d/kiboto-secure-boot.issue"
fi
if [ -n "${KB_OS_FROM:-}" ]; then
  $SSH "python3 /root/os_upgrade_data.py look" || failed=$((failed + 1))
fi

# until Kiboto answers again after a switch (up to three minutes)
healthy() {
  i=0
  until $SSH "curl -fs -m 5 -o /dev/null http://127.0.0.1:8082/api/health" 2>/dev/null; do
    i=$((i + 1)); [ "$i" -gt 180 ] && return 1; sleep 1
  done
}
# the update helper's whole run is over: it holds the update lock past Kiboto's first answer (it
# checks the root service, records the result and tidies old versions), and an update or Revert
# asked for before then is told one is already running
update_done() {
  i=0
  until $SSH "test ! -e /opt/kiboto/switching.json && flock -n /opt/kiboto/update.lock true" 2>/dev/null; do
    i=$((i + 1)); [ "$i" -gt 180 ] && return 1; sleep 1
  done
}
# a command of Kiboto's own, as its web process would ask the root service
as_kiboto() {
  $SSH "cd /opt/kiboto/current && sudo -u kiboto env DATA_DIR=/var/lib/kiboto ./venv/bin/python -c '$1' ${2:-}"
}

if [ "${KB_OS_UPDATE:-0}" = 1 ]; then
  stage "An update to the same build through the root service, and Revert"
  $SSH "printf 'KIBOTO_ACCEPT_MAIN_BUILDS=1\nUPDATE_SIGNATURES=off\n' >> /etc/kiboto/kiboto.env && systemctl restart kiboto-door kiboto"
  healthy || say "  Kiboto did not answer after its settings changed"
  before=$($SSH "readlink /opt/kiboto/current")
  $SSH "docker pull -q '$IMAGE' >/dev/null" || say "  the build could not be downloaded again"
  update_start \
    || say "  the root service refused or failed the update"
  sleep 3
  healthy || say "  Kiboto did not answer after the update"
  update_done || say "  the update was still running after 3 minutes"
  check "the update switched to a new release folder" "test \"\$(readlink /opt/kiboto/current)\" != '$before'"
  look
  as_kiboto 'from backend import door; from backend.services import native_update as nu; v = nu.versions_to_go_back_to("/var/lib/kiboto"); door.call("update.back", snapshot_id=v[0]["id"], user_id="", password="", timeout=600)' \
    || say "  the root service refused or failed Revert"
  sleep 3
  healthy || say "  Kiboto did not answer after Revert"
  update_done || say "  Revert was still running after 3 minutes"
  check "Revert went back to the release folder from before" "test \"\$(readlink /opt/kiboto/current)\" = '$before'"
  look
fi

if [ -z "${KB_OS_FROM:-}" ] && [ "${KB_OS_SECURE_BOOT:-0}" != 1 ]; then
  stage "ZFS added when first needed, through the page's API"
  $SSH "cat > /root/os_upgrade_data.py" < "$HERE/scripts/os_upgrade_data.py"
  $SSH "python3 /root/os_upgrade_data.py zfs" || failed=$((failed + 1))
  # each says what it found when it fails: the add's record, the holds, its unit's last lines
  record="echo '-- the add:'; cat /var/lib/kiboto/zfs_add.json; echo; journalctl -u kiboto-zfs-add -n 8 --no-pager | cut -c1-200"
  SHOW=16
  check "ZFS loads at once, without a restart, and is held as an install that built it held it" \
    "lsmod | grep -q '^zfs ' || { echo 'the zfs module is not loaded'; $record; exit 1; }; zpool list >/dev/null || exit 1; \
apt-mark showhold | grep -q zfs-dkms || { echo '-- held now:'; apt-mark showhold; $record; exit 1; }"
  check "ZFS was added as Kiboto's own job, which ended well" \
    "r=\$(python3 -c 'import json; print(json.load(open(\"/var/lib/kiboto/zfs_add.json\"))[\"result\"])'); \
test \"\$r\" = done || { echo \"result: \$r\"; $record; exit 1; }"
  SHOW=6
fi

stage "Result"
if [ "$failed" != 0 ]; then
  say "FAILED: $failed check(s). What the machine logged last:"
  $SSH "journalctl -u kiboto -u kiboto-door -n 40 --no-pager | cut -c1-240" | hide || true
  exit 1
fi
say "Kiboto OS installs and runs from $IMAGE"
