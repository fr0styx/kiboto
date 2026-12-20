# ADR 0013: A PCI and graphics card passthrough page on Kiboto OS

- **Status:** Accepted, built (3 Dec 2026; the owner's answers are under "Answers" at the end)
- **Date:** 2026-12-03
- **Decides:** what the passthrough page shows, what Kiboto prepares on the machine by itself,
  and what it refuses

## Problem

The hard part already exists. On Kiboto OS the host door hands chosen PCI devices to `vfio-pci`
as a machine starts and gives Kiboto's VM user their `/dev/vfio` group (`vm.grant_devices`,
`vm_passthrough.grant_here`). It refuses bridges, the system disk's controller, a pool's
controllers, the network port the NAS is reached through, and the graphics card the NAS shows
its own screen on (`vm_passthrough.check_pci`). `GET /api/vms/iommu-groups` lists groups and
devices (`api/vms.py:765`).

What is missing is everything a person needs around it:

- The card in the Edit dialog is hidden "until Kiboto can prepare the device itself"
  (`edit-modal.js:390-392`, VMs decision 7); this design is that preparation. Devices show as
  `PCI Device [10de:2484]` with no name.
- Nobody explains IOMMU groups, why a group goes together, or why a device is refused.
- Kiboto does not turn the IOMMU on in the kernel (nothing writes `intel_iommu=on`; only
  `boot_environments.py:44` keeps the flags that are there), does not load `vfio` at boot, and
  cannot keep a card away from its host driver from the start, which some cards need.
- vBIOS files and cards that don't reset are not handled.

## What others do

- **Unraid:** System Devices lists IOMMU groups with checkboxes to bind at boot (`vfio-pci.cfg`);
  a vBIOS file per GPU in the VM template; an ACS override switch.
- **Proxmox:** a PCI picker with "All functions", "Primary GPU", "ROM-Bar", a romfile field; the
  kernel flags are left to the admin.
- **TrueNAS:** "isolated GPUs" kept from the host at boot, then assignable to VMs.

## Proposed design

### The page: VMs → Devices → PCI and graphics cards

One row per device, grouped as the hardware groups them:

- **Name** from the PCI ID list (`pci.ids`, shipped with the `pciutils` or `hwdata` package),
  type in words (graphics card, its sound part, USB controller, network card, SATA controller).
- **Group in plain words:** "These go to a machine together: the hardware can't keep them apart."
  The GPU's audio function is picked with it by itself.
- **State:** used by the NAS (driver name), ready for machines (`vfio-pci`), handed over when a
  machine starts, or in use by a machine (which one).
- **Why not**, for a refused device, from `_PCI_WHY` (`vm_passthrough.py`), in plain words.
- **Warnings:**
  - *The only graphics card* or *the card the NAS shows its screen on*: refused (decision of
    1 Dec: console GPU refused). The page explains that the NAS's own screen, its recovery menu
    and the start-up messages need it.
  - *A card Kiboto's apps use* (a container with its `/dev/dri` render node mapped: Jellyfin,
    Frigate, the AI model servers): "Jellyfin uses this card for video; it loses it while the
    machine runs."
  - *May not reset* (see below).

### What Kiboto prepares by itself (all through the host door, each with the admin's password)

1. **Turn on the IOMMU** for the next start: a file in `/etc/default/grub.d/` with fixed flags
   only (`intel_iommu=on iommu=pt` on Intel; `iommu=pt` on AMD, where it is on by default), then
   `update-grub`. Door op `vm.iommu_flags` `{on}`; no free text reaches the command line. Boot
   environments keep the flags (`boot_environments.py:44`). The page then says "Restart the NAS
   to finish"; **Kiboto never restarts it itself**.
2. **Load `vfio-pci` at boot** (`/etc/modules-load.d/kiboto-vfio.conf`).
3. **Keep a card for machines from the start** (opt-in per device): `vfio-pci` claims it before
   its host driver (`/etc/modprobe.d/kiboto-vfio.conf`, `ids=` plus a `softdep` on the host
   driver), for cards whose driver can't let go while running (NVIDIA's own driver, some AMD).
   Door op `vm.reserve_pci` `{slot, on}`, refused for every device `check_pci` refuses; it takes
   effect at the next start, which the person does.
