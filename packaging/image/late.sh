#!/bin/sh
# Runs inside Debian's installer at its end (preseed/late_command). Kiboto is installed at the first
# start of the new system, when it has its own network and its own kernel: a one-time service
# runs the release's install script and shows its progress on the screen.
set -e
# where Kiboto's files are: on the install stick, or under /kiboto in the extra initrd of an install
# started over the network (Install on a PC, ADR 0032), which has no stick to check
K=/cdrom/kiboto
[ -f /kiboto/from-network ] && K=/kiboto
cp "$K/install.sh" /target/root/kiboto-install.sh
chmod 700 /target/root/kiboto-install.sh
if [ -f "$K/check.sh" ]; then
  cp "$K/check.sh" /target/root/kiboto-check.sh
  chmod 700 /target/root/kiboto-check.sh
fi

# root may sign in over SSH with the password typed during the install, from the home network (below),
# until the first sign-in to Kiboto's page, which turns password sign-in off (keys keep working;
# Security, Remote shell (SSH) has the switch). This file also tells Kiboto the machine came from its install image.
# Kiboto starts with its firewall on when the machine came from this image (home open, nothing
# open to the outside); a machine set up by hand keeps it off until it is turned on
mkdir -p /target/etc/kiboto
: > /target/etc/kiboto/from-install-image

# btrfs system disk: Docker's data goes in its own subvolume @docker beside @rootfs, so the copies
# of the system kept before updates leave it out and every copy starts with the same apps
root_dev=$(awk '$2 == "/target" && $3 == "btrfs" {print $1}' /proc/mounts | head -1)
if [ -n "$root_dev" ]; then
  mkdir -p /target/mnt/kiboto-top
  if mount -t btrfs -o subvolid=5 "$root_dev" /target/mnt/kiboto-top; then
    made=no
    { [ -d /target/mnt/kiboto-top/@docker ] || chroot /target btrfs subvolume create /mnt/kiboto-top/@docker; } && made=yes
    umount /target/mnt/kiboto-top || true
    uuid=$(chroot /target blkid -s UUID -o value "$root_dev") || uuid=""
    if [ "$made" = yes ] && [ -n "$uuid" ] && ! grep -q " /var/lib/docker " /target/etc/fstab; then
      mkdir -p /target/var/lib/docker
      printf 'UUID=%s /var/lib/docker btrfs defaults,subvol=@docker 0 0\n' "$uuid" >> /target/etc/fstab
    fi
  fi
  rmdir /target/mnt/kiboto-top 2>/dev/null || true
fi

# The root password signs in only from the home network (private, CGNAT, link-local and ULA addresses,
# and the machine's own global IPv6 network: kiboto-ssh-lan, further down):
# until setup has finished nothing guards SSH, and a global IPv6 address is reachable from outside;
# a key, or the machine's own console, signs in from anywhere. "Match all" ends the block, so sshd's
# own settings after this file are global again.
mkdir -p /target/etc/ssh/sshd_config.d
cat > /target/etc/ssh/sshd_config.d/kiboto.conf <<'SSHD'
# Written by Kiboto's install image
PermitRootLogin prohibit-password
Match Address 127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,169.254.0.0/16,::1,fe80::/10,fc00::/7
	PermitRootLogin yes
Match all
SSHD

# SSH keys put on the image when it was built (KIBOTO_ROOT_KEYS) sign in as root as well
if [ -f "$K/authorized_keys" ]; then
  mkdir -p /target/root/.ssh
  cp "$K/authorized_keys" /target/root/.ssh/authorized_keys
  chmod 700 /target/root/.ssh
  chmod 600 /target/root/.ssh/authorized_keys
fi

# What the install medium carries for the first start (kiboto/offline: Debian's packages with their
# signed lists, Kiboto's native bundle and its signature) goes into the new system. When it carries
# Debian's packages, the installer's package step has copied it already (stick-source.sh), and its
# lines go from the package sources now: Debian's servers stay the machine's sources.
if [ -d "$K/offline" ] && [ ! -d /target/var/cache/kiboto/offline ]; then
  mkdir -p /target/var/cache/kiboto/offline
  cp -a "$K/offline/." /target/var/cache/kiboto/offline/
