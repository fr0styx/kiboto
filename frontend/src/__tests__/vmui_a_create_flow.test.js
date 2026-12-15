/** VM redesign (vmui-a): one create flow from both doors, the full form's choices under "More options",
 *  names with spaces, and the installer folder the server names instead of a fixed Unraid path. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { vmState } from '../components/vm/state.js';
import { openVmCreateWizard } from '../components/vm/create-wizard.js';
import { openIsoManagerModal } from '../components/vm/iso-manager.js';
import { isoDir, nameOk } from '../components/vm/words.js';

const flush = () => new Promise((r) => setTimeout(r, 20));
const wiz = () => /** @type {HTMLElement} */ (document.getElementById('modal-vm-wizard'));
const q = (sel) => /** @type {HTMLInputElement} */ (wiz().querySelector(sel));
const click = (sel) => /** @type {HTMLElement} */ (wiz().querySelector(sel)).click();

const ISOS = [
  { name: 'My Distro 1.0.iso', path: '/mnt/tank/vms/isos/My Distro 1.0.iso', size_formatted: '2 GB' },
  { name: 'virtio-win.iso', path: '/mnt/tank/vms/isos/virtio-win.iso', size_formatted: '600 MB' },
];

function serve() {
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/vms/telemetry')
      return {
        iso_dir: '/mnt/tank/vms/isos',
        memory_budget: { safe_slider_max_gb: 12, total_host_ram_gb: 32 },
        cpu_capacity: { host_threads: 8 },
      };
    if (url.startsWith('/api/vms/isos')) return ISOS; // the ISO library adds ?with_disks=true
    if (url === '/api/vms/networks')
      return [
        { id: 'nat', kind: 'nat' },
        { id: 'br0', kind: 'home' },
      ];
    return [];
  });
  return vi.spyOn(api, 'post').mockResolvedValue({ id: 'vm-1a2b3c4d', name: 'x' });
}

describe('one create flow (VM redesign)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
    vmState.telemetry = null;
    vmState.isos = [];
    vmState.networks = [];
    vmState.list = [];
  });

  it('the full form\'s choices ride along from "More options", on the private network by default', async () => {
    const post = serve();
    openVmCreateWizard({ isoPath: ISOS[0].path });
    await flush();
    q('#vmx-wiz-name').value = 'Office PC 2';
    q('#vmx-wiz-name').dispatchEvent(new Event('input', { bubbles: true }));
    click('[data-wiz="next"]'); // to the size step
    click('[data-size="medium"]');
    /** @type {HTMLDetailsElement} */ (wiz().querySelector('[data-more]')).open = true;
    /** @type {HTMLInputElement} */ (wiz().querySelector('input[name="vmx-fw"][value="uefi"]')).checked = true;
    q('#vmx-wiz-tpm').checked = true;
    q('#vmx-wiz-secure').checked = true;
    q('#vmx-wiz-video').value = 'vga';
    q('#vmx-wiz-bus').value = 'sata';
    q('#vmx-wiz-driver').value = ISOS[1].path;
    q('#vmx-wiz-override').checked = true;
    click('[data-wiz="next"]'); // to the review
    click('[data-wiz="create"]');
    await vi.waitFor(() => expect(post).toHaveBeenCalled());
    const [url, body] = post.mock.calls[0];
    expect(url).toBe('/api/vms');
    expect(body).toMatchObject({
      name: 'Office PC 2',
      vcpus: 2,
      ram_gb: 4,
      disk_size_gb: 40,
      iso_path: ISOS[0].path,
      boot_order: 'iso',
      firmware: 'uefi',
      tpm_enabled: true,
      secure_boot: true,
      video_adapter: 'vga',
      disk_bus: 'sata',
      driver_iso_path: ISOS[1].path,
      override_limits: true,
      bridge: 'nat',
    });
  });

  it("Disc images' New machine opens the same flow on that disc, and names the real folder", async () => {
    serve();
    vmState.isos = ISOS;
    vmState.telemetry = null;
    document.body.innerHTML = '<div class="vmdi" id="vm-discs" hidden></div>';
    await openIsoManagerModal('local');
    await flush();
    const lib = /** @type {HTMLElement} */ (document.getElementById('vm-discs'));
    expect(lib.textContent).toContain('kept in /mnt/tank/vms/isos');
    expect(lib.textContent).not.toContain('/mnt/user/isos');
    expect(lib.querySelector('[data-disc$="virtio-win.iso"] [data-di="new"]')).toBeNull(); // drivers start nothing
    /** @type {HTMLElement} */ (lib.querySelector('[data-disc$="My Distro 1.0.iso"] [data-di="new"]')).click();
    await flush();
    expect(document.getElementById('modal-vm-create')).toBeNull(); // the old full form is gone
    expect(wiz()).not.toBeNull();
    expect(q('#vmx-wiz-iso').value).toBe(ISOS[0].path);
    expect(q('#vmx-wiz-name').value).toBe('My Distro 1.0');
  });

  it('names follow the server: spaces welcome, path and markup characters not', () => {
    expect(nameOk('Office PC 2')).toBe(true);
    expect(nameOk('  ok  ')).toBe(true);
    expect(nameOk('x')).toBe(false);
    expect(nameOk('a'.repeat(65))).toBe(false);
    for (const bad of ['a/b', 'a\\b', '<b>', 'say "hi"', 'tick`', 'tab\there']) expect(nameOk(bad)).toBe(false);
  });

  it('says the folder in words until the server names it', () => {
    expect(isoDir(null)).toBe('the installer folder');
    expect(isoDir({ iso_dir: '/srv/isos' })).toBe('/srv/isos');
  });
});