4. **Read a card's vBIOS** (secondary cards only, not in use): enable and read sysfs `rom`, check
   the `55 AA` signature and size, store it in the machine's folder. Or upload a file. QEMU gets
   `romfile=` for that device. Door op `vm.read_rom` `{slot}`.
5. **Check what Kiboto can't change** and show it as a checklist: VT-d / AMD-Vi in the firmware
   (no IOMMU groups), interrupt remapping (from the kernel log, read by the door), "Above 4G
   decoding" for large cards, CSM off. Kiboto can't change firmware settings and says so.

### Cards that don't reset

Some cards (several AMD generations) can't be reset after a machine stops; the next start hangs
or shows nothing until the NAS is restarted. Kiboto reads the device's `reset_method` from sysfs:
empty or bus reset only shows "May need a restart of the NAS after its machine stops". If a start
fails that way, the machine's error says so and suggests a restart, done by the person. Kiboto
does not build or install out-of-tree modules (`vendor-reset`) by itself.

### Not offered

The ACS override (splitting groups the hardware can't separate) is not offered: it removes the
isolation that makes passthrough safe for the rest of the machine.

### APIs

`GET /api/vms/devices/pci` (the page: names, groups, states, warnings, the checklist),
`POST /api/vms/devices/iommu` `{on, password}`, `POST /api/vms/devices/pci/{slot}/reserve`
`{on, password}`, `POST /api/vms/devices/pci/{slot}/rom` (read or upload). The Edit dialog's card
comes back, fed by the same list.

## Safety and privacy

- Off by default: nothing is written until a person asks; each change shows exactly what it
  writes and that it applies at the next start.
- Root work only through the door, with the admin's password: the kernel flags, early binding and
  reading a ROM change how the machine starts or touch hardware directly.
- The existing refusals stay the boundary (system disk, pools, network, console GPU, bridges).
- Nothing here reads the pools; nothing wakes drives.

## Editions

- **Kiboto OS:** everything above.
- **Companion:** Kiboto does not touch the host's kernel or drivers. The page shows the groups and
  the state read-only, with the host's own way (Unraid: Tools → System Devices; another Debian:
  the steps), and the container needs `/dev/vfio` passed in (`vm_host._pci_passthrough_problem`).

## Effort

**L** (page and names M, door ops with password M, ROM handling S, reset detection S, VM tests).

## Risks

- A wrong early binding can take a card the NAS needs at boot. Mitigation: the same refusals as
  `check_pci`, the boot environment to start from before the change, and the change shown first.
- Hardware variety: the page can't promise a card works; it says what it found.

## What to test on a VM

- A KVM VM with a virtual IOMMU (`-device intel-iommu`) and an emulated second NIC and USB
  controller: groups appear with names; the NIC the VM's NAS uses is refused.
- Turn on the IOMMU flags: the GRUB file is written, `update-grub` runs, the page says "restart";
  after a manual restart groups appear; a boot environment still has the flags.
- Reserve a device: at the next start it is on `vfio-pci` before anything else.
- ROM read refused for the console GPU and for a device in use; a bad uploaded file refused.
- Real GPU passthrough needs real hardware: a test box with two GPUs, not a VM.

## Answers (owner, 3 Dec 2026)

