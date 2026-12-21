// pxe-1 (ADR 0032): Install on a PC, the window (netboot-app.js). The server decides who is answered and
// when; the window draws what it says, asks for the password when the server does, and sends the choices.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), request: vi.fn() },
  ApiError: class extends Error {},
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/elevation-password.js', () => ({ askElevationPassword: vi.fn() }));

const { api } = await import('../api.js');
const { showConfirmToast } = await import('../toast.js');
const { askElevationPassword } = await import('../components/elevation-password.js');
const N = await import('../components/netboot/netboot-app.js');

const flush = async (n = 6) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const NOW = 1797828000;
const PORTS = [{ interface: 'enp3s0', address: '192.0.2.10', network: '192.0.2.0/24' }];
const PC = { id: 'm_0123456789ab', name: 'Den laptop', mac: '52:54:00:12:34:56', firmware: 'uefi' };
const READY = {
  edition_ok: true,
  enabled: true,
  interface: 'enp3s0',
  prepare: { state: 'ready' },
  machines: [PC],
  jobs: [],
  look_until: 0,
  ports: PORTS,
};

beforeEach(() => {
  vi.spyOn(Date, 'now').mockReturnValue(NOW * 1000); // the clock stands still
});

afterEach(() => {
  document.querySelector('#netboot-dialog')?.remove();
  vi.clearAllMocks();
  vi.mocked(Date.now).mockRestore();
});

describe('the words', () => {
  it('says how long is left, what a PC is doing and what it was', () => {
    expect(N.leftText(NOW + 1799, NOW)).toBe('29:59');
    expect(N.leftText(NOW - 5, NOW)).toBe('0:00');
    expect(N.jobText({ state: 'armed', expires_at: NOW + 600 }, NOW)).toBe(
      'Ready. Start the PC from the network within 10:00.'
    );
    expect(N.jobText({ state: 'started', fetched: ['linux'] }, NOW)).toContain('1 of 3');
    expect(N.jobText({ state: 'started', fetched: [] }, NOW)).toBe('Started. The PC shows its menu now.');
    expect(N.endedText({ state: 'expired' })).toBe('Not started in time');
    expect(N.firmwareText('bios')).toBe('BIOS (legacy)');
    expect(N.errorText({ error: 'netboot_busy', message: 'x' })).toBe('This PC already has a job. Stop it first.');
    expect(N.errorText({ error: 'other', message: 'Server words' })).toBe('Server words');
  });
});

describe('the window', () => {
  it('says not yet on the Companion', () => {
    const body = N.bodyHtml({ edition_ok: false, enabled: false });
    expect(String(body)).toContain('not available in Kiboto Companion yet');
    expect(String(body)).not.toContain('data-nbt-on');
  });

  it('is off by default and turns on for the chosen port, asking for the password', async () => {
    api.get.mockResolvedValue({ edition_ok: true, enabled: false, ports: PORTS, prepare: {}, machines: [], jobs: [] });
    const err = Object.assign(new Error('Confirm with your password.'), {
      error: 'netboot_password_needed',
      body: { code_needed: false },
    });
    api.post.mockRejectedValueOnce(err);
    askElevationPassword.mockImplementation((info, attempt) => attempt({ current_password: 'pw', mfa_code: '' }));
    api.post.mockResolvedValueOnce({ enabled: true });
    const dlg = await N.openNetboot();
    expect(dlg.textContent).toContain('about 55 MB');
    expect(dlg.querySelector('option')?.textContent).toContain('enp3s0');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-nbt-on]')).click();
    await flush();
    expect(api.post).toHaveBeenNthCalledWith(1, '/api/netboot/enable', { interface: 'enp3s0' });
    expect(api.post).toHaveBeenNthCalledWith(2, '/api/netboot/enable', {
      interface: 'enp3s0',
      current_password: 'pw',
      mfa_code: '',
    });
  });

  it('lists the PCs, readies one and stops it', async () => {
    api.get.mockResolvedValue(READY);
    api.post.mockResolvedValue({});
    const dlg = await N.openNetboot();
    expect(dlg.textContent).toContain('Den laptop');
    expect(dlg.textContent).toContain('52:54:00:12:34:56');
    /** @type {HTMLButtonElement} */ (dlg.querySelector(`[data-nbt-arm="${PC.id}"]`)).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith(`/api/netboot/machines/${PC.id}/arm`, { what: 'kiboto_os' });
    api.get.mockResolvedValue({
      ...READY,
      jobs: [{ id: 'j_1', machine: PC.id, state: 'armed', expires_at: NOW + 1700 }],
    });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-nbt-close]')).click();
    const again = await N.openNetboot();
    expect(again.querySelector('.nbt-live')?.textContent).toContain('Ready. Start the PC from the network');
    expect(again.querySelector(`[data-nbt-arm="${PC.id}"]`)).toBeNull();
    /** @type {HTMLButtonElement} */ (again.querySelector(`[data-nbt-stop="${PC.id}"]`)).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith(`/api/netboot/machines/${PC.id}/stop`, {});
  });

  it('adds a PC that asked while looking, with the firmware it said', async () => {
    api.get.mockResolvedValue({
      ...READY,
      look_until: NOW + 200,
      seen: [{ mac: '52:54:00:aa:bb:cc', firmware: 'bios', at: 1, known: false }],
    });
    api.post.mockResolvedValue({});
    const dlg = await N.openNetboot();
    expect(dlg.textContent).toContain('Looking for PCs for');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-nbt-take]')).click();
    const form = /** @type {HTMLFormElement} */ (dlg.querySelector('[data-nbt-add]'));
    expect(/** @type {HTMLInputElement} */ (form.elements.namedItem('mac')).value).toBe('52:54:00:aa:bb:cc');
    /** @type {HTMLInputElement} */ (form.elements.namedItem('name')).value = 'Sam desk';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/netboot/machines', {
      name: 'Sam desk',
      mac: '52:54:00:aa:bb:cc',
      firmware: 'bios',
    });
  });

  it('asks before turning off, and shows a refusal in words', async () => {
    api.get.mockResolvedValue(READY);
    const dlg = await N.openNetboot();
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-nbt-off]')).click();
    expect(showConfirmToast).toHaveBeenCalled();
    api.post.mockRejectedValueOnce(Object.assign(new Error('x'), { error: 'netboot_failed' }));
    showConfirmToast.mock.calls[0][2]();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/netboot/disable', {});
    expect(dlg.querySelector('.nbt-bad[role="alert"]')?.textContent).toContain('did not start');
  });
});
