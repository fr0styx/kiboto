/**
 * The new-machine wizard's rules (VM rebuild): the six things to run, which catalog entries each
 * offers, the sizes each starts with, and the request the answers make. No DOM here, so the rules
 * are tested on their own.
 */
import { loadTexts, t } from '../../i18n.js';
import { winSetupPayload } from './win-setup.js';
import { roleProblem, rolePayload } from './cloud-roles.js';
import { routerAdapters, routerCardText, routerCards, routerName } from './create-router.js';
// the new-machine wizard's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('vmnew');

export const CHOICE_IDS = ['download', 'windows', 'cloud', 'haos', 'own', 'import', 'android', 'router'];

/** The six first choices, in words. */
export function choiceCards() {
  return [
    {
      id: 'download',
      title: t('vmx.ch_download', 'Download for me'),
      desc: t(
        'vmx.ch_download_d',
        'Ubuntu, Debian, Fedora, Alpine, OpenWRT or TrueNAS: Kiboto downloads and checks the installer.'
      ),
    },
    {
      id: 'windows',
      title: t('vmx.ch_windows', 'Windows 11'),
      desc: t(
        'vmx.ch_windows_d',
        'Kiboto sets up UEFI, Secure Boot, the security chip and the driver disc. You download Windows from Microsoft.'
      ),
    },
    {
      id: 'cloud',
      title: t('vmx.ch_cloud', 'Ready-made cloud image'),
      desc: t(
        'vmx.ch_cloud_d',
        'A Linux that is already installed: give a user name and your SSH key, and it is ready in about a minute.'
      ),
    },
    {
      id: 'haos',
      title: t('vmx.ch_haos', 'Home Assistant'),
      desc: t('vmx.ch_haos_d', 'Home Assistant OS in one click, with your Zigbee or Z-Wave stick passed through.'),
    },
    {
      id: 'own',
      title: t('vmx.ch_own', 'My own ISO or disk'),
      desc: t('vmx.ch_own_d', 'An installer or a disk file you already put in the installer folder.'),
    },
    {
      id: 'android',
      title: t('vmand.name', 'Android'),
      desc: t(
        'vmand.card_d',
        'Android-x86, BlissOS or similar from a disc you bring. Kiboto sets up UEFI, a SATA disk and a tablet pointer.'
      ),
    },
    {
      id: 'router',
      title: routerName(),
      desc: routerCardText(),
    },
    {
      id: 'import',
      title: t('vmx.ch_import', 'Import a VM'),
      desc: t(
        'vmx.ch_import_d',
        'A machine from VMware, VirtualBox, Hyper-V or Proxmox: OVA, vmdk, vdi, vhdx or qcow2.'
      ),
    },
  ];
}

const isHaos = (e) => e?.id === 'haos' || /home assistant/i.test(String(e?.distribution || e?.name || ''));
const isCloud = (e) => e?.kind === 'cloud' || e?.category === 'cloud' || !!e?.cloud_init;
const isWindowsEntry = (e) => !!e?.guided_url || e?.category === 'windows';
const isDrivers = (e) => e?.category === 'drivers' || e?.id === 'virtio-win';

/**
 * The catalog entries a choice offers.
 * @param {string} choice
 * @param {any[]} catalog
 */
export function catalogFor(choice, catalog) {
  const list = Array.isArray(catalog) ? catalog.filter(Boolean) : [];
  if (choice === 'haos') return list.filter(isHaos);
  if (choice === 'cloud') return list.filter(isCloud);
  if (choice === 'windows') return list.filter(isWindowsEntry);
  if (choice === 'download')
    return list.filter((e) => !isHaos(e) && !isCloud(e) && !isWindowsEntry(e) && !isDrivers(e));
  return [];
}

/** The driver disc entry (virtio-win), if the catalog has it. */
export const driverEntry = (catalog) => (Array.isArray(catalog) ? catalog.find(isDrivers) : null) || null;

/** True for a file that is a disk rather than an installer. */
export const isDiskFile = (name) => /\.(qcow2|img|raw|vmdk|vdi|vhdx?)(\.xz)?$/i.test(String(name || ''));

/** Files that Import takes. */
export const IMPORT_RE = /\.(ova|ovf|vmdk|vdi|vhdx|vhd|qcow2|img)$/i;

/**
 * The sizes and hardware a choice starts with.
 * @param {string} choice
 * @param {any} [entry] the chosen catalog entry
 */
