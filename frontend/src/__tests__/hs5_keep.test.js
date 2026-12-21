// hs-5: the own remote access server's copy in the settings backup and its pinned update. The lines
// of headscale-keep.js, their place in the setup window's server step and on the card, and Update,
// with the API stubbed.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn() },
  auth: { getPageKey: () => 'pk-1' },
  PAGE_KEY_HEADER: 'X-Kiboto-Page',
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/elevation-password.js', () => ({ withElevationPassword: (fn) => fn({}) }));
vi.mock('qrcode', () => ({ default: { toString: vi.fn(async () => '<svg data-qr="1"></svg>') } }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import * as hk from '../components/headscale-keep.js';
import * as hs from '../components/headscale-setup.js';

const NAME = 'home.duckdns.org';
const ON = {
  state: 'running',
  enabled: true,
  hostname: NAME,
  cert: {},
  version: '0.29.8',
  running_version: '0.29.7',
  update: true,
  upgrade: {},
  copy: { at: 0, error: '' },
  restore_error: '',
};

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = undefined;
});

const draw = (s) => {
  const div = document.createElement('div');
  div.innerHTML = hk.keepHtml(s);
  return div;
};

describe('the copy and update lines', () => {
  it('say nothing while the server is off', () => {
    expect(hk.keepHtml(null)).toBe('');
    expect(hk.keepHtml({ state: 'off', enabled: false })).toBe('');
    expect(hk.cardNote(null)).toBe('') && expect(hk.cardNote({ update: false })).toBe('');
  });

  it('offer the update with both versions and say the server goes back by itself', () => {
    const div = draw(ON);
    expect(div.querySelector('[data-hsk-update]')?.textContent).toContain('Headscale 0.29.8 is ready');
    expect(div.textContent).toContain('runs 0.29.7') && expect(div.textContent).toContain('goes back by itself');
    expect(div.querySelector('[data-hs="update"]')?.textContent).toContain('Update the server');
    expect(draw({ ...ON, update: false }).querySelector('[data-hs="update"]')).toBe(null);
    expect(hk.cardNote(ON)).toContain('open setup');
  });

  it('tell how the last update went, and why it went back', () => {
    expect(hk.upgradeWords({})).toBe('');
    expect(hk.upgradeWords({ from: '0.29.7', to: '0.29.8', at: 5, error: '' })).toContain(
      'Updated from Headscale 0.29.7 to 0.29.8'
    );
    const back = { from: '0.29.7', to: '0.29.8', at: 5, error: 'It stopped (exit code 1).', back: true };
    const div = draw({ ...ON, upgrade: back });
    const line = div.querySelector('[data-hsk-upgrade]');
    expect(line?.getAttribute('role')).toBe('alert');
    expect(line?.textContent).toContain('went back to 0.29.7. It stopped (exit code 1).');
    expect(hk.upgradeWords({ ...back, back: false })).toContain('did not work either');
    const done = draw({ ...ON, update: false, upgrade: { from: '0.29.7', to: '0.29.8', at: 5, error: '' } });
    expect(done.querySelector('[data-hsk-upgrade]')?.getAttribute('role')).toBe(null);
  });

  it('say when the last copy was made, why not, and a restore that was not put in place', () => {
    expect(hk.copyWords(ON)).toBe('Each settings backup carries a sealed copy of the server.');
    expect(hk.copyWords({ copy: { at: 1_000_000, error: '' } })).toContain('Last copy:');
    expect(hk.copyWords({ copy: { at: 9, error: 'The server could not be stopped for its copy.' } })).toContain(
      'could not be made: The server could not be stopped'
    );
    const div = draw({ ...ON, restore_error: 'The server’s copy was sealed by another Kiboto.' });
    expect(div.querySelector('[data-hsk-restore]')?.textContent).toContain('was not put in place: The server’s copy');
  });
});

describe('Update in the setup window', () => {
  const answers = (server) => (url) => {
    if (url === '/api/network/headscale') return Promise.resolve(server());
    if (url === '/api/network/ddns') return Promise.resolve({ hostname: NAME, token_set: true });
    return Promise.reject(new Error(url));
  };
  const press = async (dlg, what) => {
    const b = /** @type {HTMLElement} */ (dlg.querySelector(`[data-hs="${what}"]`));
    b.click();
    await vi.waitFor(() => expect(b.isConnected && b.hasAttribute('disabled')).toBe(false));
  };

  it('updates after the password and shows the outcome', async () => {
    let server = ON;
    api.get.mockImplementation(answers(() => server));
    api.post.mockImplementation(async (url) => {
      server = {
        ...ON,
        update: false,
        running_version: '0.29.8',
        upgrade: { from: '0.29.7', to: '0.29.8', at: 9, error: '' },
      };
      return server;
    });
    const dlg = await hs.openHeadscaleSetup();
    await press(dlg, 'next');
    expect(dlg.querySelector('[data-hsk-update]')).not.toBe(null);
    await press(dlg, 'update');
    expect(api.post).toHaveBeenCalledWith('/api/network/headscale/upgrade', {}, { timeout: 300000 });
    await vi.waitFor(() => expect(dlg.querySelector('[data-hsk-upgrade]')?.textContent).toContain('Updated from'));
    expect(dlg.querySelector('[data-hsk-update]')).toBe(null);
    dlg.dispatchEvent(new Event('close'));
  });

  it('says why an update went back, and the line stays after the window is drawn again', async () => {
    let server = ON;
    api.get.mockImplementation(answers(() => server));
    api.post.mockImplementation(async () => {
      server = { ...ON, upgrade: { from: '0.29.7', to: '0.29.8', at: 9, error: 'It stopped.', back: true } };
      throw new Error('Headscale 0.29.8 did not start, so the server went back to 0.29.7. It stopped.');
    });
    const dlg = await hs.openHeadscaleSetup();
    await press(dlg, 'next');
    await press(dlg, 'update');
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('went back to 0.29.7'), 'error');
    await vi.waitFor(() => expect(dlg.querySelector('[data-hsk-upgrade]')?.getAttribute('role')).toBe('alert'));
    dlg.dispatchEvent(new Event('close'));
  });

  it('marks the card when an update is ready', async () => {
    document.body.innerHTML = '<div id="away-cards-grid"></div>';
    api.get.mockResolvedValue(ON);
    const card = await hs.loadOwnServerCard();
    expect(card?.querySelector('[data-hsk-card]')?.textContent).toContain('An update of the server is ready');
    api.get.mockResolvedValue({ ...ON, update: false });
    await hs.loadOwnServerCard();
    expect(document.querySelector('[data-hsk-card]')).toBe(null);
  });
});
