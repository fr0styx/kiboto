#!/bin/sh
# Runs automated KVM qualification drills for Kiboto OS on a Debian 13 OVMF UEFI virtual machine:
#
#   sh scripts/os_kvm_drills.sh [--mode hotswap|sysdisk|all] [--fs btrfs|zfs] [--dry-run] <image>@sha256:<digest>
#
# Modes:
#   hotswap  Virtio-SCSI hot-swap drill: 2-disk mirror (Btrfs RAID1 default, or ZFS with --fs zfs),
#            safe detach (/sys/block/<dev>/device/delete + QEMU monitor device_del / drive_del),
#            hot-insert fresh replacement disk (QEMU monitor drive_add / device_add +
#            /sys/class/scsi_host/host*/scan), mirror rebuild, and checksum verification.
#   sysdisk  System-disk qualification drills on real OVMF UEFI + Btrfs @rootfs/@docker:
#            - Q135: 2-disk Btrfs system-disk mirror (system_disk_pair / system_disk_start) +
#                    initramfs degraded boot hook (kiboto-one-disk) + degraded single-disk mount.
#            - Q136: OS move sizing & preflight (system_disk_measure / system_disk_home) +
#                    real UEFI BootNext fallback guard (efibootmgr) preserving BootOrder.
#            - Q137: Factory reset rollback (kiboto-reset.service / system_reset) restoring
#                    original settings on simulated failed boot health check.
#   all      Runs both hotswap and sysdisk drills in a single VM boot (default).
#
# Environment variables:
#   KB_DRILL_DIR       Work directory (default: mktemp -d, removed on exit)
#   KB_DRILL_PORT      Loopback SSH port for the VM (default: 2235)
#   KB_DRILL_CPUS      vCPU count (default: 4)
#   KB_DRILL_MEM       RAM in MiB (default: 4096)
#   KB_DRILL_PREPARED  Optional cached prepared Debian 13 qcow2 disk
#   KB_DRILL_BASE      Optional pre-downloaded Debian 13 cloud qcow2 disk
#   KB_DRILL_FS        Mirror filesystem for hotswap drill: btrfs (default) or zfs
#   KB_DRILL_KEEP=1    Keep the VM running on success for inspection
#   HEALTH_SIGNAL=off  Ensure the test VM never sends the anonymous weekly report
set -eu

MODE=all
FS=${KB_DRILL_FS:-btrfs}
DRY_RUN=0
IMAGE=""

usage() {
  echo "usage: os_kvm_drills.sh [--mode hotswap|sysdisk|all] [--fs btrfs|zfs] [--dry-run] <image>@sha256:<digest>" >&2
  exit 2
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --mode)
      [ "$#" -ge 2 ] || usage
      MODE=$2
      shift 2
      ;;
    --mode=*)
      MODE=${1#--mode=}
      shift
      ;;
    --fs)
      [ "$#" -ge 2 ] || usage
      FS=$2
      shift 2
      ;;
    --fs=*)
      FS=${1#--fs=}
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h | --help)
      usage
      ;;
    -*)
      echo "unknown option: $1" >&2
      usage
      ;;
    *)
      [ -z "$IMAGE" ] || usage
      IMAGE=$1
      shift
      ;;
  esac
done

case "$MODE" in
  hotswap | sysdisk | all) ;;
  *) echo "invalid --mode: $MODE (expected hotswap, sysdisk, or all)" >&2; exit 2 ;;
esac
case "$FS" in
  btrfs | zfs) ;;
  *) echo "invalid --fs: $FS (expected btrfs or zfs)" >&2; exit 2 ;;
esac
case "$IMAGE" in
  *@sha256:[0-9a-f]*) ;;
  *) usage ;;
esac

HERE=$(cd "$(dirname "$0")/.." && pwd)
PORT=${KB_DRILL_PORT:-2235}
SEED_PORT=$((PORT + 5000))
CPUS=${KB_DRILL_CPUS:-4}
MEM=${KB_DRILL_MEM:-4096}
NAME=kb-os-drills-$PORT
DEBIAN=https://cloud.debian.org/images/cloud/trixie/latest
DEBIAN_IMAGE=debian-13-generic-amd64.qcow2

