# Hardware

**Settings → Hardware** (under Advanced) is about the box itself: how the fans cool it, the
light bar and the front screen. The **Hardware** button in the top bar opens the same settings
in a panel (full screen on a phone). Most homes never need them: the fans follow the drives'
temperature on their own.

## Cooling

**Automatic** follows the temperature and is the one to keep. The other choices trade noise
for cooling. In any mode, Kiboto immediately asks the fans it controls for full speed when
a hard drive reaches 55 °C or an NVMe drive reaches 75 °C. For the processor it does so when
the temperature stays within 15 °C of the processor's own limit for six seconds, and at once
within 5 °C of it. A short burst of work is no reason for full speed. When the processor
reports no limit, the two points are 80 °C and 90 °C. A lost processor reading keeps the heat
override in place until a cool reading arrives. Fans managed by the board stay under its
control.

## Quieter at night

Off until you turn it on. In Automatic, between two times (23:00 to 07:00 unless you change
them), the drive fans act as if the drives were 4 °C cooler, so they turn a little slower while
the household sleeps.

- From 45 °C the difference shrinks, and from 50 °C the fans follow the normal curve again: a
  warm drive is never kept quiet.
- The full-speed limits above still apply, and the processor and NVMe fans are not changed.
- Fixed fan speeds are not affected; it only acts in Automatic.

The card says when it is on and when it is quieter right now.

## Where the facts about your NAS are

The Hardware page used to list them all; they are now where you would look for them:

- Processor, mainboard, BIOS, graphics and the system version: **Settings → System → About and name →
  Technical details**.
- The array's state, drives, parity check and mover: **Storage → Pools → Storage details**.
- The AI chip: **Kib → Advanced**.
- The load, beside the cores that share it: **Performance → Right now** (with Advanced on).

## NVIDIA graphics cards

**Settings → Hardware & power → Graphics** (administrators). On Kiboto OS with an NVIDIA card,
"Use NVIDIA's own driver (closed-source)" is off: Debian starts the card on its open driver
(nouveau), which cannot convert videos or run AI models. Intel and AMD graphics need nothing
installed.

Turning it on asks first, then installs Debian's `nvidia-kernel-dkms`, `nvidia-driver` and
`firmware-misc-nonfree`, with Debian's `non-free` component added in a file of its own
(`/etc/apt/sources.list.d/kiboto-nvidia.sources`). It runs in the background and takes a few
minutes; the page says when it is done or why it did not finish. Turning it off removes
`nvidia-kernel-dkms` and `nvidia-driver` and that file again. Both are written to the security
log. Kiboto's root service does the work and installs only that fixed list, never a package named
by the page.

To do the same by hand at the NAS's command line (SSH, as the `kibadmin` account):

```sh
printf 'Types: deb\nURIs: http://deb.debian.org/debian\nSuites: trixie trixie-updates\nComponents: non-free\n\nTypes: deb\nURIs: http://security.debian.org/debian-security\nSuites: trixie-security\nComponents: non-free\n' | sudo tee /etc/apt/sources.list.d/kiboto-nvidia.sources
sudo apt-get update
sudo apt-get install -y nvidia-kernel-dkms nvidia-driver firmware-misc-nonfree
```

- **Restart.** The driver loads at the next start. Kiboto does not restart the NAS for it:
  restart it from the power menu when nobody is using it. The page then says the card runs on
  NVIDIA's driver.
- **Secure Boot.** When Secure Boot is on, Kiboto signs the NVIDIA driver with this machine's
  own key and, if the firmware does not know it yet, queues it for confirmation on the machine's
  screen at the next restart (whether or not ZFS is installed).
- **What uses it.** Cinema's "Use the graphics chip" (its test clip shows whether conversions
  can use the card) and apps that ask for an NVIDIA card, such as Kib's AI server. Turning the
  switch on also installs and configures the NVIDIA Container Toolkit for Docker.
- **Kiboto Companion.** Drivers belong to the host system: install NVIDIA's driver there.