fi
if [ -f "$K/stick-source.sh" ]; then
  sh "$K/stick-source.sh" late
fi

# Kiboto's start-up look inside the new system: boot menu theme and the "Kiboto OS" entry, the
# splash (Plymouth, installed by pkgsel/include), the console font (packaging/brand/apply.sh)
if [ -f "$K/brand/apply.sh" ]; then
  rm -rf /target/tmp/kiboto-brand && cp -r "$K/brand" /target/tmp/kiboto-brand
  in-target sh /tmp/kiboto-brand/apply.sh /tmp/kiboto-brand || true
  rm -rf /target/tmp/kiboto-brand
fi

# The first start runs the install script through this, so the screen says what is happening: that
# Kiboto is installing itself, and when it stopped, why, and that a restart tries again (the service is
# turned off only after it succeeded). The log holds the first-time code, so only root reads it.
cat > /target/root/kiboto-firstboot.sh <<'RUN'
#!/bin/sh
# Kiboto's setup at the first start. With a screen, the splash says what is happening ("Setting up
# Kiboto", the step, a bar); without one (or on a serial line) the console's banner does. When it
# stops, the banner says why, and that a restart tries again (the service is turned off only after
# it succeeded). The log holds the first-time code, so only root reads it.
ISSUE=/etc/issue.d/kiboto.issue
LOG=/var/log/kiboto-install.log
E=$(printf '\033')
# from now on the boot menu is shown at a start again (06_kiboto hid it for this one)
grub-editenv - unset kiboto_first_start 2>/dev/null || true
show() { mkdir -p /etc/issue.d; printf '\n%s\n\n' "$1" > "$ISSUE"; agetty --reload 2>/dev/null || true; }
ply() { plymouth "$@" >/dev/null 2>&1 || true; }
splash=0
if plymouth --ping 2>/dev/null; then
  splash=1
  ply change-mode --system-upgrade
  ply system-update --progress=2
  ply display-message --text="Getting ready (step 1 of 6)"