build_qemu_drives() {
  drives="-device virtio-scsi-pci,id=scsi0"
  if [ "$MODE" = hotswap ] || [ "$MODE" = all ]; then
    drives="$drives -drive file=/vm/hs0.raw,if=none,id=drive_hs0,format=raw,cache=unsafe -device scsi-hd,drive=drive_hs0,bus=scsi0.0,id=hs0,serial=KBHS0"
    drives="$drives -drive file=/vm/hs1.raw,if=none,id=drive_hs1,format=raw,cache=unsafe -device scsi-hd,drive=drive_hs1,bus=scsi0.0,id=hs1,serial=KBHS1"
  fi
  if [ "$MODE" = sysdisk ] || [ "$MODE" = all ]; then
    drives="$drives -drive file=/vm/sysm0.raw,if=none,id=drive_sysm0,format=raw,cache=unsafe -device scsi-hd,drive=drive_sysm0,bus=scsi0.0,id=sysm0,serial=KBSYSM0"
    drives="$drives -drive file=/vm/sysm1.raw,if=none,id=drive_sysm1,format=raw,cache=unsafe -device scsi-hd,drive=drive_sysm1,bus=scsi0.0,id=sysm1,serial=KBSYSM1"
  fi
  printf '%s' "$drives"
}

SCSI_DRIVES=$(build_qemu_drives)
QEMU_CMD="qemu-system-x86_64 -enable-kvm -machine q35 -cpu host -smp $CPUS -m $MEM -display none -serial file:/vm/console.log -monitor unix:/vm/monitor.sock,server,nowait -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd -drive if=pflash,format=raw,file=/vm/vars.fd -drive file=/vm/os.qcow2,if=none,id=os,format=qcow2,cache=unsafe -device virtio-blk-pci,drive=os,serial=KBDRILLOS,bootindex=0 -netdev user,id=n0,hostfwd=tcp:127.0.0.1:$PORT-:22 -device virtio-net-pci,netdev=n0,addr=0x9 -smbios type=1,serial=ds=nocloud;s=http://10.0.2.2:$SEED_PORT/ -device virtio-rng-pci $SCSI_DRIVES"

if [ "$DRY_RUN" = 1 ]; then
  printf 'dry-run: mode=%s fs=%s image=%s port=%s\n' "$MODE" "$FS" "$IMAGE" "$PORT"
  printf 'qemu: %s\n' "$QEMU_CMD"
  if [ "$MODE" = hotswap ] || [ "$MODE" = all ]; then
    printf 'stage: hotswap (virtio-scsi %s mirror, /sys/block/<dev>/device/delete, device_del, device_add, /sys/class/scsi_host/host*/scan, rebuild)\n' "$FS"
  fi
  if [ "$MODE" = sysdisk ] || [ "$MODE" = all ]; then
    printf 'stage: Q135 (system_disk_pair 2-disk Btrfs mirror + kiboto-one-disk initramfs degraded boot hook)\n'
    printf 'stage: Q136 (system_disk_measure sizing + system_disk_home preflight + UEFI BootNext fallback guard)\n'
    printf 'stage: Q137 (kiboto-reset.service / system_reset factory reset rollback on simulated failed boot)\n'
  fi
  exit 0
fi

made=""
if [ -n "${KB_DRILL_DIR:-}" ]; then
  WORK=$KB_DRILL_DIR
  mkdir -p "$WORK"
else
  WORK=$(mktemp -d)
  made=1
fi
KEY=$WORK/id_ed25519
SSH_CTL=/tmp/kb-os-drills-ssh-$PORT.sock
SSH="ssh -i $KEY -p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5 -o ServerAliveInterval=15 -o ControlMaster=auto -o ControlPath=$SSH_CTL -o ControlPersist=120 root@127.0.0.1"
ssh_close() { ssh -O exit -o ControlPath="$SSH_CTL" root@127.0.0.1 >/dev/null 2>&1 || true; }
failed=0

say() { printf '%s\n' "$*"; }
stage() { printf '\n== %s (%s s)\n' "$*" "$(( $(date +%s) - T0 ))"; }
hide() { sed 's/[A-Z0-9]\{4\}-[A-Z0-9]\{4\}-[A-Z0-9]\{4\}/(code not shown)/g'; }

