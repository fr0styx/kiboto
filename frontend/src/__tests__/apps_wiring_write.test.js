// P2-6: "Connect" writes the details into the other app where it has an API for it, after the person
// saw exactly what goes where; elsewhere the copy view stays. A partner that is not installed gets
// "Install <app>" in the app's menu.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { rememberCatalog, connectApps, writePlanHtml, wireItems } from '../components/catalog-trust.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
}));
const deploy = vi.hoisted(() => vi.fn());
vi.mock('../components/management.js', () => ({ openAppDeployModal: deploy }));

const PLAN = {
  app: 'sonarr',
  to: 'prowlarr',
  can_write: true,
  kind: 'application',
  target: 'prowlarr',
  source: 'sonarr',
  target_address: 'http://prowlarr:9696',
  source_address: 'http://sonarr:8989',
  via: 'http://172.17.0.4:9696',
  plan_id: 'p1an1d0000000000',
  sends: [
    { key: 'address', value: 'http://sonarr:8989' },
    { key: 'api_key', value: 'a1b2••••••••', masked: true },
  ],
};
const COPY = { app: 'sonarr', to: 'jellyfin', linked: false, filled: [], needs_user: [{ key: 'paste' }] };
const dialog = () => /** @type {HTMLElement} */ (document.getElementById('app-wire-dialog'));
const click = (sel) => /** @type {HTMLElement} */ (dialog().querySelector(sel)).click();

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
});
afterEach(() => vi.restoreAllMocks());

describe('what goes where', () => {
  it('names the receiving app, its address, each detail with the key masked, and the network', () => {
    const div = document.createElement('div');
    div.innerHTML = writePlanHtml(PLAN, (n) => ({ sonarr: 'Sonarr', prowlarr: 'Prowlarr' })[n] || n);
    expect(div.querySelector('#app-wire-title')?.textContent).toBe('Connect Sonarr and Prowlarr?');
    expect(div.textContent).toContain('into the settings of Prowlarr (http://prowlarr:9696)');
    expect(
      [...div.querySelectorAll('.adm-wire-fact')].map((x) => [
        x.querySelector('dt')?.textContent,
        x.querySelector('code')?.textContent,
      ])
    ).toEqual([
      ['Address of Sonarr', 'http://sonarr:8989'],
      ['API key of Sonarr', 'a1b2••••••••'],
    ]);
    expect(div.textContent).toContain('Nothing is sent anywhere else.');
    expect(div.querySelector('[data-wire-send]')?.textContent).toBe('Send to Prowlarr');
  });
});

describe('connecting', () => {
  it('writes only after Send, with the plan the person saw', async () => {
    const post = vi.spyOn(api, 'post').mockImplementation(async (url) => {
      if (url.endsWith('/wire/plan')) return PLAN;
      if (url.endsWith('/wire/write')) return { written: true, already: false };
      throw new Error(`unexpected ${url}`);
    });
    const done = connectApps('sonarr', 'prowlarr', 'Sonarr', 'Prowlarr');
    await vi.waitFor(() => expect(dialog()).not.toBeNull());
    expect(post).toHaveBeenCalledTimes(1); // the plan only: nothing is written yet
    click('[data-wire-send]');
    expect(await done).toBe(true);
    expect(post).toHaveBeenLastCalledWith('/api/docker/apps/sonarr/wire/write', {
      to: 'prowlarr',
      plan_id: 'p1an1d0000000000',
    });
    expect(showToast).toHaveBeenCalledWith(
      'Prowlarr now has the address and API key of Sonarr in its settings.',
      'success'
    );
    expect(dialog()).toBeNull();
  });

  it('an entry that is there already is said; a refused write says nothing changed and stays open', async () => {
    let answer = /** @type {any} */ ({ written: false, already: true });
    vi.spyOn(api, 'post').mockImplementation(async (url) => {
      if (url.endsWith('/wire/plan')) return PLAN;
      if (answer instanceof Error) throw answer;
      return answer;
    });
    const first = connectApps('sonarr', 'prowlarr', 'Sonarr', 'Prowlarr');
    await vi.waitFor(() => expect(dialog()).not.toBeNull());
    click('[data-wire-send]');
    await first;
    expect(showToast).toHaveBeenCalledWith(
      'Prowlarr already has Sonarr in its settings; nothing was changed.',
      'success'
    );
    answer = new Error('prowlarr did not take it: Unable to connect');
    connectApps('sonarr', 'prowlarr', 'Sonarr', 'Prowlarr');
    await vi.waitFor(() => expect(dialog()).not.toBeNull());
    click('[data-wire-send]');
    await vi.waitFor(() =>
      expect(dialog().querySelector('#app-wire-msg')?.textContent).toBe(
        'Nothing was changed: prowlarr did not take it: Unable to connect'
      )
    );
    expect(/** @type {HTMLButtonElement} */ (dialog().querySelector('[data-wire-send]')).disabled).toBe(false);
    click('[data-wire-cancel]');
    expect(dialog()).toBeNull();
  });

  it('"copy instead", no API and an older server all show the copy view', async () => {
    const post = vi.spyOn(api, 'post').mockImplementation(async (url) => (url.endsWith('/wire/plan') ? PLAN : COPY));
    const asked = connectApps('sonarr', 'prowlarr');
    await vi.waitFor(() => expect(dialog()?.querySelector('[data-wire-copy-view]')).toBeTruthy());
    click('[data-wire-copy-view]');
    expect(await asked).toBe(true);
    expect(post).toHaveBeenLastCalledWith('/api/docker/apps/sonarr/wire', { to: 'prowlarr', show_key: false });
    expect(dialog().querySelector('#app-wire-done')).not.toBeNull();

    post.mockImplementation(async (url) =>
      url.endsWith('/wire/plan') ? { can_write: false, reason: 'no_api' } : COPY
    );
    expect(await connectApps('sonarr', 'jellyfin')).toBe(true);
    expect(dialog().querySelector('[data-wire-send]')).toBeNull();

    post.mockImplementation(async (url) => {
      if (url.endsWith('/wire/plan')) throw new Error('Not Found');
      return COPY;
    });
    expect(await connectApps('sonarr', 'jellyfin')).toBe(true);
    expect(dialog().querySelector('#app-wire-done')).not.toBeNull();
  });
});

describe('a partner that is not installed', () => {
  it('gets "Install <app>" in the menu, once, which opens its catalog install', async () => {
    rememberCatalog([
      {
        id: 'sonarr',
        name: 'Sonarr',
        image: 'lscr.io/linuxserver/sonarr:latest',
        wires: [{ app: 'prowlarr' }, { app: 'sabnzbd' }, { app: 'gone' }, { app: 'pg', bundled: true }],
      },
      { id: 'prowlarr', name: 'Prowlarr', image: 'lscr.io/linuxserver/prowlarr:latest' },
      { id: 'sabnzbd', name: 'SABnzbd', image: 'lscr.io/linuxserver/sabnzbd:latest' },
    ]);
    const running = [
      { name: 'sonarr', image: 'lscr.io/linuxserver/sonarr:4.0' },
      { name: 'prowlarr', image: 'lscr.io/linuxserver/prowlarr:1.2' },
    ];
    const items = wireItems({ name: 'sonarr' }, running);
    expect(items.map((i) => i.label)).toEqual(['Connect Sonarr to Prowlarr?', 'Install SABnzbd']);
    await items[1].onClick();
    expect(deploy).toHaveBeenCalledWith('sabnzbd');
  });
});