1. **pciutils:** yes. Kiboto OS installs `pciutils` (GPL-2.0; its PCI ID list comes with it as
   Debian's `pci.ids` package) with the rest of its packages (`packaging/install.sh`, TOOLS), and an
   update to this version installs it on machines that lack it (`native_update.add_missing_tools`).
   The Companion image does not get it: its page shows the ids without names and says why.
2. **"Keep this card for machines from the start":** offered, **off** for every card.
3. **A test machine with a second graphics card:** none. Passthrough is tried on a virtual machine's
   emulated devices and stays "Being checked" in the feature table until real hardware.

## What was built

- `backend/services/vm_pci.py`: the page (`page()`), names from `pci.ids` (read once per list, only
  the vendors asked), kinds in words, states, the refusals of `check_pci` worked out once per page,
  warnings ("an app uses this card": a container with `/dev/dri` mapped; "may not reset": no
  `reset_method` but bus), and the checklist (firmware IOMMU, kernel flags, vfio-pci, interrupt
  remapping from the IOMMU units' capabilities, "Above 4G decoding" and CSM as things to check).
- Root work in the host door, each with the admin's password checked against the root service's own
  copy (`ssh_admin._reauth`): `vm.iommu_flags` `{on}` writes `/etc/default/grub.d/92-kiboto-iommu.cfg`
  (fixed flags by processor maker) and `/etc/modules-load.d/kiboto-vfio.conf`, then `update-grub`;
  `vm.reserve_pci` `{slot, on}` keeps the card and the rest of its group:
  `/etc/modprobe.d/kiboto-vfio.conf` (`ids=` and a `softdep` on each host driver), an initramfs hook
  that adds the vfio modules, `update-initramfs -u`, and `/etc/kiboto/vfio-reserved.json`. Turning
  the IOMMU off is refused while a card is kept. Nothing restarts the machine.
- Refusals: every `check_pci` refusal, plus a card of the same model as a device outside its group
  (the kernel keeps cards by model, so it would keep both).
- Boot copies keep the flags (`boot_environments.with_iommu_flags`).
- APIs: `GET /api/vms/devices/pci`, `POST /api/vms/devices/iommu` `{on, current_password, mfa_code}`,
  `POST /api/vms/devices/pci/{slot}/reserve` (same body). Without a password they answer 409
  `vmpci_password_needed` (`code_needed` says whether the account has a second step); off Kiboto OS
  409 `vmpci_only_os`.
- The page: VMs → Devices. The Edit dialog's card shows on Kiboto OS again, with names, and links
  to the page.

Built later (20 Dec 2026), in `backend/services/vm_gpu.py`; each choice is off until chosen, and
machines made before keep exactly their devices and arguments:

- **A card's vBIOS.** Door op `vm.read_rom` `{vm_id, slot, user_id, password, code}`: on Kiboto OS,
  with the admin's password checked again by the root service, for a display-class card that is in
  the machine's own list, passes `check_pci`, is on `vfio-pci` and whose machine is off. It wakes the
  card (`power/control` on), writes `1` to `rom`, reads it, writes `0` and puts the power setting
  back, checks the file, and writes it into the machine's folder (`rom-01-00.0.rom`) through a
  directory opened without following links, owned by the web user. The reply carries no ROM bytes.
  Or an upload: `POST /api/vms/{id}/pci/{slot}/rom` (the body, at most 4 MB). Both are checked the
  same way: 16 KB to 4 MB, `55 AA` at the start (a file with a header before it is refused with
  where to cut), a `PCIR` structure, the image's own size within the file, and the card's maker.
  The entry is marked `rom` only by these routes; QEMU gets `romfile=` and a start without the
  file says so. `DELETE` goes back to the card's own. Each is audited (`vm.gpu_rom.*`).
- **All functions:** the card's other functions on its slot (HDMI audio) are handed to vfio-pci and
  given to the machine as one multifunction device: on q35 behind a `pcie-root-port` of its own,
  on i440fx at a fixed slot.
- **Primary GPU:** `x-vga=on` for a VGA-class card (0300), and `-vga none` instead of the emulated
  screen; the settings warn that the browser console shows no picture and the machine's card offers
  no screen.
- **Gaming PC:** preset `gaming` (Windows 11's, 4 processors, 8 GB, 128 GB), the card with all its
  functions, `windows_speed` on, and exactly one display card that `check_pci` allows. The picker
  reads the PCI page and shows a refused card with the page's reason. Sunshine and Moonlight are
  linked, never installed. Looking Glass is not offered.

None of it has run with a real second graphics card yet: the feature table keeps it "Being
checked" (OS_QUALIFICATION Q098).