end() {
  rc=$?
  ssh_close
  if [ "${KB_DRILL_KEEP:-0}" = 1 ] && [ "$rc" = 0 ]; then
    say "left running: $SSH"
  else
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    if [ -n "$made" ]; then
      docker run --rm -v "$WORK":/vm --entrypoint sh "$IMAGE" -c 'rm -rf /vm/* /vm/.[!.]*' >/dev/null 2>&1 || true
      rmdir "$WORK" 2>/dev/null || true
    fi
  fi
  exit "$rc"
}
trap end EXIT
T0=$(date +%s)

[ -e /dev/kvm ] || { say "This runner has no /dev/kvm: KVM drills cannot start here."; exit 1; }

check() {
  what=$1
  shift
  if out=$($SSH "$@" 2>&1); then
    say "  ok      $what"
  else
    failed=$((failed + 1))
    say "  FAILED  $what"
    printf '%s\n' "$out" | hide | tail -10 | sed 's/^/            /'
  fi
}

hmp() {
  docker exec "$NAME" python3 -c '
import os, socket, sys, time

PROMPT = b"(qemu) "
sock_path = os.environ.get("KB_HMP_SOCK", "/vm/monitor.sock")
s = socket.socket(socket.AF_UNIX)
s.connect(sock_path)
s.settimeout(0.5)

def drain(timeout=10.0):
    buf = b""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            chunk = s.recv(4096)
        except TimeoutError:
            if PROMPT in buf:
                break
            continue
        if not chunk:
            break
        buf += chunk
        if buf.rstrip().endswith(b"(qemu)") or PROMPT in buf:
            break
    return buf.decode(errors="replace")

drain(5.0)
rc = 0
for cmd in sys.argv[1:]:
    s.sendall((cmd + "\n").encode())
    out = drain(15.0)
    cleaned = out.replace("\r", "").strip()
    if cleaned:
        print(cleaned)
    if "Error:" in cleaned:
        rc = 1
s.close()
sys.exit(rc)
' "$@"
}

hmp_check() {
  what=$1
  shift
  if out=$(hmp "$@" 2>&1); then
    say "  ok      $what"
  else
    failed=$((failed + 1))
    say "  FAILED  $what"
    printf '%s\n' "$out" | hide | tail -10 | sed 's/^/            /'
  fi
}

stage "Preparing Debian 13 OVMF UEFI image"
if [ -n "${KB_DRILL_PREPARED:-}" ] && [ -f "$KB_DRILL_PREPARED" ]; then
  BASE=$KB_DRILL_PREPARED
  say "using prepared disk $(basename "$BASE")"
elif [ -n "${KB_DRILL_BASE:-}" ] && [ -f "$KB_DRILL_BASE" ]; then
  BASE=$KB_DRILL_BASE
  say "using base disk $BASE"
else
  BASE=$WORK/$DEBIAN_IMAGE
  curl -fsSL --retry 5 --retry-delay 10 -o "$WORK/SHA512SUMS" "$DEBIAN/SHA512SUMS"
  want=$(grep " $DEBIAN_IMAGE\$" "$WORK/SHA512SUMS" | cut -d' ' -f1)
  [ -n "$want" ] || { say "Debian SHA512SUMS does not list $DEBIAN_IMAGE"; exit 1; }
  if [ ! -f "$BASE" ] || [ "$(sha512sum "$BASE" | cut -d' ' -f1)" != "$want" ]; then
    curl -fsSL --retry 5 --retry-delay 10 -o "$BASE" "$DEBIAN/$DEBIAN_IMAGE"
  fi
  [ "$(sha512sum "$BASE" | cut -d' ' -f1)" = "$want" ] || { say "Debian image checksum mismatch"; exit 1; }
  say "$DEBIAN_IMAGE matches Debian checksum"
fi

rm -f "$KEY" "$KEY.pub"
ssh-keygen -q -t ed25519 -N "" -C kb-os-drills -f "$KEY"
mkdir -p "$WORK/seed"
printf 'instance-id: kb-os-drills-%s\nlocal-hostname: kiboto-drills\n' "$(date +%s)" > "$WORK/seed/meta-data"
: > "$WORK/seed/vendor-data"
cat > "$WORK/seed/user-data" <<UD
#cloud-config
hostname: kiboto-drills
disable_root: false
ssh_pwauth: false
users:
  - name: root
    ssh_authorized_keys:
      - $(cat "$KEY.pub")
growpart: {mode: auto, devices: ['/']}
UD