fi
show "${E}[36mkiboto${E}[0m  ${E}[90mSetting up Kiboto. This takes a few minutes; the address and the code for the first sign-in appear here when it is done.${E}[0m"
# a test image may take builds of the main branch (KIBOTO_ACCEPT_MAIN_BUILDS in kiboto.env)
main=$(sed -n 's/^KIBOTO_ACCEPT_MAIN_BUILDS=//p' /etc/kiboto/kiboto.env 2>/dev/null | tail -1)
[ -n "$main" ] && export KIBOTO_ACCEPT_MAIN_BUILDS="$main"
# ifupdown marks the network online before DHCP has answered, so the install could ask Debian's
# servers for packages before the machine has an address: wait up to two minutes for a name to resolve,
# or twenty seconds when the install medium brought Debian's packages along (an offline folder with
# only Kiboto in it still needs the network for Debian's)
i=0
wait=60
OFF=/var/cache/kiboto/offline
[ -d "$OFF" ] && export KIBOTO_OFFLINE_CACHE="$OFF"
[ -f "$OFF/debian/dists/trixie/InRelease" ] && wait=10
until getent ahosts deb.debian.org >/dev/null 2>&1 || [ "$i" -ge "$wait" ]; do i=$((i + 1)); sleep 2; done
rm -f /run/kiboto-install.rc
install -m 600 /dev/null "$LOG"
# the install script's own lines name its steps; the splash shows them in order (never backwards)
{ sh /root/kiboto-install.sh 2>&1; echo $? > /run/kiboto-install.rc; } | tee -a "$LOG" | {
  at=0
  while IFS= read -r line; do
    printf '%s\n' "$line"
    [ "$splash" = 1 ] || continue
    case "$line" in
      "Installing the tools Kiboto drives"*) n=1 pct=5 what="Installing the tools Kiboto uses" ;;
      "Fetching Kiboto"*) n=2 pct=45 what="Downloading Kiboto" ;;
      "Checking that Kiboto's own build service signed"*) n=3 pct=60 what="Checking Kiboto's signature" ;;
      "Putting Kiboto"*) n=4 pct=70 what="Putting Kiboto in place" ;;
      "Kiboto is running."*) n=5 pct=85 what="Starting Kiboto" ;;
      "Moving this machine's network"*) n=6 pct=92 what="Setting up the network" ;;
      *) continue ;;
    esac
    [ "$pct" -gt "$at" ] || continue
    at=$pct
    ply system-update --progress="$pct"
    ply display-message --text="$what (step $n of 6)"
  done
}
rc=$(cat /run/kiboto-install.rc 2>/dev/null || echo 1)
[ "$splash" = 1 ] && { ply system-update --progress=100; ply quit; }
# the line the setup stopped on, whole when it fits in four lines of the screen (every message the
# install script stops with does); a longer one ends after its last sentence that fits, or else after
# its last whole word, never inside a word
stop_line() {
  awk -v max=320 'length($0) <= max { print; next }
  {
    s = substr($0, 1, max + 1); stop = 0; word = 0
    for (i = max; i > 1 && !stop; i--) {
      if (substr(s, i + 1, 1) != " ") continue
      c = substr(s, i, 1)
      if (c == "." || c == "!" || c == "?") stop = i
      else if (!word) word = i
    }
    if (stop) print substr(s, 1, stop)
    else if (word) print substr(s, 1, word) " ..."
    else print substr(s, 1, max) "..."
  }'
}
if [ "$rc" != 0 ]; then
  why=$(grep -v '^[[:space:]]*$' "$LOG" | tail -1 | stop_line | sed 's/\\/\\\\/g')  # agetty reads backslashes
  show "${E}[91mKiboto could not finish setting up.${E}[0m