export function defaultsFor(choice, entry = null) {
  const spec = entry?.recommended_specs || {};
  const base = {
    os_family: 'linux',
    vcpus: Math.max(2, Number(spec.min_vcpus) || 0),
    ram_gb: Math.max(2, Number(spec.min_ram_gb) || 0),
    disk_size_gb: Math.max(32, Number(spec.min_disk_gb) || 0),
    firmware: 'seabios',
    tpm_enabled: false,
    secure_boot: false,
    disk_bus: 'virtio',
    video_adapter: 'virtio-gpu',
    boot_order: 'iso',
  };
  if (choice === 'windows') {
    return {
      ...base,
      os_family: 'windows',
      vcpus: 4,
      ram_gb: 8,
      disk_size_gb: 80,
      firmware: 'uefi',
      tpm_enabled: true,
      secure_boot: true,
      video_adapter: 'vga',
    };
  }
  if (choice === 'haos')
    return { ...base, vcpus: 2, ram_gb: 4, disk_size_gb: 32, firmware: 'uefi', boot_order: 'disk' };
  // Android-x86 and BlissOS: every installer sees a SATA disk; the virtio screen keeps a VGA fallback
  if (choice === 'android')
    return { ...base, vcpus: 2, ram_gb: 4, disk_size_gb: 32, firmware: 'uefi', disk_bus: 'sata' };
  // a router (OPNsense, pfSense): FreeBSD, the plain screen its console uses, 2 CPU, 4 GB, 20 GB
  if (choice === 'router')
    return { ...base, os_family: 'bsd', vcpus: 2, ram_gb: 4, disk_size_gb: 20, video_adapter: 'vga' };
  if (choice === 'cloud')
    return {
      ...base,
      vcpus: 2,
      ram_gb: 2,
      disk_size_gb: 20,
      firmware: 'uefi',
      boot_order: 'disk',
      video_adapter: 'none',
    };
  if (choice === 'import') return { ...base, boot_order: 'disk' };
  if (/openwrt/i.test(String(entry?.id || entry?.name || ''))) {
    return { ...base, vcpus: 1, ram_gb: 0.5, disk_size_gb: 5, boot_order: 'disk', video_adapter: 'none' };
  }
  if (entry?.category === 'storage') return { ...base, ram_gb: Math.max(8, base.ram_gb) };
  // what the catalog asks for: UEFI (Omarchy, Pop!_OS), a SATA disk for a system without virtio (Haiku)
  if (entry?.firmware === 'uefi') base.firmware = 'uefi';
  if (spec.recommended_bus === 'sata') base.disk_bus = 'sata';
  return base;
}

/** Keeps sizes inside what this NAS has: threads and the safe memory limit. */
export function fitToHost(d, telemetry) {
  const threads = Number(telemetry?.cpu_capacity?.host_threads) || 0;
  const ramMax = Number(telemetry?.memory_budget?.safe_slider_max_gb) || 0;
  return {
    ...d,
    vcpus: threads ? Math.min(d.vcpus, threads) : d.vcpus,
    ram_gb: ramMax ? Math.max(0.5, Math.min(d.ram_gb, ramMax)) : d.ram_gb,
  };
}

/**
 * A readable name the server takes, from any text: "Home Assistant" stays "Home Assistant", a file loses its
 * extension; the server refuses only / \\ < > " and ` (spaces are fine), so those become spaces. A taken name gets " 2".
 */
