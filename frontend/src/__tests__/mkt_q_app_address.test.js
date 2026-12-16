// Per-app HTTPS names (mkt-q): the Address block on an app's "Who can open" sheet, for
// administrators only, off until turned on, saved after the reach, the server's refusal in words.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
let addr = null;
let addrError = null;
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      return url.endsWith('/address') ? addr : view;
    },
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      if (url.endsWith('/address')) {
        if (addrError) throw addrError;
        return { ...addr, ...body, addresses: [`https://${body.label}-nas.local:8082/`] };
      }
      return view;
    },
  },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

const view = {
  name: 'mktq-photos',
  mode: 'home',
  who: { mode: 'admins', people: [], groups: [] },
  url: 'http://[HOST]:2283/',
  problems: [],
  choices: { home: { ok: true }, private: { ok: true }, public: { ok: true } },
};
const flush = () => new Promise((r) => setTimeout(r, 0));
const admin = { scopes: ['system:config'] };

describe('an app’s own name', () => {
  beforeEach(() => {
    calls.length = 0;
    addrError = null;
    addr = { name: 'mktq-photos', on: false, label: 'mktq-photos', addresses: ['https://mktq-photos-nas.local:8082/'] };
    document.body.innerHTML = '';
  });

  it('is shown off to an administrator and saved after the reach when changed', async () => {
    globalThis.kibotoUser = admin;
    const { openAppAccess } = await import('../components/app-access.js');
    const dlg = await openAppAccess('mktq-photos');
    const on = /** @type {HTMLInputElement} */ (dlg.querySelector('#aa-addr-on'));
    const name = /** @type {HTMLInputElement} */ (dlg.querySelector('#aa-addr-name'));
    expect(on.checked).toBe(false);
    expect(name.value).toBe('mktq-photos');
    expect(dlg.querySelector('.aa-addr-list').textContent).toContain('mktq-photos-nas.local');
    on.checked = true;
    name.value = ' Photos ';
    dlg.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    await flush();
    const puts = calls.filter((c) => c[0] === 'PUT');
    expect(puts.map((c) => c[1])).toEqual([
      '/api/docker/apps/mktq-photos/access',
      '/api/docker/apps/mktq-photos/address',
    ]);
    expect(puts[1][2]).toEqual({ on: true, label: 'photos' });
    expect(dlg.querySelector('.aa-addr-list').textContent).toContain('photos-nas.local');
  });

  it('is not asked for, nor sent, when nothing changed or the account is not an administrator', async () => {
    globalThis.kibotoUser = { scopes: ['containers:*'] };
    const { openAppAccess } = await import('../components/app-access.js');
    let dlg = await openAppAccess('mktq-photos');
    expect(dlg.querySelector('#aa-addr-on')).toBeNull();
    expect(calls.some((c) => c[1].endsWith('/address'))).toBe(false);
    globalThis.kibotoUser = admin;
    dlg = await openAppAccess('mktq-photos');
    dlg.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    await flush();
    expect(calls.filter((c) => c[0] === 'PUT').map((c) => c[1])).toEqual(['/api/docker/apps/mktq-photos/access']);
  });

  it('says why a name is refused', async () => {
    globalThis.kibotoUser = admin;
    const { ApiError } = await vi.importActual('../api.js');
    addrError = new ApiError('taken', { status: 409, error: 'app_name_taken', body: { error: 'app_name_taken' } });
    const { openAppAccess } = await import('../components/app-access.js');
    const dlg = await openAppAccess('mktq-photos');
    /** @type {HTMLInputElement} */ (dlg.querySelector('#aa-addr-on')).checked = true;
    dlg.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    await flush();
    expect(dlg.querySelector('#aa-msg').textContent).toBe('Another app has this name.');
    const { addressError } = await import('../components/app-address.js');
    expect(addressError('app_name_bad')).toContain('32');
    expect(addressError('other')).toBe('');
  });
});
