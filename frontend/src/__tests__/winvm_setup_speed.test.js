/** Windows machines: Install Windows for me in the new machine's details (win-setup.js) and the
 *  speed settings' switch and Turn on hint (win-speed.js). */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { openVmCreateWizard, plannedSteps, stepProblem, newWizardState } from '../components/vm/create-wizard.js';
import { createPayload } from '../components/vm/create-choices.js';
import {
  browserLocale,
  newWinSetup,
  readWinSetup,
  winSetupHtml,
  winSetupPayload,
  winSetupProblem,
} from '../components/vm/win-setup.js';
import { speedHintHtml, speedOff, speedSwitchHtml, turnOnSpeed } from '../components/vm/win-speed.js';
import { editExtraHtml, editExtraPayload } from '../components/vm/edit-extra.js';
import { changeWords } from '../components/vm/pending.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const CATALOG = [
  { id: 'virtio-win', name: 'VirtIO drivers', category: 'drivers', downloaded: true },
  { id: 'win11', name: 'Windows 11', category: 'windows', guided_url: 'https://example.invalid/win11' },
];
const ISOS = [{ name: 'Win11_x64.iso', path: '/isos/Win11_x64.iso', size_formatted: '5 GB' }];
const GOOD = {
  on: true,
  user: 'sam',
  password: 'longenough',
  edition: 'pro',
  language: 'en-US',
  region: 'de-DE',
  keyboard: 'de-DE',
  key: '',
};

function mockServer() {
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/catalog') return CATALOG;
    if (url === '/api/vms/isos') return ISOS;
    if (url === '/api/vms/networks') return [{ id: 'nat' }];
    return [];
  });
  api.post.mockImplementation(async (url) => {
    if (url.startsWith('/api/vms/catalog/'))
      return { status: 'already_present', path: `/isos/${url.split('/')[4]}.iso` };
    if (url === '/api/vms') return { id: 'vm-new' };
    return {};
  });
}

const wiz = () => document.getElementById('modal-vm-wizard');
const click = (sel) => wiz().querySelector(sel).click();
const fill = (sel, value) => {
  const el = wiz().querySelector(sel);
  el.value = value;
  el.dispatchEvent(new Event('input', { bubbles: true }));
};

describe('Install Windows for me', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    vmState.list = [];
    vmState.networks = [];
    vmState.telemetry = { cpu_capacity: { host_threads: 4 }, memory_budget: { safe_slider_max_gb: 8 } };
    vmState.reload = vi.fn();
    mockServer();
  });

  it('is off by default and sends nothing then', () => {
    const s = newWizardState();
    expect(s.win.on).toBe(false);
    s.choice = 'windows';
    s.isoPath = '/isos/Win11_x64.iso';
    expect(createPayload(s).windows_setup).toBeUndefined();
    expect(plannedSteps(s).join(' ')).not.toContain('Install Windows by itself');
    document.body.innerHTML = `<div id="r">${winSetupHtml(s.win)}</div>`;
    expect(document.getElementById('vmx-win-auto').checked).toBe(false);
    expect(document.getElementById('vmx-win-setup').hidden).toBe(true);
  });

  it('reads the language from the browser, else en-US', () => {
    expect(browserLocale('de-DE')).toBe('de-DE');
    expect(browserLocale('fr_fr')).toBe('fr-FR');
    expect(browserLocale('de')).toBe('en-US');
    expect(browserLocale('')).toBe('en-US');
    expect(newWinSetup('es-ES')).toMatchObject({
      language: 'es-ES',
      region: 'es-ES',
      keyboard: 'es-ES',
      edition: 'pro',
    });
  });

  it('checks the fields as the server does', () => {
    expect(winSetupProblem({ ...GOOD, on: false, user: '' })).toBe('');
    expect(winSetupProblem(GOOD)).toBe('');
    expect(winSetupProblem({ ...GOOD, user: 'Administrator' })).toContain('user name');
    expect(winSetupProblem({ ...GOOD, user: 'sam</Name>' })).toContain('user name');
    expect(winSetupProblem({ ...GOOD, user: 'sam.' })).toContain('user name');
    expect(winSetupProblem({ ...GOOD, password: 'short' })).toContain('password');
    expect(winSetupProblem({ ...GOOD, region: 'germany' })).toContain('en-US');
    expect(winSetupProblem({ ...GOOD, keyboard: '0407:00000407' })).toBe('');
    expect(winSetupProblem({ ...GOOD, keyboard: 'qwertz' })).toContain('keyboard');
    expect(winSetupProblem({ ...GOOD, key: 'ABCDE' })).toContain('product key');
    expect(winSetupProblem({ ...GOOD, key: 'ABCDE-12345-FGHIJ-67890-KLMNO' })).toBe('');
  });

  it('sends the settings, and a product key only when one is typed', () => {
    expect(winSetupPayload({ ...GOOD, on: false })).toBeNull();
    expect(winSetupPayload(GOOD)).toEqual({
      user: 'sam',
      password: 'longenough',
      edition: 'pro',
      language: 'en-US',
      region: 'de-DE',
      keyboard: 'de-DE',
    });
    expect(winSetupPayload({ ...GOOD, key: 'ABCDE-12345-FGHIJ-67890-KLMNO' }).product_key).toBe(
      'ABCDE-12345-FGHIJ-67890-KLMNO'
    );
    const s = newWizardState();
    s.choice = 'cloud';
    s.win = { ...GOOD };
    expect(createPayload(s).windows_setup).toBeUndefined(); // only for the Windows choice
  });

  it('reads the fields back, the key in capitals', () => {
    const w = newWinSetup('en-US');
    document.body.innerHTML = `<div id="r">${winSetupHtml(w)}</div>`;
    const r = document.getElementById('r');
    r.querySelector('#vmx-win-auto').checked = true;
    r.querySelector('#vmx-win-user').value = ' sam ';
    r.querySelector('#vmx-win-pass').value = 'longenough';
    r.querySelector('#vmx-win-edition').value = 'home';
    r.querySelector('#vmx-win-key').value = 'abcde-12345-fghij-67890-klmno';
    readWinSetup(r, w);
    expect(w).toMatchObject({ on: true, user: 'sam', edition: 'home', key: 'ABCDE-12345-FGHIJ-67890-KLMNO' });
  });

  it('in the wizard: ticked, it shows its fields, stops on a missing password and sends windows_setup', async () => {
    openVmCreateWizard();
    await flush();
    click('[data-choice="windows"]');
    click('[data-wiz="next"]');
    const box = wiz().querySelector('#vmx-win-auto');
    expect(box.checked).toBe(false);
    expect(wiz().querySelector('#vmx-win-setup').hidden).toBe(true);
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    expect(wiz().querySelector('#vmx-win-setup').hidden).toBe(false);
    expect(wiz().querySelector('#vmx-win-setup').textContent).toContain('Microsoft changes Windows Setup');
    fill('#vmx-win-user', 'sam');
    click('[data-wiz="next"]');
    expect(wiz().dataset.step).toBe('2');
    expect(wiz().querySelector('.vmx-wiz-problem').textContent).toBe('Use a password of 8 characters or more.');
    fill('#vmx-win-pass', 'longenough');
    fill('#vmx-win-lang', 'en-US');
    fill('#vmx-win-region', 'de-DE');
    fill('#vmx-win-kbd', 'de-DE');
    click('[data-wiz="next"]');
    expect(wiz().dataset.step).toBe('3');
    click('[data-wiz="next"]');
    expect(wiz().textContent).toContain('Install Windows by itself, then the guest tools at the first sign-in');
    click('[data-wiz="create"]');
    await vi.waitFor(() => expect(api.post.mock.calls.some((c) => c[0] === '/api/vms')).toBe(true));
    const body = api.post.mock.calls.find((c) => c[0] === '/api/vms')[1];
    expect(body).toMatchObject({
      os_family: 'windows',
      driver_iso_path: '/isos/virtio-win.iso',
      windows_setup: { user: 'sam', password: 'longenough', edition: 'pro', region: 'de-DE', keyboard: 'de-DE' },
    });
    expect(body.windows_setup.product_key).toBeUndefined();
  });

  it('a stepProblem for Windows names the setup fields only when ticked', () => {
    const s = newWizardState();
    Object.assign(s, { step: 2, choice: 'windows', isoPath: '/isos/w.iso', name: 'Den PC' });
    expect(stepProblem(s)).toBe('');
    s.win = { ...GOOD, password: '' };
    expect(stepProblem(s)).toBe('Use a password of 8 characters or more.');
  });
});

