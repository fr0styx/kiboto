// Per-app access: "Who can reach this app", opened from the Apps menu through window.openAppAccess.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
let answer = null;
let putError = null;
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      return answer;
    },
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      if (putError) throw putError;
      return {
        ...answer,
        mode: body.mode,
        who: body.who,
        url: body.mode === 'public' ? 'https://nas.ts.net:10000/' : answer.url,
      };
    },
  },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

const view = (over = {}) => ({
  name: 'jellyfin',
  mode: 'home',
  who: { mode: 'admins', people: [], groups: [] },
  url: 'http://[HOST]:8096/',
  sign_in_required: false,
  problems: [],
  choices: {
    home: { ok: true },
    private: { ok: true, why: '' },
    public: { ok: true, why: '' },
  },
  ...over,
});

const flush = () => new Promise((r) => setTimeout(r, 0));

describe('per-app access', () => {
  beforeEach(() => {
    calls.length = 0;
    putError = null;
    document.body.innerHTML = '';
  });

  it('the loader defines window.openAppAccess before the dialog loads', async () => {
    delete window.openAppAccess;
    await import('../app-access-loader.js');
    expect(typeof window.openAppAccess).toBe('function');
  });

  it('shows the three choices in plain words, the address with this host, and saves a public link', async () => {
    const { openAppAccess } = await import('../components/app-access.js');
    answer = view();
    const dlg = await openAppAccess('jellyfin');
    expect(calls[0]).toEqual(['GET', '/api/docker/apps/jellyfin/access']);
    const labels = [...dlg.querySelectorAll('.aa-choice-name')].map((n) => n.textContent);
    expect(labels).toEqual(['Home only', 'Your private network', 'Public link']);
    expect(/** @type {HTMLInputElement} */ (dlg.querySelector('#aa-url')).value).toBe(
      `http://${window.location.hostname}:8096/`
    );
    expect(/** @type {HTMLElement} */ (dlg.querySelector('.aa-who')).hidden).toBe(true);
    const pub = /** @type {HTMLInputElement} */ (dlg.querySelector('input[value="public"]'));
    pub.checked = true;
    pub.dispatchEvent(new Event('change'));
    expect(/** @type {HTMLElement} */ (dlg.querySelector('.aa-who')).hidden).toBe(false);
    /** @type {HTMLInputElement} */ (dlg.querySelector('input[name="aa-who"][value="everyone"]')).checked = true;
    dlg.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(calls.at(-1)).toEqual([
      'PUT',
      '/api/docker/apps/jellyfin/access',
      { mode: 'public', who: { mode: 'everyone', people: [], groups: [] } },
    ]);
    expect(/** @type {HTMLInputElement} */ (dlg.querySelector('#aa-url')).value).toBe('https://nas.ts.net:10000/');
    expect(dlg.textContent).toContain('Who can open it: everyone with a Kiboto account, after signing in.');
  });

  it('a choice the server refuses is disabled with the reason and the owner steps', async () => {
    const { openAppAccess } = await import('../components/app-access.js');
    answer = view({
      choices: {
        home: { ok: true },
        private: { ok: false, why: 'no_private_network' },
        public: {
          ok: false,
          why: 'funnel_not_ready',
          dns_url: 'https://login.example/dns',
          approve_url: 'https://login.example/f',
        },
      },
      problems: [{ code: 'home_not_enforced', detail: 'x' }],
    });
    const dlg = await openAppAccess('jellyfin');
    expect(/** @type {HTMLInputElement} */ (dlg.querySelector('input[value="public"]')).disabled).toBe(true);
    expect(/** @type {HTMLInputElement} */ (dlg.querySelector('input[value="private"]')).disabled).toBe(true);
    expect(dlg.textContent).toContain('Connect Tailscale or NetBird under Away from home first.');
    expect([...dlg.querySelectorAll('a')].map((a) => a.getAttribute('href'))).toEqual([
      'https://login.example/dns',
      'https://login.example/f',
    ]);
    expect(dlg.querySelector('.aa-problems')?.textContent).toContain("while Kiboto's firewall is off");
  });

  it("says the server's refusal in the person's words and keeps the dialog open", async () => {
    const { openAppAccess } = await import('../components/app-access.js');
    answer = view();
    const dlg = await openAppAccess('jellyfin');
    putError = Object.assign(new Error('Port 25565 does not answer like a web page.'), {
      body: { text: { msg_key: 'srv.app_access_not_http', params: { port: 25565 } } },
    });
    /** @type {HTMLInputElement} */ (dlg.querySelector('input[value="public"]')).checked = true;
    dlg.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(dlg.querySelector('#aa-msg')?.textContent).toBe('Port 25565 does not answer like a web page.');
    expect(document.getElementById('app-access-dialog')).not.toBeNull();
  });

  it('never links anything but https and puts brackets around an IPv6 host', async () => {
    const { shownUrl, bodyHtml } = await import('../components/app-access.js');
    expect(shownUrl('http://[HOST]:8096/', 'fd00::5')).toBe('http://[fd00::5]:8096/');
    const html = bodyHtml(view({ mode: 'public', problems: [{ code: 'approve', url: 'javascript:alert(1)' }] }));
    expect(html).not.toContain('javascript:');
  });

  it('picks people and groups with search and chips, and administrators are never offered', async () => {
    const { openAppAccess } = await import('../components/app-access.js');
    answer = view({
      mode: 'public',
      url: 'https://nas.ts.net:10000/',
      who: { mode: 'some', people: ['u-ben'], groups: [] },
      people: [
        { id: 'u-anna', username: 'anna', name: 'Anna', admin: true },
        { id: 'u-ben', username: 'ben', name: 'Ben', admin: false },
        { id: 'u-cara', username: 'cara', name: 'Cara', admin: false },
      ],
      groups: [{ id: 'family', name: 'family', members: 3 }],
    });
    const dlg = await openAppAccess('jellyfin');
    expect(dlg.textContent).toContain('Who can open it: administrators and 1 person or group you picked');
    const chips = () => [...dlg.querySelectorAll('.aa-chip span')].map((n) => n.textContent);
    expect(chips()).toEqual(['Ben']);
    const offered = () => [...dlg.querySelectorAll('[data-aa-add]')].map((n) => n.textContent);
    expect(offered()).toEqual(['Cara', 'family (group, 3 people)']); // Anna is an administrator
    const search = /** @type {HTMLInputElement} */ (dlg.querySelector('[data-aa-search]'));
    search.value = 'fam';
    search.dispatchEvent(new Event('input'));
    expect(offered()).toEqual(['family (group, 3 people)']);
    /** @type {HTMLElement} */ (dlg.querySelector('[data-aa-add="g:family"]')).click();
    expect(chips()).toEqual(['Ben', 'family (group, 3 people)']);
    search.value = 'zzz';
    search.dispatchEvent(new Event('input'));
    expect(dlg.textContent).toContain('Nobody matches.');
    const drop = /** @type {HTMLElement} */ (dlg.querySelector('[data-aa-drop="p:u-ben"]'));
    expect(drop.getAttribute('aria-label')).toBe('Remove Ben');
    drop.click();
    dlg.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(calls.at(-1)).toEqual([
      'PUT',
      '/api/docker/apps/jellyfin/access',
      { mode: 'public', who: { mode: 'some', people: [], groups: ['family'] } },
    ]);
  });

  it('without the people list, the picked ones still show and nothing can be searched', async () => {
    const { whoFieldHtml } = await import('../components/app-access-who.js');
    const box = document.createElement('div');
    box.innerHTML = String(whoFieldHtml(view({ who: { mode: 'some', people: ['u-x'], groups: [] } }), true));
    expect(box.textContent).toContain("You can't see the list of people here.");
    expect(box.querySelector('[data-aa-search]')).toBeNull();
  });
});