if [ "$MODE" = hotswap ] || [ "$MODE" = all ]; then
  truncate -s 2G "$WORK/hs0.raw" "$WORK/hs1.raw" "$WORK/hs2.raw"
fi
if [ "$MODE" = sysdisk ] || [ "$MODE" = all ]; then
  truncate -s 2G "$WORK/sysm0.raw" "$WORK/sysm1.raw"
fi

stage "Booting OVMF UEFI KVM guest with virtio-scsi controller"
docker pull -q "$IMAGE" >/dev/null
docker rm -f "$NAME" >/dev/null 2>&1 || true
# shellcheck disable=SC2086
docker run -d --name "$NAME" --no-healthcheck --network host --device /dev/kvm \
  -v "$WORK":/vm -v "$BASE":/base.qcow2:ro --entrypoint sh "$IMAGE" -c "
    cd /vm/seed && python3 -m http.server $SEED_PORT --bind 127.0.0.1 >/vm/seed.log 2>&1 &
    rm -f /vm/os.qcow2 && qemu-img create -q -f qcow2 -F qcow2 -b /base.qcow2 /vm/os.qcow2 24G
    cp /usr/share/OVMF/OVMF_VARS_4M.fd /vm/vars.fd
    exec qemu-system-x86_64 -enable-kvm -machine q35 -cpu host -smp $CPUS -m $MEM -display none \
      -serial file:/vm/console.log -monitor unix:/vm/monitor.sock,server,nowait \
      -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
      -drive if=pflash,format=raw,file=/vm/vars.fd \
      -drive file=/vm/os.qcow2,if=none,id=os,format=qcow2,cache=unsafe -device virtio-blk-pci,drive=os,serial=KBDRILLOS,bootindex=0 \
      -netdev user,id=n0,hostfwd=tcp:127.0.0.1:$PORT-:22 -device virtio-net-pci,netdev=n0,addr=0x9 \
      -smbios 'type=1,serial=ds=nocloud;s=http://10.0.2.2:$SEED_PORT/' -device virtio-rng-pci $SCSI_DRIVES" >/dev/null

i=0
until $SSH true 2>/dev/null; do
  i=$((i + 1))
  if [ "$i" -gt 180 ]; then
    say "no SSH after 6 minutes. Console tail:"
    docker exec "$NAME" tail -c 1500 /vm/console.log 2>/dev/null | tr -d '\033' | tail -15
    exit 1
  fi
  docker inspect "$NAME" --format '{{.State.Running}}' 2>/dev/null | grep -q true || { say "VM exited early:"; docker logs "$NAME" 2>&1 | tail -10; exit 1; }
  sleep 2
done
say "up: Debian $($SSH 'cat /etc/debian_version; uname -r' | tr '\n' ' ')"

stage "Installing Kiboto OS in drill VM"
$SSH "sh -s" <<'WAIT_APT'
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
echo "Timed out waiting for apt timers" >&2
exit 1
WAIT_APT

$SSH "cat > /root/install.sh" < "$HERE/packaging/install.sh"
if [ "${HEALTH_SIGNAL:-off}" = off ]; then
  $SSH "mkdir -p /etc/kiboto && printf 'HEALTH_SIGNAL=off\n' >> /etc/kiboto/kiboto.env"
fi
rc=0
$SSH "sh /root/install.sh --image '$IMAGE' --unsigned > /root/install.log 2>&1" || rc=$?
$SSH "tail -20 /root/install.log" | hide
if [ "$rc" != 0 ]; then
  say "FAILED: install.sh exited with $rc"
  exit 1
fi
check "Kiboto and kiboto-door are healthy" "systemctl is-active -q kiboto kiboto-door && curl -fs -m 10 http://127.0.0.1:8082/api/health | grep -q '\"status\": *\"ok\"'"
check "OVMF UEFI firmware interface is active" "test -d /sys/firmware/efi"

if [ "$MODE" = sysdisk ] || [ "$MODE" = all ]; then
  $SSH "command -v efibootmgr >/dev/null 2>&1 || { DEBIAN_FRONTEND=noninteractive apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends efibootmgr >/dev/null; }"
fi

