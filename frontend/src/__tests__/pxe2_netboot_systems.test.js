// pxe-2 (ADR 0032, N2): Install on a PC, the catalog systems (netboot-systems.js inside netboot-app.js).
// The server says which systems a PC can get and whether each disc passed its distribution's signature
// check; the window shows it under the PC, starts a check and readies the PC for the chosen system.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), request: vi.fn() },
  ApiError: class extends Error {},
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/elevation-password.js', () => ({ askElevationPassword: vi.fn() }));

const { api } = await import('../api.js');
const N = await import('../components/netboot/netboot-app.js');
const S = await import('../components/netboot/netboot-systems.js');

const flush = async (n = 8) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const PC = { id: 'm_0123456789ab', name: 'Den laptop', mac: '52:54:00:12:34:56', firmware: 'uefi' };
const READY = {
  edition_ok: true,
  enabled: true,
  interface: 'enp3s0',
  prepare: { state: 'ready' },
  machines: [PC],
  jobs: [],
  look_until: 0,
  ports: [],
};
const row = (id, extra) => ({
  id,
  name: id,
  distribution: 'x',
  secure_boot: false,
  ram_gb: 3,
  downloaded: true,
  check: { state: 'none' },
  ready: false,
  ...extra,
});
const SYSTEMS = {
  systems: [
    row('debian-13', { secure_boot: true, ram_gb: 1, ready: true, check: { state: 'checked' } }),
    row('ubuntu-2604', { ram_gb: 5, ready: true, check: { state: 'checked' } }),
    row('fedora-45'),
    row('alpine-324', { downloaded: false }),
    row('arch', { check: { state: 'failed', error: 'The signature is not the distribution’s.' } }),
  ],
  others: ['TrueNAS'],
};

beforeEach(() => {
  api.get.mockImplementation((url) => Promise.resolve(url.endsWith('/systems') ? SYSTEMS : READY));
  api.post.mockResolvedValue({});
});

afterEach(() => {
  document.querySelector('#netboot-dialog')?.remove();
  vi.clearAllMocks();
});

describe('the words', () => {
  it('says how far a system is and what a started one loads', () => {
    expect(S.checkText(SYSTEMS.systems[1])).toBe('Ready to install');
    expect(S.checkText(SYSTEMS.systems[3])).toBe('Download it in Disc images first.');
    expect(S.checkText(row('x', { check: { state: 'checking', step: 'hashing' } }))).toContain('signed checksum');
    expect(S.checkText(row('x', { check: { state: 'checking', step: 'key' } }))).toContain('signature');
    expect(S.checkText(SYSTEMS.systems[4])).toContain('The check failed');
    expect(N.jobText({ state: 'started', what: { kind: 'catalog' }, fetched: ['a'], total: 3 })).toContain(
      'file 1 of 3'
    );
    expect(N.jobText({ state: 'started', what: { kind: 'catalog' }, fetched: [] })).toContain('shows its menu');
    expect(N.errorText({ error: 'netboot_unchecked', message: 'x' })).toBe('Check this system’s disc first.');
    expect(N.errorText({ error: 'netboot_check_busy', message: 'x' })).toContain('Another disc');
    expect(S.checking(SYSTEMS)).toBe(false);
    expect(S.checking({ systems: [row('x', { check: { state: 'checking' } })] })).toBe(true);
  });
});

describe('the systems under a PC', () => {
  it('lists them with their memory and Secure Boot hints, and only ready ones can be chosen', async () => {
    const dlg = await N.openNetboot();
    /** @type {HTMLButtonElement} */ (dlg.querySelector(`[data-nbs-open="${PC.id}"]`)).click();
    await flush();
    expect(api.get).toHaveBeenCalledWith('/api/netboot/systems');
    const rows = dlg.querySelectorAll('[data-nbs-row]');
    expect(rows).toHaveLength(5);
    const debian = dlg.querySelector('[data-nbs-row="debian-13"]');
    expect(debian?.textContent).toContain('at least 1 GB');
    expect(debian?.textContent).not.toContain('Secure Boot'); // Debian's signed starter
    expect(dlg.querySelector('[data-nbs-row="ubuntu-2604"]')?.textContent).toContain('Turn off Secure Boot');
    expect(dlg.querySelector('[data-nbs-row="alpine-324"] button')).toBeNull();
    expect(dlg.querySelector('[data-nbs-check="fedora-45"]')?.textContent).toBe('Check the disc');
    expect(dlg.querySelector('[data-nbs-check="arch"]')?.textContent).toBe('Check again');
    expect(dlg.querySelector('[data-nbs-row="arch"] .nbt-bad')?.textContent).toContain('not the distribution');
    expect(dlg.querySelectorAll('[data-nbs-arm]')).toHaveLength(2);
    expect(dlg.textContent).toContain('install from a USB stick');
  });

  it('starts a check and readies the PC for the chosen system', async () => {
    const dlg = await N.openNetboot();
    /** @type {HTMLButtonElement} */ (dlg.querySelector(`[data-nbs-open="${PC.id}"]`)).click();
    await flush();
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-nbs-check="fedora-45"]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/netboot/systems/fedora-45/check', {});
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-nbs-arm="ubuntu-2604"]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith(`/api/netboot/machines/${PC.id}/arm`, {
      what: 'catalog',
      ref: 'ubuntu-2604',
    });
    expect(dlg.querySelector('[data-nbs-row]')).toBeNull(); // closed once readied
  });

  it('closes again, and a BIOS PC gets no Secure Boot hint', async () => {
    api.get.mockImplementation((url) =>
      Promise.resolve(url.endsWith('/systems') ? SYSTEMS : { ...READY, machines: [{ ...PC, firmware: 'bios' }] })
    );
    const dlg = await N.openNetboot();
    /** @type {HTMLButtonElement} */ (dlg.querySelector(`[data-nbs-open="${PC.id}"]`)).click();
    await flush();
    expect(dlg.textContent).not.toContain('Turn off Secure Boot');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-nbs-close]')).click();
    expect(dlg.querySelector('[data-nbs-row]')).toBeNull();
  });
});