It stopped here:
  ${E}[90m$why${E}[0m

Put that right, then restart with Ctrl+Alt+Del: setup starts again by itself and keeps what is done.
If something could not be downloaded, check the network cable.
  sh /root/kiboto-check.sh en details
${E}[90mDetails: sign in as root and read $LOG${E}[0m"
else
  # what the install medium brought along (up to 2 GB) is not needed once Kiboto runs
  rm -rf "$OFF"
  # the banner (address, sign-in code) is Kiboto's now: draw the prompt and the banner again
  agetty --reload 2>/dev/null || true
fi
exit "$rc"
RUN
chmod 700 /target/root/kiboto-firstboot.sh

# systemd's ssh generator looks for a virtual machine socket at every reload; in a VM without one it
# prints an error line to the screen each time, burying the first-sign-in code. Kiboto does not offer
# SSH over that socket (plain sshd is unaffected), so the generator is turned off.
mkdir -p /target/etc/systemd/system-generators
ln -sf /dev/null /target/etc/systemd/system-generators/systemd-ssh-generator

# It runs when Kiboto is not installed yet, or when an install started and did not finish: the install
# script marks the machine as Kiboto's before it waits for Kiboto to answer and moves the network, so
# a stop after that mark must still be tried again at the next start ("|": either condition is enough).
cat > /target/etc/systemd/system/kiboto-firstboot.service <<'UNIT'
[Unit]
Description=Install Kiboto (first start)
Wants=network-online.target
After=network-online.target
# the splash stays up (with the setup's progress) until the setup has finished
Before=plymouth-quit.service plymouth-quit-wait.service
ConditionPathExists=|!/etc/kiboto/managed
ConditionPathExists=|/etc/kiboto/install-started

[Service]
Type=oneshot
ExecStart=/bin/sh /root/kiboto-firstboot.sh
ExecStartPost=/bin/systemctl disable kiboto-firstboot.service
StandardOutput=journal+console
StandardError=journal+console
# three hours: a slow line and the ZFS build together ran past one; stopped in the middle of dpkg, the
# next start's setup finishes dpkg's work first (install.sh packages)
TimeoutStartSec=10800

[Install]
WantedBy=multi-user.target
UNIT
in-target systemctl enable kiboto-firstboot.service

# A home network with its own global IPv6 addresses (most IPv6 providers) counts as home too: until
# setup has finished, kiboto-ssh-lan adds the on-link global prefixes of the machine's own network
# interfaces (not container bridges or tunnels; nothing shorter than /48) to kiboto.conf's Match Address line, at start
# and every five minutes, so a prefix the provider changes follows. Routes through a gateway, that
# is everyone outside, are never added. After the first sign-in to Kiboto it puts the line back and
# turns its timer off.
mkdir -p /target/usr/local/sbin
cat > /target/usr/local/sbin/kiboto-ssh-lan <<'LANSSH'
#!/bin/sh
# Written by Kiboto's install image: see /etc/ssh/sshd_config.d/kiboto.conf
set -u
CONF=${KIBOTO_SSH_CONF:-/etc/ssh/sshd_config.d/kiboto.conf}
DONE=${KIBOTO_SSH_DONE:-/etc/ssh/sshd_config.d/00-kiboto-sign-in.conf}
BASE="127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,169.254.0.0/16,::1,fe80::/10,fc00::/7"
[ -f "$CONF" ] || exit 0
lan=""
if [ ! -e "$DONE" ]; then
  lan=$(ip -6 route show table main 2>/dev/null | grep -v ' via ' \
    | grep -Ev ' dev (lo|docker[0-9]*|br-[0-9a-f]+|veth[^ ]*|virbr[0-9]*|cni[0-9]*|podman[0-9]*|wg[^ ]*|tun[^ ]*|tap[^ ]*|tailscale[^ ]*|zt[^ ]*)( |$)' \
    | awk '{print $1}' | grep -E '^[23][0-9a-fA-F]{3}:[0-9a-fA-F:]*/(4[89]|[5-9][0-9]|1[01][0-9]|12[0-8])$' \
    | sort -u | paste -sd, -)
fi
want="Match Address $BASE${lan:+,$lan}"
have=$(grep -m1 '^Match Address ' "$CONF" || true)
if [ "$have" != "$want" ]; then
  awk -v want="$want" '/^Match Address /{print want; next} {print}' "$CONF" > "$CONF.new" && mv "$CONF.new" "$CONF"
  systemctl try-reload-or-restart ssh.service >/dev/null 2>&1 || true
fi
if [ -e "$DONE" ]; then
  systemctl disable --now kiboto-ssh-lan.timer >/dev/null 2>&1 || true
fi
exit 0
LANSSH
chmod 755 /target/usr/local/sbin/kiboto-ssh-lan
cat > /target/etc/systemd/system/kiboto-ssh-lan.service <<'UNIT'
[Unit]
Description=Kiboto: the root password over SSH from this machine's own IPv6 network until setup is done
After=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/kiboto-ssh-lan
UNIT
cat > /target/etc/systemd/system/kiboto-ssh-lan.timer <<'UNIT'
[Unit]
Description=Kiboto: follow this machine's own IPv6 network for SSH until setup is done

[Timer]
OnBootSec=20s
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
UNIT
in-target systemctl enable kiboto-ssh-lan.timer

# Last: the start-up files (initramfs). They waited during the install (boot-files.sh, from the
# installer's answers): the image's older kernel goes when the full-upgrade brought a newer one, then
# one build with everything above in it (the splash, the console font, the encrypted disk's unlock),
# checked, and the boot menu written again. A failure stops the installer with an error here.
sh "$K/boot-files.sh" now

# The very first start sets Kiboto up: no boot menu then (packaging/brand/grub/06_kiboto reads this),
# only three seconds for F4 or Esc.
# Without the mark the menu is shown for its five seconds.
in-target grub-editenv - set kiboto_first_start=1 || true
