# ADR 0014: USB devices for machines by a stable name, plugged in and out while they run

- **Status:** Proposed (VMs phase 3, design only; nothing here is built)
- **Date:** 2026-12-03
- **Decides:** how a USB device is named for a machine, how it follows re-plugs and port changes,
  and how it is attached to or taken from a running machine

## Problem

A machine's USB devices are stored as vendor and product id only. QEMU gets
`usb-host,vendorid=…,productid=…` (`vm_qemu.py:715-733`), the host door grants every device of that
model (`vm_passthrough.usb_nodes`), and a udev rule keeps the grant for a device made again
(`71-kiboto-vm-usb.rules`, `vm_passthrough.keep_usb_rule`). This breaks in three ways:

- **Two of the same model** (two Zigbee sticks, two identical UPS cables, two webcams): the
  machine may get either one, or both.
- **Attach while running**: devices are given only at start. Plugging a stick into a running
  Home Assistant machine means a restart. The USB controller is added only when the machine has
  USB devices at start (`vm_qemu.py:722`).
- **Nothing says what happened**: a device unplugged while its machine runs vanishes silently.

The device scan already reads the serial number (`vm_host.scan_host_usb_devices`,
`vm_host.py:477`) but nothing uses it.

## What others do

- **Proxmox:** pass a device by vendor/product or by port (`host=1-3.2`); hot-plug through its
  monitor; no serial matching.
- **Unraid:** checkboxes by vendor/product; the "USB Manager" plugin adds by-port, by-serial
  and hot-plug.
- **libvirt:** matches by vendor/product/bus/device; hot-plug with `attach-device`.

## Proposed design

### A stable name per device

Each stored device gets a **match** that Kiboto picks and shows:

1. **By serial number** when the device has one and no other plugged-in device of the same model
   shares it (cheap serial adapters often all report `0001`). Survives other ports and restarts.
2. **By port** (the sysfs port path, e.g. `3-1.4`) when there is no usable serial. Survives
   re-plugs into the same socket and restarts; the page says "keep it in this socket".
3. **By model** when it is the only one of its kind (today's behaviour), kept for old entries.

Stored per device: `vendor_id`, `product_id`, `serial`, `port`, `match`, `label` (the person's own
name, "Zigbee stick"), `auto_attach` (on by default for new entries).

### Resolving and attaching

- At start, Kiboto resolves each entry to the device plugged in **now** and gives QEMU that exact
  one: `usb-host,hostbus=B,hostport=P,id=usb-<key>` (QEMU then takes it back by itself after a
  re-plug into the same port). The door's grant (`vm.grant_devices`) gets the resolved node, not
  every node of the model.
- A machine always gets a USB controller (`qemu-xhci`), so devices can be added while it runs.
  Machines started before this change get one at their next start.
- **While running:** `POST /api/vms/{id}/usb/attach` `{key}` grants the node through the door, then
  QMP `device_add usb-host,hostbus=…,hostport=…,id=usb-<key>`. `…/usb/detach` sends `device_del`
  and waits for QEMU's `DEVICE_DELETED` event (`vm_engine.QmpEngine` already passes events on).

### Hot-plug

Kiboto watches USB arrivals and removals: kernel uevents for USB devices (readable without root),
with a light sysfs look every few seconds as a fallback. On arrival of a device whose entry has
`auto_attach` and whose machine runs, it attaches it (moved to another port: `device_del` of the
old id, `device_add` at the new port). On removal it notes "Zigbee stick unplugged" on the
machine's card. The udev rule moves from "every device of this model" to the exact device: by
serial (`ATTR{serial}`) or port (`KERNELS==`), so a second stick of the same model never gets
Kiboto's access by itself.

### Safety rules kept

Hubs are never passed (`bDeviceClass 09`), and a USB disk holding a pool's drives is refused
(`vm_usb_pool_disk`, `vm_passthrough.grant_here`). A device another running machine has is
refused for this one ("in use by Home Assistant"). The NAS's own UPS cable shows "used by the NAS"
(`usb_nas_use`) with a confirmation, as now.

### UI

The machine's Edit → USB: the plugged-in devices with label, match ("by serial", "by port: keep it
in this socket"), and a switch "Attach when plugged in". On the running machine's card: the
devices with Attach / Detach. The device list of the phase 2 "pick your Zigbee stick" step uses
the same names.

## Safety and privacy

- Behaviour changes only for machines whose devices are edited; old entries keep matching by
  model until changed (or converted on a person's yes).
- Root work only through the host door; granting one exact device is narrower than today.
- Watching USB events reads sysfs and kernel events only: nothing touches the pools or wakes
  drives.
- No password beyond the confirmation: handing a USB device (not a disk of a pool) to a machine is
  not root-equivalent on the host.

## Editions

- **Kiboto OS:** everything above.
- **Companion:** the container sees `/dev/bus/usb` only as the host passed it in; hot-plug needs
  the host to allow new device nodes (a device rule for USB, major 189). Without it, attach works
  only for devices present when the container started, and the page says so.

## Effort

**M** (matching and resolution S, QMP attach/detach S, watcher and udev rule M, UI S).

## Risks

- Serial numbers that repeat across units. Mitigation: uniqueness checked each time; falls back
  to port with a note.
- Guests that dislike surprise removal. Mitigation: Detach is offered first; removal is shown.
- Port paths change with a new hub. Mitigation: the device shows "not found; plugged in
  elsewhere?" with a one-click re-match.

## What to test on a VM

- Nested KVM with two emulated USB serial devices of the same model and different serials: each
  of two machines gets the right one.
- Same model, same serial: falls back to port; swapping sockets swaps devices, as the page warns.
- Unplug and re-plug (QMP on the outer VM, `device_del`/`device_add`) while the inner machine runs:
  it gets the device back without a restart; the card notes the removal.
- Attach and Detach buttons on a running Debian guest (`lsusb` inside).
- The udev rule grants only the chosen device.

## Open questions for the owner

1. Should old entries (by model) be converted by themselves at the next start when the match is
   unambiguous, or only on a person's yes?
2. Is "Attach when plugged in" right as on by default for new entries?
