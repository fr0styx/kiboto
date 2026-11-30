#!/bin/sh
# Runs inside Debian's installer at its end (preseed/late_command). Kiboto is installed at the first
# start of the new system, when it has its own network and its own kernel: a one-time service
# runs the release's install script and shows its progress on the screen.
set -e
cp /cdrom/kiboto/install.sh /target/root/kiboto-install.sh
chmod 700 /target/root/kiboto-install.sh

# root may sign in over SSH with the password typed during the install until the first sign-in to
# Kiboto's page, which turns password sign-in off (keys keep working; Network, This machine has the
# switch). This file also tells Kiboto the machine came from its install image.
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

mkdir -p /target/etc/ssh/sshd_config.d
printf '# Written by Kiboto'"'"'s install image\nPermitRootLogin yes\n' > /target/etc/ssh/sshd_config.d/kiboto.conf

# SSH keys put on the image when it was built (KIBOTO_ROOT_KEYS) sign in as root as well
if [ -f /cdrom/kiboto/authorized_keys ]; then
  mkdir -p /target/root/.ssh
  cp /cdrom/kiboto/authorized_keys /target/root/.ssh/authorized_keys
  chmod 700 /target/root/.ssh
  chmod 600 /target/root/.ssh/authorized_keys
fi

# Offline ISO bundle support (Batch 5.1): preserve pre-packaged artifacts for air-gapped first boot
if [ -d /cdrom/kiboto/offline ]; then
  mkdir -p /target/var/cache/kiboto/offline
  cp -a /cdrom/kiboto/offline/. /target/var/cache/kiboto/offline/
fi

# The first start runs the install script through this, so the screen says what is happening: that
# Kiboto is installing itself, and when it stopped, why, and that a restart tries again (the service is
# turned off only after it succeeded). The log holds the first-time code, so only root reads it.
cat > /target/root/kiboto-firstboot.sh <<'RUN'
#!/bin/sh
ISSUE=/etc/issue.d/kiboto.issue
LOG=/var/log/kiboto-install.log
show() { mkdir -p /etc/issue.d; printf '\n%s\n\n' "$1" > "$ISSUE"; agetty --reload 2>/dev/null || true; }
show "Kiboto is installing itself. This takes about ten minutes; the address and the code for the first sign-in appear here when it is done."
# a test image may take builds of the main branch (KIBOTO_ACCEPT_MAIN_BUILDS in kiboto.env)
main=$(sed -n 's/^KIBOTO_ACCEPT_MAIN_BUILDS=//p' /etc/kiboto/kiboto.env 2>/dev/null | tail -1)
[ -n "$main" ] && export KIBOTO_ACCEPT_MAIN_BUILDS="$main"
# ifupdown marks the network online before DHCP has answered, so the install could ask Debian's
# servers for packages before the machine has an address: wait up to two minutes for a name to resolve
i=0
[ -d /var/cache/kiboto/offline ] && export KIBOTO_OFFLINE_CACHE=/var/cache/kiboto/offline
until getent ahosts deb.debian.org >/dev/null 2>&1 || [ "$i" -ge 60 ]; do i=$((i + 1)); sleep 2; done
rm -f /run/kiboto-install.rc
install -m 600 /dev/null "$LOG"
{ sh /root/kiboto-install.sh 2>&1; echo $? > /run/kiboto-install.rc; } | tee -a "$LOG"
rc=$(cat /run/kiboto-install.rc 2>/dev/null || echo 1)
if [ "$rc" != 0 ]; then
  why=$(grep -v '^[[:space:]]*$' "$LOG" | tail -1 | cut -c1-300)
  show "Kiboto could not install itself.
$why
Put that right, then restart the machine to try again (if something could not be downloaded, check the network cable). The whole log is in $LOG."
else
  # the install's last lines were printed over the login prompt: draw the prompt and the code again below them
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
ConditionPathExists=|!/etc/kiboto/managed
ConditionPathExists=|/etc/kiboto/install-started

[Service]
Type=oneshot
ExecStart=/bin/sh /root/kiboto-firstboot.sh
ExecStartPost=/bin/systemctl disable kiboto-firstboot.service
StandardOutput=journal+console
StandardError=journal+console
TimeoutStartSec=3600

[Install]
WantedBy=multi-user.target
UNIT
in-target systemctl enable kiboto-firstboot.service
