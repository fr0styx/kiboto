# Virtual machines

**Virtual machines** (a window of its own; **Settings → Virtual machines** shows one status
line per machine and a button to the window) runs whole other systems on the NAS: Linux,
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