run_hotswap_drill() {
  stage "Hot-swap KVM drill (virtio-scsi + $FS mirror + device_del / device_add + rescan)"
  check "virtio-scsi drives KBHS0 and KBHS1 detected" '
    d0=$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBHS0\" {print \$1; exit}")
    d1=$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBHS1\" {print \$1; exit}")
    test -n "$d0" && test -n "$d1" && test -e "/sys/block/$d0/device/delete" && test -e "/sys/block/$d1/device/delete"
  '

  if [ "$FS" = zfs ]; then
    stage "Adding ZFS for hot-swap mirror drill"
    $SSH "cd /opt/kiboto/current && sudo -u kiboto env DATA_DIR=/var/lib/kiboto ./venv/bin/python -c 'from backend import door; print(door.call(\"packages.zfs\", timeout=60))'" || true
    w=0
    while $SSH "systemctl is-active -q kiboto-zfs-add" 2>/dev/null; do
      w=$((w + 1)); [ "$w" -gt 300 ] && break; sleep 5
    done
    check "create 2-disk ZFS mirror on KBHS0 + KBHS1 and write payload" '
      set -eu
      modprobe zfs
      d0=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBHS0\" {print \$1; exit}")
      d1=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBHS1\" {print \$1; exit}")
      zpool create -f -m /mnt/kb-hotswap kb-hotswap mirror "$d0" "$d1"
      dd if=/dev/urandom of=/mnt/kb-hotswap/payload.bin bs=1M count=4 status=none
      sha256sum /mnt/kb-hotswap/payload.bin > /tmp/kb-hotswap.sha256
      sync
    '
    check "zpool offline KBHS1 and kernel SCSI safe detach (/sys/block/<dev>/device/delete)" '
      set -eu
      k1=$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBHS1\" {print \$1; exit}")
      test -n "$k1"
      printf "%s\n" "$k1" > /tmp/kb-hs1-old
      zpool offline kb-hotswap "/dev/$k1"
      blockdev --flushbufs "/dev/$k1" || true
      echo 1 > "/sys/block/$k1/device/delete"
    '
  else
    check "create 2-disk Btrfs RAID1 mirror on KBHS0 + KBHS1 and write payload" '
      set -eu
      d0=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBHS0\" {print \$1; exit}")
      d1=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBHS1\" {print \$1; exit}")
      mkfs.btrfs -q -f -d raid1 -m raid1 -L kb-hotswap "$d0" "$d1"
      mkdir -p /mnt/kb-hotswap
      mount "$d0" /mnt/kb-hotswap
      dd if=/dev/urandom of=/mnt/kb-hotswap/payload.bin bs=1M count=4 status=none
      sha256sum /mnt/kb-hotswap/payload.bin > /tmp/kb-hotswap.sha256
      btrfs filesystem sync /mnt/kb-hotswap
      sync
    '
    check "kernel SCSI safe detach of KBHS1 (/sys/block/<dev>/device/delete)" '
      set -eu
      k1=$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBHS1\" {print \$1; exit}")
      test -n "$k1"
      blockdev --flushbufs "/dev/$k1" || true
      echo 1 > "/sys/block/$k1/device/delete"
    '
  fi

  hmp_check "monitor: device_del hs1" "device_del hs1"
  hmp "drive_del drive_hs1" >/dev/null 2>&1 || true
  sleep 2

  check "KBHS1 removed cleanly and degraded mirror payload still verifies" '
    set -eu
    ! lsblk -ndo SERIAL | grep -qx KBHS1
    sha256sum -c /tmp/kb-hotswap.sha256 >/dev/null
  '

  hmp_check "monitor: drive_add drive_hs2 + device_add scsi-hd hs2 (serial=KBHS2)" \
    "drive_add 0 if=none,id=drive_hs2,file=/vm/hs2.raw,format=raw,cache=unsafe" \
    "device_add scsi-hd,drive=drive_hs2,bus=scsi0.0,id=hs2,serial=KBHS2"
  sleep 2

  check "SCSI host rescan detects hot-inserted drive KBHS2" '
    set -eu
    for h in /sys/class/scsi_host/host*/scan; do
      echo "- - -" > "$h" 2>/dev/null || true
    done
    udevadm settle --timeout=15
    lsblk -ndo SERIAL | grep -qx KBHS2
  '

  if [ "$FS" = zfs ]; then
    check "rebuild ZFS mirror onto KBHS2 and verify ONLINE + payload checksum" '
      set -eu
      old=$(cat /tmp/kb-hs1-old)
      d2=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBHS2\" {print \$1; exit}")
      zpool replace -f kb-hotswap "/dev/$old" "$d2"
      for _i in $(seq 1 60); do
        zpool status kb-hotswap | grep -q "resilvered" && break
        sleep 1
      done
      zpool status -x kb-hotswap | grep -q "is healthy"
      sha256sum -c /tmp/kb-hotswap.sha256 >/dev/null
      zpool export kb-hotswap
    '
  else
    check "rebuild Btrfs RAID1 mirror onto KBHS2 and verify scrub + payload checksum" '
      set -eu
      d0=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBHS0\" {print \$1; exit}")
      d2=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBHS2\" {print \$1; exit}")
      umount /mnt/kb-hotswap
      mount -o degraded "$d0" /mnt/kb-hotswap
      btrfs device add -f "$d2" /mnt/kb-hotswap
      btrfs device remove missing /mnt/kb-hotswap
      btrfs balance start -dconvert=raid1 -mconvert=raid1 /mnt/kb-hotswap >/dev/null
      btrfs scrub start -B /mnt/kb-hotswap >/dev/null
      ! btrfs filesystem show /mnt/kb-hotswap | grep -qi missing
      sha256sum -c /tmp/kb-hotswap.sha256 >/dev/null
      umount /mnt/kb-hotswap
    '
  fi
}

