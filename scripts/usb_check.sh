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
# Only the local detail view shows the end of a serial, from udev's cache.
identify() {
  model=$(read_one "$d/device/model" | tr -cd '[:print:]' | cut -c1-48)
  id=$(read_one "$d/dev")
  tail4='----'
  case "$id" in
    ''|*[!0-9:]*) ;;
    *)
      cache="$root/run/udev/data/b$id"
      if [ -r "$cache" ]; then
        suffix=$(awk -F= '$1 == "E:ID_SERIAL_SHORT" && length($2) > 4 {print substr($2, length($2)-3); exit}' "$cache")
        case "$suffix" in ''|*[!a-zA-Z0-9]*) ;; *) tail4=$suffix ;; esac
      fi ;;
  esac
  printf '/dev/%s | %s GB | %s | …%s\n' "$name" "$((sectors * 512 / 1000000000))" "$model" "$tail4"
}

network_help() {
  if [ "$(read_one "$n/carrier")" = 0 ]; then
    say "No link. Check the cable and switch port." "Keine Verbindung. Kabel und Switch-Port prüfen." \
      "Sin enlace. Comprueba el cable y el puerto del switch." "Pas de liaison. Vérifiez le câble et le port du commutateur." "无连接。请检查网线和交换机端口。"
  elif ! command -v ip >/dev/null 2>&1; then
    say "Address unknown." "Adresse unbekannt." "Dirección desconocida." "Adresse inconnue." "地址未知。"
  elif ! ip -4 addr show dev "${n##*/}" 2>/dev/null | grep -q 'inet .*scope global'; then
    say "No IPv4 address yet. Check DHCP on the router." "Noch kein IPv4. DHCP am Router prüfen." \
      "Aún sin IPv4. Comprueba el DHCP del router." "Pas encore d’adresse IPv4. Vérifiez le DHCP du routeur." "尚无 IPv4 地址。请检查路由器的 DHCP。"
  elif ! ip -4 route show 2>/dev/null | awk -v nic="${n##*/}" '
    $1 == "default" { for (i = 2; i < NF; i++) if ($i == "dev" && $(i+1) == nic) found = 1 }
    END { exit !found }
  '; then
    say "No IPv4 gateway. Check the router." "Kein IPv4-Gateway. Router prüfen." \
      "Sin puerta de enlace IPv4. Comprueba el router." "Pas de passerelle IPv4. Vérifiez le routeur." "无 IPv4 网关。请检查路由器。"
  else
    say "IPv4 address and default route found." "IPv4-Adresse und Standardroute gefunden." \
      "Hay dirección IPv4 y ruta predeterminada." "Adresse IPv4 et route par défaut présentes." "已找到 IPv4 地址和默认路由。"
  fi
}

details=${2:-}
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
  if [ "$details" = details ]; then identify; fi
done
if [ "$details" = details ]; then
  say "Verify the disk label. If unsure, stop before erasing anything." "Laufwerksetikett prüfen. Bei Zweifel vor dem Löschen anhalten." \
    "Comprueba la etiqueta del disco. Si dudas, detente antes de borrar." "Vérifiez l’étiquette du disque. En cas de doute, arrêtez avant d’effacer." "请核对磁盘标签。如有疑问，请在擦除前停止。"
fi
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
  if [ "$details" = details ]; then network_help; fi
done
if [ "$wired" = 0 ]; then
  warn "No wired port seen. Check the Ethernet driver." "Kein LAN-Port erkannt. Ethernet-Treiber prüfen." \
    "No se ve un puerto de red. Comprueba el controlador Ethernet." "Aucun port filaire détecté. Vérifiez le pilote Ethernet." "未发现有线端口。请检查以太网驱动程序。"
fi
exit "$review"
