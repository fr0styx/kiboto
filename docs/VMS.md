# Machines

**Machines** (a window of its own, with its own Settings behind the gear;
**Settings → Apps** has a row that opens them) runs whole other systems on the NAS: Linux,
Windows 11, Home Assistant.

## A new machine

**Create a virtual machine** asks first what to run, then the details, the size and network,
and a last check before **Create**:

- **Download for me**: Ubuntu, Debian, Fedora, Alpine, OpenWRT or TrueNAS. Kiboto downloads the
  installer and checks it against the vendor's checksum.
- **Windows 11**: 4 cores, 8 GB, an 80 GB disk, with UEFI, Secure Boot, a TPM and the virtio-win
  driver disc set up for you. You download Windows itself from Microsoft's page.
- **Ready-made cloud image**: an Ubuntu or Debian that is already installed. Give a user name
  and your SSH key, and it is ready in about a minute.
- **Home Assistant**: Home Assistant OS with its ready-made disk, and your Zigbee or Z-Wave
  stick passed through.
- **My own ISO or disk**: an installer or disk file you put in the installer folder (the `isos`
  share).
- **Import a VM**: see below.

The sizes start from sensible values and stay within what this NAS has. A new machine joins
the home network bridge when there is one.

## Fast or slow

Machines run fast with hardware virtualization (KVM). When Kiboto can't use it, the window
says why in plain words (switched off in the BIOS, the module not loaded, or Kiboto's
container not allowed to open `/dev/kvm`) and what to do; machines still run, slowly.

## Running a machine

- **Connect** shows how to reach the machine: its console in the browser, and its address.
- **Snapshots**: take one before a big update, so you can go back. A snapshot can be taken
  while the machine runs.
- **Backups** copy a machine's disks, also while it runs. A backup restores the machine as it
  was, or as a new machine.
- **Make a copy** (full, or linked to the original's disk) and **Export** (OVA or qcow2) are in
  **More** while the machine is off.
- **Restart** presses the machine's reset button, after asking: the system inside is not
  shut down first.
- **Delete** erases the machine's disks and snapshots; its backups are kept.

When the NAS restarts or shuts down (the buttons, or a UPS shutdown), running machines are
asked to shut down first.

## Bring a machine from VMware, Hyper-V, VirtualBox or Proxmox

Copy the machine's file into the installer folder (the `isos` share): an `.ova` or `.ovf`, a
`.vmdk` from VMware, a `.vhdx` or `.vhd` from Hyper-V, a `.vdi` from VirtualBox, or a `.qcow2`.
Choose **Import a VM** and pick it. Kiboto converts and copies its disks into the machine's own
format; the file you brought stays as it is, so you can keep it until the machine has proved
itself. Give the machine the same kind of firmware (UEFI or BIOS) it had before, or it will not
find its system. An OVA or OVF says which; a bare disk starts with BIOS, so change it in the
machine's **Settings** if it used UEFI.

## Light machines (containers)

A light machine is an LXC system container: a whole Linux system that shares the NAS's kernel, so
it starts in a second and needs far less memory than a virtual machine. It can't run Windows or a
kernel of its own. Light machines are off until an administrator turns on **Light machines
(containers)** in Settings; then **New machine** offers "Virtual machine" or "Light machine
(container)", for administrators only.

- **Images** come only from the Linux Containers image server (images.linuxcontainers.org): Debian,
  Ubuntu, Alpine, Arch, Fedora and Rocky Linux. Kiboto checks the signature of the server's image
  list and of each image's sums with the server's key (fingerprint
  `E7FB 0CAE C817 3D66 9066 514C BAEF F88C 22F6 E216`), and the files against those sums.
- **Unprivileged, always.** Each light machine gets its own range of 65536 account numbers
  (written down for the `kiboto-lxc` account in `/etc/subuid` and `/etc/subgid`, and the same range
  for root, which starts them); its root is an ordinary number on the NAS, never the NAS's root. On
  Kiboto OS they run under the AppArmor profile LXC makes for each one (`generated`), which lets the
  system's own sandboxed services (networkd, resolved, logind) start inside.
- **Its disk** lives on the pool chosen when it is made, in `<pool>/lxc/<name>`: a ZFS dataset of its
  own, a Btrfs subvolume, or a folder on other pools. Delete can keep the disk; deleting it also
  deletes the subvolumes made inside it (Docker inside makes them).
- **Network:** the private network (LXC's own `lxcbr0`: it reaches the internet, nothing at home
  reaches it) or the home bridge, as machines. A chosen bridge that is missing at start gives the
  private network.
- **Shared folders** an administrator may open, shown inside at `/mnt/<name>`, read-only unless
  chosen otherwise. They are idmapped mounts, so a file of the NAS's person 1000 is person 1000's
  inside too; set-user-ID programs and device files never work from them. The light machine's root
  acts as root inside the shared folders it is given, so give read-only where reading is enough.
- **Limits:** processors and memory (cgroups v2), and **Start with the NAS** ("Don't start any
  machines" holds light machines back too). At the NAS's start a router ("starts first") starts
  before them, and they wait until its QEMU is up.
- **Allow Docker inside** (advanced, off): LXC's nesting settings and, on Kiboto OS, the AppArmor
  profile's nesting rules, which let programs inside the light machine do more with the NAS's kernel. Turn it on only for a light machine you trust.
- Not yet: a console, snapshots and backups of light machines.

On Kiboto OS each light machine runs as a service of its own (`kiboto-lxc-<name>`), so an update or a
restart of Kiboto leaves it running. Companion can run light machines too, once set up for them:
see [Light machines in Companion](INSTALLATION.md#light-machines-in-companion).