run_sysdisk_drills() {
  stage "Q135: 2-disk Btrfs system-disk mirror + kiboto-one-disk degraded boot hook"
  check "Q135 setup: partition KBSYSM0 + KBSYSM1 with GPT ESP + Btrfs RAID1 @rootfs/@docker" '
    set -eu
    d0=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBSYSM0\" {print \$1; exit}")
    d1=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBSYSM1\" {print \$1; exit}")
    test -b "$d0" && test -b "$d1"
    for d in "$d0" "$d1"; do
      sgdisk --zap-all "$d" >/dev/null
      sgdisk -n 1:2048:+64M -t 1:ef00 -n 2:0:0 -t 2:8300 "$d" >/dev/null
      partprobe "$d"
    done
    udevadm settle --timeout=15
    mkfs.vfat -F 32 "${d0}1" >/dev/null
    mkfs.vfat -F 32 "${d1}1" >/dev/null
    mkfs.btrfs -q -f -d raid1 -m raid1 -L kb-sysmirror "${d0}2" "${d1}2"
    mkdir -p /mnt/kb-q135
    mount "${d0}2" /mnt/kb-q135
    btrfs subvolume create /mnt/kb-q135/@rootfs >/dev/null
    btrfs subvolume create /mnt/kb-q135/@docker >/dev/null
    btrfs subvolume snapshot -r /mnt/kb-q135/@rootfs /mnt/kb-q135/@kiboto-pre-20260101 >/dev/null
    btrfs subvolume create /mnt/kb-q135/.kiboto-move >/dev/null
    mkdir -p /mnt/kb-q135/@rootfs/etc /mnt/kb-q135/@docker/data
    printf "q135-degraded-ok\n" > /mnt/kb-q135/@rootfs/etc/kiboto-q135-sentinel
    dd if=/dev/zero of=/mnt/kb-q135/@docker/data/blob bs=1M count=2 status=none
    btrfs filesystem sync /mnt/kb-q135
    umount /mnt/kb-q135
  '

  check "Q135 hook: system_disk_start.put_in_place embeds kiboto-one-disk into initramfs" '
    set -eu
    cd /opt/kiboto/current
    DATA_DIR=/var/lib/kiboto ./venv/bin/python -c "
