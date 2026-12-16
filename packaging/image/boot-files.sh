#!/bin/sh
# The new system's start-up files (its initramfs) are built once, at the end of Debian's installer,
# for one kernel. Left to Debian, every package that adds to them asks for a new build: about eleven
# during an install, most of them for two kernels, because the full-upgrade brings a newer kernel
# beside the one on the install image (docs/adr/0027-fast-os-install.md, options 1 and 2).
# Run by Kiboto's install image only, inside Debian's installer:
#
#   boot-files.sh hooks   preseed/early_command: puts the two steps below in the installer's own hooks
#   boot-files.sh later   once the base system is unpacked, before its kernel: builds wait
#   boot-files.sh now     late.sh, at the end: the older kernel goes, then one build, checked
#   boot-files.sh after   once Debian's installer has run its own last steps: update-initramfs as Debian ships it
#
# update-initramfs.conf (update_initramfs=no) cannot do this here: it belongs to initramfs-tools,
# which is installed only with the kernel, after the base system. So Debian's update-initramfs is
# moved aside with dpkg-divert for the time of the install (as pkgsel does with fc-cache), and a
# stand-in lets a build or an update wait while the installer runs. It looks for a mark that lives
# in the installer's own memory (/run, seen from inside the new system through /proc/1/root): on
# the installed machine the stand-in, should it ever be left behind, does what it is asked.
set -eu
T=${KIBOTO_TARGET:-/target}
I=${KIBOTO_INSTALLER_ROOT:-}  # the installer's own root ("" = /); tests point it elsewhere
TOOL=/usr/sbin/update-initramfs
REAL=$TOOL.kiboto-real
MARK=/run/kiboto-initramfs-later
STAND_IN="# Written by Kiboto's install image (boot-files.sh), for the time of the install"

say() { printf 'Kiboto: %s\n' "$*"; }
stop() { printf "Kiboto's install could not finish the start-up files: %s\n" "$*" >&2; exit 1; }

hooks() {
  mkdir -p "$I/usr/lib/base-installer.d" "$I/usr/lib/finish-install.d"
  cp "$0" "$I/usr/lib/kiboto-boot-files.sh"
  # base-installer runs these once the base system is unpacked, before the kernel is installed
  printf '#!/bin/sh\nexec sh /usr/lib/kiboto-boot-files.sh later\n' > "$I/usr/lib/base-installer.d/50kiboto-boot-files"
  # finish-install runs these in order: 07preseed (late.sh), 10update-initramfs (Debian's own last
  # build, which waits too), then this one
  printf '#!/bin/sh\nexec sh /usr/lib/kiboto-boot-files.sh after\n' > "$I/usr/lib/finish-install.d/15kiboto-boot-files"
  chmod 755 "$I/usr/lib/base-installer.d/50kiboto-boot-files" "$I/usr/lib/finish-install.d/15kiboto-boot-files"
}

later() {
  [ -d "$T/var/lib/dpkg" ] || { say "no base system in $T: start-up files are built as Debian builds them"; return 0; }
  mkdir -p "$I/run"
  : > "$I$MARK"
  chroot "$T" dpkg-divert --quiet --local --rename --divert "$REAL" --add "$TOOL"
  mkdir -p "$T/usr/sbin"
  cat > "$T$TOOL" <<WAIT
#!/bin/sh
$STAND_IN: Debian's
# update-initramfs is $REAL until the installer's end. While the installer runs, a build (-c) or an
# update (-u) waits for the one build at the end; anything else (-d, --version) runs as asked.
if [ -e /proc/1/root$MARK ]; then
  for a in "\$@"; do
    case \$a in -c | -u) echo "update-initramfs: waits for the end of the install (Kiboto builds it once)"; exit 0 ;; esac
  done
fi
exec $REAL "\$@"
WAIT
  chmod 755 "$T$TOOL"
  # the manual pages' index too: man-db/auto-update is false in the installer's answers, and a
  # base system that brought man-db along stops updating it now; late.sh indexes them once
  rm -f "$T/var/lib/man-db/auto-update"
  say "start-up files wait for the end of the install"
}

