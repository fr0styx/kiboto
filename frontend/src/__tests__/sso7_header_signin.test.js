// Header sign-in (sso-7): "Tell {app} who signed in" on an app's Who can open sheet, under "Only through
// Kiboto's sign-in". Off until turned on, usable only with that switch on, and honest about what Kiboto
// can't close.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
let answer = null;
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      return answer;
    },
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      return { ...answer, sign_in_only: body.sign_in_only, headers: body.headers };
    },
  },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

const view = (over = {}) => ({
  name: 'wiki',
  mode: 'home',
  who: { mode: 'everyone', people: [], groups: [] },
  url: 'http://[HOST]:8096/',
  look_after: { people: [], groups: [] },
  sign_in_only: false,
  headers: false,
  continue_as: true,
  problems: [],
  people: [],
  groups: [],
  choices: {
    home: { ok: true },
    private: { ok: true, why: '' },
    public: { ok: true, why: '' },
    sign_in_only: { ok: true, why: '' },
    headers: { ok: true, why: '' },
  },
  ...over,
});

const flush = () => new Promise((r) => setTimeout(r, 0));
// The header part loads lazily: wait by time (a busy runner can take a while), and say so if it never comes.
const until = async (fn) => {
  const end = Date.now() + 5000;
  while (!fn()) {
    if (Date.now() > end) throw new Error('waited 5 s for the sheet to finish');
    await new Promise((r) => setTimeout(r, 10));
  }
};

describe('header sign-in on the Who can open sheet', () => {
  beforeEach(() => {
    calls.length = 0;
    document.body.innerHTML = '';
  });

  it('is off, and can be turned on only with Only through Kiboto’s sign-in, then saved with it', async () => {
    const { openAppAccess } = await import('../components/app-access.js');
    answer = view();
    const dlg = await openAppAccess('wiki');
    await until(() => dlg.querySelector('#aa-hdr'));
    const box = /** @type {HTMLElement} */ (dlg.querySelector('.aa-hdr'));
    expect(box.hidden).toBe(false);
    // right under the sign-in switch, in the board's order
    expect(dlg.querySelector('.aa-only')?.nextElementSibling).toBe(box);
    let sw = /** @type {HTMLInputElement} */ (dlg.querySelector('#aa-hdr'));
    expect(sw.checked).toBe(false);
    expect(sw.disabled).toBe(true);
    expect(sw.getAttribute('role')).toBe('switch');
    expect(box.textContent).toContain('Tell wiki who signed in');
    expect(box.textContent).toContain("Turn on Only through Kiboto's sign-in first.");
    const only = /** @type {HTMLInputElement} */ (dlg.querySelector('#aa-only'));
    only.checked = true;
    only.dispatchEvent(new Event('change'));
    sw = /** @type {HTMLInputElement} */ (dlg.querySelector('#aa-hdr'));
    expect(sw.disabled).toBe(false);
    expect(box.querySelector('.is-warn')?.textContent).toContain('not to other apps on this Kiboto');
    sw.checked = true;
    dlg.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(calls.at(-1)?.[2]).toMatchObject({ sign_in_only: true, headers: true });
  });

  it('turning the sign-in off turns it off too', async () => {
    const { openAppAccess } = await import('../components/app-access.js');
    answer = view({ sign_in_only: true, headers: true });
    const dlg = await openAppAccess('wiki');
    await until(() => dlg.querySelector('#aa-hdr'));
    expect(/** @type {HTMLInputElement} */ (dlg.querySelector('#aa-hdr')).checked).toBe(true);
    const only = /** @type {HTMLInputElement} */ (dlg.querySelector('#aa-only'));
    only.checked = false;
    only.dispatchEvent(new Event('change'));
    expect(/** @type {HTMLInputElement} */ (dlg.querySelector('#aa-hdr')).disabled).toBe(true);
    dlg.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(calls.at(-1)?.[2]).toMatchObject({ sign_in_only: false, headers: false });
  });

  it('says when the firewall no longer closes the app, under the switch and not twice', async () => {
    const { openAppAccess } = await import('../components/app-access.js');
    answer = view({
      sign_in_only: true,
      headers: true,
      continue_as: false,
      problems: [{ code: 'headers_not_enforced', detail: 'English from the server' }],
    });
    const dlg = await openAppAccess('wiki');
    await until(() => dlg.querySelector('#aa-hdr'));
    expect(dlg.querySelector('.aa-hdr .is-crit')?.textContent).toContain('anyone at home can reach wiki directly');
    expect(dlg.querySelector('.aa-problems')).toBeNull();
    expect(dlg.textContent).not.toContain('English from the server');
    expect(dlg.querySelector('.aa-hdr')?.textContent).toContain('with their Kiboto password instead of picking');
  });

  it('a server without header sign-in shows no switch and sends nothing new', async () => {
    const { openAppAccess } = await import('../components/app-access.js');
    const old = view({ sign_in_only: true });
    delete old.headers;
    answer = old;
    const dlg = await openAppAccess('wiki');
    await flush();
    expect(dlg.querySelector('.aa-hdr')).toBeNull();
    dlg.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(calls.at(-1)?.[2]).not.toHaveProperty('headers');
  });
});