from backend.services import system_disk_start as s
s.put_in_place(set(), \"/opt/kiboto\", \"/var/lib/kiboto\")
"
    test -x /etc/initramfs-tools/scripts/local-premount/kiboto-one-disk
    sh -n /etc/initramfs-tools/scripts/local-premount/kiboto-one-disk
    test "$(/etc/initramfs-tools/scripts/local-premount/kiboto-one-disk prereqs)" = btrfs
    lsinitramfs "/boot/initrd.img-$(uname -r)" | grep -q "scripts/local-premount/kiboto-one-disk"
  '

  check "Q135 degraded mount: detach KBSYSM1, verify degraded @rootfs boot mount + superblock generation" '
    set -eu
    k1=$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBSYSM1\" {print \$1; exit}")
    d0=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBSYSM0\" {print \$1; exit}")
    echo 1 > "/sys/block/$k1/device/delete"
    udevadm settle --timeout=15
    ! lsblk -ndo SERIAL | grep -qx KBSYSM1
    gen=$(btrfs inspect-internal dump-super "${d0}2" | awk "\$1 == \"generation\" {print \$2; exit}")
    test "${gen:-0}" -gt 0
    mkdir -p /mnt/kb-q135-deg
    mount -o degraded,subvol=@rootfs "${d0}2" /mnt/kb-q135-deg
    grep -qx "q135-degraded-ok" /mnt/kb-q135-deg/etc/kiboto-q135-sentinel
    umount /mnt/kb-q135-deg
  '

  hmp_check "monitor: device_del sysm1" "device_del sysm1"
  hmp "drive_del drive_sysm1" >/dev/null 2>&1 || true

  check "Q135 cleanup: system_disk_start.take_out removes kiboto-one-disk cleanly" '
    set -eu
    cd /opt/kiboto/current
    DATA_DIR=/var/lib/kiboto ./venv/bin/python -c "
from backend.services import system_disk_start as s
s.take_out(keep_helper=False)
"
    test ! -e /etc/initramfs-tools/scripts/local-premount/kiboto-one-disk
  '

  stage "Q136: OS move sizing, preflight subvolume filtering, and UEFI BootNext fallback guard"
  check "Q136 sizing & preflight: system_disk_measure + system_disk_home exclude snapshots and measure @rootfs+@docker" '
    set -eu
    d0=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBSYSM0\" {print \$1; exit}")
    mkdir -p /mnt/kb-q136-top
    mount -o ro,degraded,subvolid=5 "${d0}2" /mnt/kb-q136-top
    trap "umount /mnt/kb-q136-top 2>/dev/null || true" EXIT
    cd /opt/kiboto/current
    DATA_DIR=/var/lib/kiboto ./venv/bin/python -c "