# the kernel versions in the new system, newest last
kernels() { chroot "$T" linux-version list | chroot "$T" linux-version sort; }
owner() { chroot "$T" dpkg-query -S "/boot/vmlinuz-$1" 2>/dev/null | sed -n '1s/:.*//p'; }

now() {
  # only inside Debian's installer: on a machine that runs, a kernel is never removed here
  command -v in-target >/dev/null 2>&1 || stop "this runs only inside Debian's installer."
  newest=$(kernels | tail -n 1)
  [ -n "$newest" ] || stop "the new system has no kernel."
  # One kernel: the image's own goes when the full-upgrade brought a newer one. Debian's kernel
  # package (linux-image-amd64) stays, and only when it names the newest kernel.
  keep=$(chroot "$T" dpkg-query -W -f='${Depends}' linux-image-amd64 2>/dev/null | sed 's/[ ,|(].*//')
  old=""
  if [ -n "$keep" ] && [ "$(owner "$newest")" = "$keep" ]; then
    for v in $(kernels); do
      [ "$v" = "$newest" ] && continue
      p=$(owner "$v")
      [ -n "$p" ] && [ "$p" != "$keep" ] && old="$old $p"
    done
  else
    say "kept every kernel: linux-image-amd64 does not name the newest one ($newest)"
  fi
  if [ -n "$old" ]; then
    say "one kernel ($newest): removing$old"
    # shellcheck disable=SC2086
    in-target apt-get -y -q purge $old || stop "the older kernel could not be removed ($old)."
  fi
  # what Debian's own last build (finish-install's 10update-initramfs) adds before it builds: the
  # drivers of the virtual graphics cards the installer ran on
  for m in bochs cirrus; do
    if lsmod 2>/dev/null | grep -qs "^$m "; then
      grep -qsx "$m" "$T/etc/initramfs-tools/modules" || echo "$m" >> "$T/etc/initramfs-tools/modules"
    fi
  done
  build=update-initramfs
  [ -e "$T$REAL" ] && build=$REAL
  for v in $(kernels); do
    rm -f "$T/boot/initrd.img-$v"
    in-target "$build" -c -k "$v" || stop "update-initramfs failed for $v."
    [ -s "$T/boot/initrd.img-$v" ] || stop "no start-up file was made for $v (/boot/initrd.img-$v)."
  done
  # the boot menu once more: it was written while the kernel had no start-up file yet
  in-target update-grub || stop "update-grub failed."
  grep -qs "initrd.img-$newest" "$T/boot/grub/grub.cfg" || stop "the boot menu does not load /boot/initrd.img-$newest."
  # the manual pages' index, once (see later)
  if [ -x "$T/usr/bin/mandb" ]; then
    echo "man-db man-db/auto-update boolean true" | chroot "$T" debconf-set-selections || true
    mkdir -p "$T/var/lib/man-db"
    : > "$T/var/lib/man-db/auto-update"
    in-target mandb -q || say "the manual pages' index is built by man-db's own daily run instead"
  fi
  say "start-up files built once, for $newest"
}

after() {
  rm -f "$I$MARK"
  [ -e "$T$REAL" ] || return 0
  if grep -qs "^$STAND_IN" "$T$TOOL"; then rm -f "$T$TOOL"; fi
  chroot "$T" dpkg-divert --quiet --local --rename --remove "$TOOL"
  # late.sh did not run (an install image whose late_command left it out): a kernel without its
  # start-up file would not start, so Debian's way, now
  made=""
  for v in $(kernels); do
    [ -s "$T/boot/initrd.img-$v" ] && continue
    in-target update-initramfs -c -k "$v" && made=1
  done
  [ -z "$made" ] || in-target update-grub
}

case "${1:-}" in
  hooks) hooks ;;
  later) later ;;
  now) now ;;
  after) after ;;
  *) echo "usage: boot-files.sh hooks|later|now|after" >&2; exit 2 ;;
esac