describe('Windows speed settings', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    vmState.reload = vi.fn();
  });

  it('hints Turn on only on a Windows machine made before them, for those who may change it', () => {
    expect(speedOff({ os_family: 'windows' })).toBe(true);
    expect(speedOff({ os_family: 'windows', windows_speed: true })).toBe(false);
    expect(speedOff({ os_family: 'windows', windows_speed: false })).toBe(false); // turned off by hand: no nagging
    expect(speedOff({ os_family: 'linux' })).toBe(false);
    expect(String(speedHintHtml({ os_family: 'windows' }, true))).toContain('data-win-speed');
    expect(String(speedHintHtml({ os_family: 'windows' }, false))).toBe('');
    expect(String(speedHintHtml({ os_family: 'windows', windows_speed: true }, true))).toBe('');
  });

  it('Turn on saves the setting and redraws', async () => {
    api.put.mockResolvedValue({});
    document.body.innerHTML = '<button id="b"></button>';
    await turnOnSpeed('vm 1', document.getElementById('b'));
    expect(api.put).toHaveBeenCalledWith('/api/vms/vm%201', { windows_speed: true });
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('next start'), 'success');
    expect(vmState.reload).toHaveBeenCalled();
    api.put.mockRejectedValue(new Error('Refused.'));
    await turnOnSpeed('vm1', document.getElementById('b'));
    expect(showToast).toHaveBeenCalledWith('Refused.', 'error');
    expect(document.getElementById('b').hasAttribute('disabled')).toBe(false);
  });

  it('the settings switch is there for Windows only and goes into the save', () => {
    expect(String(speedSwitchHtml({ os_family: 'linux' }))).toBe('');
    document.body.innerHTML = `<div id="m">${editExtraHtml({ firmware: 'uefi', os_family: 'windows' })}</div>`;
    const m = document.getElementById('m');
    const box = m.querySelector('#vm-edit-win-speed');
    expect(box.checked).toBe(false);
    box.checked = true;
    expect(editExtraPayload(m).windows_speed).toBe(true);
    document.body.innerHTML = `<div id="m">${editExtraHtml({ firmware: 'uefi', os_family: 'linux' })}</div>`;
    expect(editExtraPayload(document.getElementById('m')).windows_speed).toBeUndefined();
  });

  it('a change waiting for a restart is said in words', () => {
    expect(changeWords({ key: 'windows_speed', was: false, now: true })).toBe('the Windows speed settings changed');
  });
});