import subprocess
from backend.services import system_disk_home, system_disk_measure
listing = subprocess.check_output([\"btrfs\", \"subvolume\", \"list\", \"/mnt/kb-q136-top\"], text=True)
roots = system_disk_measure._roots(listing)
assert roots == [\"@docker\", \"@rootfs\"], f\"unexpected roots: {roots}\"
move_subs = system_disk_home.subvolumes(listing)
assert sorted(move_subs) == [\"@docker\", \"@rootfs\"], move_subs
assert not any(s.startswith(\"@kiboto-pre-\") or s == \".kiboto-move\" for s in move_subs)
size_bytes = system_disk_measure._size(\"/mnt/kb-q136-top\")
assert size_bytes > 0, f\"expected positive size, got {size_bytes}\"
assert \"ExecStop=\" in system_disk_home.LAST_TEXT and \"system_disk_home last\" in system_disk_home.LAST_TEXT
print(f\"Q136 measured {size_bytes} bytes across {roots}\")
"
  '

  check "Q136 UEFI BootNext fallback guard: efibootmgr sets BootNext while keeping original BootOrder intact" '
    set -eu
    d0=/dev/$(lsblk -ndo NAME,SERIAL | awk "\$2 == \"KBSYSM0\" {print \$1; exit}")
    before_order=$(efibootmgr | sed -n "s/^BootOrder: //p" | head -1)
    efibootmgr --quiet --create-only --disk "$d0" --part 1 --label "Kiboto Q136 Drill" --loader "\\EFI\\debian\\grubx64.efi"
    new_num=$(efibootmgr | awk "/Kiboto Q136 Drill/ {sub(/^Boot/,\"\",\$1); sub(/\\*$/,\"\",\$1); print \$1; exit}")
    test -n "$new_num"
    trap "efibootmgr --quiet --delete-bootnext 2>/dev/null || true; efibootmgr --quiet -b \"$new_num\" -B 2>/dev/null || true" EXIT
    efibootmgr --quiet --bootnext "$new_num"
    efibootmgr | grep -q "^BootNext: $new_num"
    after_order=$(efibootmgr | sed -n "s/^BootOrder: //p" | head -1)
    test "$before_order" = "$after_order"
  '

  stage "Q137: Factory reset rollback (kiboto-reset.service / system_reset)"
  $SSH "cat > /tmp/kb-drill-q137.py" <<'Q137_PY'
import json
import os
import shutil
import tempfile
import time

from backend.services import system_reset as sr

assert sr.UNIT == "kiboto-reset.service"
assert "/opt/kiboto/current/venv/bin/python -m backend.services.system_reset start" in sr.UNIT_TEXT

tmp = tempfile.mkdtemp(prefix="kb-drill-q137-")
try:
    data = os.path.join(tmp, "data")
    etc = os.path.join(tmp, "etc")
    door = os.path.join(tmp, "door")
    unit = os.path.join(tmp, sr.UNIT)
    os.makedirs(data)
    os.makedirs(etc)
    os.makedirs(door)

    settings_path = os.path.join(data, "settings.json")
    with open(settings_path, "w", encoding="utf-8") as f:
        json.dump({"site": "q137-original", "keep": True}, f)
    with open(os.path.join(etc, "managed"), "w", encoding="utf-8") as f:
        f.write("1\n")

    at = sr.Places(
        data=data,
        aside=os.path.join(tmp, "aside"),
        before=os.path.join(tmp, "before"),
        etc=etc,
        door=door,
        state=os.path.join(etc, "system-reset.json"),
        unit=unit,
        mounts="/proc/self/mountinfo",
        hold=os.path.join(etc, "system-reset-half"),
        holds=(),
        exports=os.path.join(tmp, "exports"),
        docker=os.path.join(tmp, "docker"),
        others_go=(),
        others_closed=(),
    )

    def stub_run(cmd, timeout=60):
        if cmd[:2] == ["systemctl", "is-active"]:
            return 3, "\n".join(["inactive"] * len(cmd[2:])) + "\n"
        return 0, ""

    now = int(time.time())
    stamp = time.strftime("%Y-%m-%d-%H%M%S", time.gmtime(now))
    mine = sr.Places(**{**at.__dict__, "aside": f"{at.aside}/{stamp}", "before": f"{at.before}/{stamp}"})
    found = sr.plan(mine)
    seen = sr._mark(found, [], mine)
    doc = {
        "phase": "asked",
        "at": now,
        "seen": seen,
        "containers": [],
        "listed": sr._there_now(at),
        "next": 1,
    }
    sr._save(doc, at)

    # First boot into reset: asked -> moving -> trying
    phase1 = sr.start(at=at, run=stub_run)
    assert phase1 == "trying", f"expected trying, got {phase1}"
    assert not os.path.exists(settings_path), "settings.json should have been moved aside during trying"
    assert not os.path.exists(at.hold), "hold file must clear once trying phase begins"

    # Simulate failed health check on boot -> reboot into kiboto-reset.service -> rollback
    cur = sr.state(at)
    sr._save({**cur, "unwell": True}, at)
    phase2 = sr.start(at=at, run=stub_run)
    assert phase2 == "back", f"expected back, got {phase2}"
    assert not os.path.exists(at.hold), "hold file must be gone after rollback"
    with open(settings_path, encoding="utf-8") as f:
        restored = json.load(f)
    assert restored == {"site": "q137-original", "keep": True}, f"unexpected restored settings: {restored}"
    print("Q137 rollback verified: asked -> trying -> unwell -> back (settings restored intact)")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
Q137_PY
  check "Q137 rollback: simulated failed boot health check restores original settings and clears hold" \
    "cd /opt/kiboto/current && PYTHONPATH=/opt/kiboto/current DATA_DIR=/var/lib/kiboto ./venv/bin/python /tmp/kb-drill-q137.py && rm -f /tmp/kb-drill-q137.py"
}

if [ "$MODE" = hotswap ] || [ "$MODE" = all ]; then
  run_hotswap_drill
fi
if [ "$MODE" = sysdisk ] || [ "$MODE" = all ]; then
  run_sysdisk_drills
fi

stage "Result"
if [ "$failed" != 0 ]; then
  say "FAILED: $failed drill check(s) failed (mode=$MODE, fs=$FS)"
  $SSH "journalctl -u kiboto -u kiboto-door -n 25 --no-pager | cut -c1-220" | hide || true
  exit 1
fi
say "All KVM drills passed (mode=$MODE, fs=$FS, image=$IMAGE)"
