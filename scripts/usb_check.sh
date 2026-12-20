#!/bin/sh
# Read cached kernel information only. Safe in the installer's BusyBox shell and a live Linux.
# The optional root lets tests supply a synthetic sysfs and procfs.
set -u
lang=${1:-en}
root=${KB_CHECK_ROOT:-}
say() {
  case "$lang" in
    de) line=$2 ;; es) line=$3 ;; fr) line=$4 ;; zh) line=$5 ;; *) line=$1 ;;
  esac
  printf '%s\n' "$line"
}
read_one() { if [ -r "$1" ]; then cat "$1" 2>/dev/null || echo '?'; else echo '?'; fi; }
review=0
warn() { review=1; printf '! '; say "$@"; }

say "Kiboto OS hardware check. No disks are changed." "Kiboto OS Hardwarecheck. Keine Laufwerke werden geändert." \
  "Comprobación de Kiboto OS. No se modifican los discos." "Vérification de Kiboto OS. Aucun disque ne sera modifié." "Kiboto OS 硬件检查。不会更改磁盘。"
arch=$(uname -m)
memory=$(awk '/^MemTotal:/ {print int($2/1024)}' "$root/proc/meminfo" 2>/dev/null)
if [ -d "$root/sys/firmware/efi" ]; then firmware=UEFI; else firmware=BIOS; fi
printf '%s | %s MiB | %s\n' "$arch" "${memory:-?}" "$firmware"
case "$arch" in
  x86_64|amd64) ;;
  *) warn "Use a 64-bit Intel or AMD PC." "Ein 64-Bit-PC mit Intel oder AMD ist nötig." \
       "Usa un PC Intel o AMD de 64 bits." "Utilisez un PC Intel ou AMD 64 bits." "请使用 64 位 Intel 或 AMD 电脑。" ;;
esac
# MemTotal excludes memory reserved by firmware and the kernel. Flag borderline readings for review.
if [ "${memory:-0}" -lt 3814 ]; then
  warn "Check that at least 4 GB of RAM is installed." "Bitte mindestens 4 GB RAM prüfen." \
    "Verifica que haya al menos 4 GB de RAM." "Vérifiez que la mémoire atteint 4 Go." "请确认已安装至少 4 GB 内存。"
fi

disks=0
for d in "$root"/sys/block/*; do
  [ -d "$d" ] || continue
  name=${d##*/}
  case "$name" in
    mmcblk*boot*|mmcblk*rpmb*) continue ;;
    sd*|nvme*|vd*|xvd*|mmcblk*) ;;
    *) continue ;;
  esac
  case "$(readlink -f "$d")" in */usb[0-9]*/*) continue ;; esac
  [ "$(read_one "$d/removable")" = 0 ] && [ "$(read_one "$d/ro")" = 0 ] || continue
  sectors=$(read_one "$d/size")
  case "$sectors" in ''|*[!0-9]*) continue ;; esac
  # sysfs counts 512-byte sectors, including on a disk with 4096-byte logical blocks.
  [ "$sectors" -ge 125000000 ] || continue
  disks=$((disks + 1))
done
if [ "$disks" = 0 ]; then
  warn "No fixed disk of 64 GB or more seen. Check again at disk selection." \
    "Kein festes Laufwerk ab 64 GB erkannt. Bei der Laufwerkswahl erneut prüfen." \
    "No se ve un disco fijo de 64 GB o más. Comprueba de nuevo al elegir disco." \
    "Aucun disque fixe de 64 Go ou plus détecté. Revérifiez au choix du disque." "未发现至少 64 GB 的固定磁盘。请在选择磁盘时再次检查。"
else
  printf '≥64 GB × %s\n' "$disks"
fi

wired=0
for n in "$root"/sys/class/net/*; do
  [ -e "$n/device" ] && [ ! -d "$n/wireless" ] && [ ! -e "$n/phy80211" ] || continue
  [ "$(read_one "$n/type")" = 1 ] || continue
  wired=$((wired + 1))
  printf '%s | %s\n' "${n##*/}" "$(read_one "$n/operstate")"
done
if [ "$wired" = 0 ]; then
  warn "No wired port seen. Check the Ethernet driver." "Kein LAN-Port erkannt. Ethernet-Treiber prüfen." \
    "No se ve un puerto de red. Comprueba el controlador Ethernet." "Aucun port filaire détecté. Vérifiez le pilote Ethernet." "未发现有线端口。请检查以太网驱动程序。"
fi
exit "$review"