export function suggestName(text, taken = []) {
  const stem =
    String(text || '')
      .replace(/\.(iso|ova|ovf|qcow2|img|vmdk|vdi|vhdx?|xz)$/gi, '')
      .replace(/[/\\<>"`]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 60)
      .trim() || 'Virtual machine';
  const used = new Set(taken);
  let name = stem.length >= 2 ? stem : `${stem} VM`;
  for (let i = 2; used.has(name); i += 1) name = `${stem} ${i}`;
  return name;
}

/** The SSH keys from a pasted block: one per line, blank lines and comments dropped. */
export function sshKeysFrom(text) {
  return String(text || '')
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l && !l.startsWith('#'));
}

/** True for "192.168.1.50/24". */
export const isCidr = (s) =>
  /^(\d{1,3})(\.\d{1,3}){3}\/(\d|[12]\d|3[0-2])$/.test(String(s || '').trim()) &&
  String(s)
    .split('/')[0]
    .split('.')
    .every((n) => Number(n) <= 255);
/** True for "192.168.1.1". */
export const isIp = (s) =>
  /^(\d{1,3})(\.\d{1,3}){3}$/.test(String(s || '').trim()) &&
  String(s)
    .split('.')
    .every((n) => Number(n) <= 255);

/**
 * What is wrong with the cloud-init answers, or "".
 * @param {{ user: string, keys: string[], password: string, address: string, gateway: string, role?: any }} c
 */
export function cloudProblem(c) {
  if (!/^[a-z_][a-z0-9_-]{0,31}$/.test(c.user || ''))
    return t('vmx.ci_bad_user', 'Use a user name in small letters, like "anna".');
  if (!c.keys.length && !c.password) return t('vmx.ci_need_key', 'Give an SSH key or a password, so you can sign in.');
  if (c.keys.some((k) => !/^(ssh-(ed25519|rsa|dss)|ecdsa-sha2-\S+|sk-\S+)\s+\S+/.test(k)))
    return t('vmx.ci_bad_key', 'One of the lines is not an SSH public key (it starts with ssh-ed25519 or ssh-rsa).');
  if (c.address && !isCidr(c.address))
    return t('vmx.ci_bad_ip', 'Write the address with its size, like 192.168.1.50/24.');
  if (c.address && c.gateway && !isIp(c.gateway))
    return t('vmx.ci_bad_gw', 'Write the router address like 192.168.1.1.');
  return roleProblem(c.role, c);
}

/** USB devices that look like a Zigbee or Z-Wave stick (by maker, chip or name). */
export function looksLikeRadioStick(d) {
  if (d?.radio) return true; // the server knows it by its ids (usb-picker)
  const text = `${d?.description || ''} ${d?.product || ''} ${d?.manufacturer || ''}`.toLowerCase();
  const id = `${String(d?.vendor_id || '').toLowerCase()}:${String(d?.product_id || '').toLowerCase()}`;
  const known = [
    '10c4:ea60',
    '1a86:55d4',
    '1a86:7523',
    '0451:16a8',
    '1cf1:0030',
    '0658:0200',
    '10c4:8a2a',
    '303a:4001',
  ];
  return (
    known.includes(id) ||
    /zigbee|z-wave|zwave|conbee|sonoff|skyconnect|sky connect|cc2652|cc2531|aeotec|zooz|nabu casa|home assistant connect/.test(
      text
    )
  );
}

/**
 * The POST /api/vms request the wizard's answers make.
 * @param {any} s the wizard's state
 */
export function createPayload(s) {
  const d = s.hw;
  const disk = !!s.diskImagePath;
  const body = {
    name: s.name,
    os_family: d.os_family,
    vcpus: d.vcpus,
    ram_gb: d.ram_gb,
    disk_size_gb: d.disk_size_gb,
    disk_format: 'qcow2',
    disk_bus: s.choice === 'windows' && s.sata ? 'sata' : d.disk_bus,
    iso_path: disk ? null : s.isoPath || null,
    disk_image_path: disk ? s.diskImagePath : null,
    driver_iso_path: s.driverIsoPath || null,
    boot_order: disk || !s.isoPath ? 'disk' : 'iso',
    firmware: d.firmware,
    tpm_enabled: d.tpm_enabled,
    secure_boot: d.secure_boot,
    video_adapter: d.video_adapter,
    display_adapter: d.video_adapter,
    bridge: s.network || 'nat',
    autostart: !!s.autostart,
    override_limits: !!d.override, // "More options": more memory than the safe limit
    host_shares: (s.shares || []).map((sh) => ({
      host_path: sh.path,
      mount_tag: sh.tag || sh.name,
      driver: sh.method === 'virtiofs' ? 'virtiofs' : '9p', // the way the server said a new machine shares them
      mode: 'rw',
      readonly: false,
    })),
    usb_passthrough: s.usb || [],
    secondary_disks: [],
  };
  if (s.catalogId) body.catalog_id = s.catalogId;
  if (s.choice === 'android') body.preset = 'android'; // the server adds the tablet pointer (vm_presets)
  const winSetup = s.choice === 'windows' ? winSetupPayload(s.win) : null;
  if (winSetup) body.windows_setup = winSetup; // Install Windows for me (vm_unattend)
  if (s.choice === 'router' && s.router) {
    // LAN and WAN (vm_presets' router: two networks, first in the start order)
    body.preset = 'router';
    body.adapters = routerAdapters(s.router);
    body.bridge = body.adapters[0].bridge;
    body.pci_passthrough = routerCards(s.router);
  }
  if (s.choice === 'cloud' && s.cloud) {
    const ci = { user: s.cloud.user, ssh_keys: s.cloud.keys };
    if (s.cloud.password) ci.password = s.cloud.password;
    if (s.cloud.address) ci.static_ip = { address: s.cloud.address, gateway: s.cloud.gateway || null };
    const role = rolePayload(s.cloud.role); // none: left out, as before roles
    if (role) ci.role = role;
    body.cloud_init = ci;
  }
  return body;
}
