// The Apps rebuild (3 Dec), the catalog's trust, checks and wiring: the install dialog's boxes
// filled from the catalog and the precheck, the wiring dialog's buttons, the offer after an
// install and the menu items that connect installed apps. Fixtures follow the catalog's `trust`
// and `wires`, POST .../precheck and POST /api/docker/apps/{name}/wire.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { copyText } from '../utils.js';
import {
  rememberCatalog,
  catalogApp,
  privilegeText,
  trustPanelHtml,
  problemText,
  precheckHtml,
  fillInstallExtras,
  needText,
  wiringHtml,
  connectApps,
  offerWiring,
  wireItems,
} from '../components/catalog-trust.js';
import { catalogCardHtml } from '../components/catalog-view.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
}));
vi.mock('../utils.js', async (importOriginal) => ({
  .../** @type {any} */ (await importOriginal()),
  copyText: vi.fn(),
}));

const SONARR = {
  id: 'sonarr',
  name: 'Sonarr',
  image: 'lscr.io/linuxserver/sonarr:latest',
  trust: { source: 'kiboto', signed: true, catalog_version: '4.0', upstream_version: '4.0', privileges: [] },
  wires: [
    { app: 'prowlarr', role: 'indexer' },
    { app: 'qbit', role: 'download_client' },
    { app: 'postgres', role: 'database', bundled: true },
    { app: 'mystery', role: 'other' },
  ],
};
const PROWLARR = { id: 'prowlarr', name: 'Prowlarr', image: 'lscr.io/linuxserver/prowlarr:latest' };
const QBIT = { id: 'qbit', name: 'qBittorrent', image: 'lscr.io/linuxserver/qbittorrent:latest' };
const RUNNING = [
  { name: 'sonarr', image: 'lscr.io/linuxserver/sonarr:4.0.1' },
  { name: 'prowlarr', image: 'lscr.io/linuxserver/prowlarr:1.2' },
];
const ANSWER = {
  app: 'sonarr',
  to: 'prowlarr',
  linked: false,
  filled: [
    { key: 'address', value: 'http://prowlarr:9696' },
    { key: 'api_key', value: 'abcd••••', masked: true },
    { key: 'base_path', value: '/prowlarr' },
  ],
  needs_user: [],
};
const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  rememberCatalog([SONARR, PROWLARR, QBIT]);
});
afterEach(() => {
  vi.restoreAllMocks();
  delete HTMLDialogElement.prototype.showModal;
  delete HTMLDialogElement.prototype.close;
});

describe('the catalog as last loaded', () => {
  it('finds an app it has, and loads the catalog for one it has not', async () => {
    const get = vi.spyOn(api, 'get');
    expect(await catalogApp('sonarr')).toBe(SONARR);
    expect(get).not.toHaveBeenCalled();
    get.mockResolvedValueOnce({ templates: [{ id: 'immich', name: 'Immich' }] });
    expect((await catalogApp('immich'))?.name).toBe('Immich');
    get.mockResolvedValueOnce({ apps: [{ id: 'plex', name: 'Plex' }] });
    expect((await catalogApp('plex'))?.name).toBe('Plex');
    get.mockResolvedValueOnce([{ id: 'jf', name: 'Jellyfin' }]);
    expect((await catalogApp('jf'))?.name).toBe('Jellyfin');
    get.mockResolvedValueOnce({});
    expect(await catalogApp('none')).toBeNull();
    get.mockRejectedValueOnce(new Error('offline'));
    expect(await catalogApp('none')).toBeNull();
    rememberCatalog('not a list');
    get.mockResolvedValueOnce(null);
    expect(await catalogApp('sonarr')).toBeNull();
  });
});

describe('trust in words', () => {
  it('each right in the page language, an unknown one by its name, the server words first', () => {
    expect(privilegeText({ key: 'privileged' })).toBe('Has full control of the machine');
    expect(privilegeText({ key: 'new_right' })).toBe('new_right');
    expect(privilegeText(null)).toBe('');
    expect(privilegeText({ key: 'ports', text_key: 'no.such.key' })).toBe('Opens ports on this machine');
  });

  it('a card: no trust labels or rights count, only "Not checked" on a community app (appui-a)', () => {
    const div = document.createElement('div');
    const community = {
      id: 'x',
      name: 'X',
      trust: { source: 'Community', signed: true, privileges: [{ key: 'devices' }, { key: 'host_paths' }] },
    };
    div.innerHTML = catalogCardHtml(community, { action: 'install' });
    expect(div.querySelector('.aps-mark')?.textContent).toBe('Not checked');
    expect(div.textContent).not.toContain('rights');
    expect(div.textContent).not.toContain('Signed');
    div.innerHTML = catalogCardHtml({ id: 'y', name: 'Y', trust: { source: 'builtin' } }, { action: 'install' });
    expect(div.querySelector('.aps-mark')).toBeNull();
    expect(div.textContent).not.toContain('Checked by Kiboto');
  });

  it('the install dialog: signed or not, the versions, and rights or none', () => {
    const lines = (trust) => {
      const div = document.createElement('div');
      div.innerHTML = trustPanelHtml({ trust });
      return [...div.querySelectorAll('li, .adm-trust-ok')].map((x) => x.textContent);
    };
    expect(lines({ source: 'curated', signed: true, catalog_version: '1.0', upstream_version: '1.1' })).toEqual([
      'From the Kiboto catalog: Kiboto tested this template.',
      'The image is signed by its maker.',
      'The catalog installs 1.0; the maker’s newest is 1.1.',
      'It asks for nothing beyond its own folders and port.',
    ]);
    expect(lines({ source: 'community', signed: false, catalog_version: '2.0', upstream_version: '2.0' })).toEqual([
      'From the community catalog: other people made it and Kiboto did not review it.',
      'The image is not signed, so where it comes from cannot be checked.',
      'The catalog installs version 2.0.',
      'It asks for nothing beyond its own folders and port.',
    ]);
    expect(lines({ source: 'community', privileges: 'x' })).toHaveLength(2);
    expect(trustPanelHtml({})).toBe('');
  });

  it('a check problem: each kind in words, an unknown one by its kind, the server words first', () => {
    expect(problemText({ kind: 'arch', params: { machine: 'arm64' } })).toBe(
      'This app is not made for this machine’s processor (arm64).'
    );
    expect(problemText({ kind: 'disk' })).toBe('There may not be enough free space where it keeps its data.');
    expect(problemText({ kind: 'name_taken', params: { name: 'web' } })).toBe('Another app is already called web.');
    expect(problemText({ kind: 'gpu_missing' })).toBe('Something may get in the way: gpu_missing.');
    expect(problemText(null)).toBe('Something may get in the way: .');
    expect(problemText({ kind: 'disk', text_key: 'no.such.key' })).toBe(
      'There may not be enough free space where it keeps its data.'
    );
    expect(precheckHtml(null)).toBe('');
    expect(precheckHtml({ ok: false })).toContain('Check before you install');
  });
});

describe('the install dialog boxes', () => {
  const dialog = () => {
    const root = document.createElement('div');
    root.innerHTML = '<div id="adm-trust"></div><div id="adm-precheck"></div><div id="adm-wires"></div>';
    document.body.append(root);
    const $ = (id) => /** @type {HTMLElement} */ (root.querySelector(`#${id}`));
    return { root, $ };
  };

  it('fills trust, works-with and the checks, saying which partner is installed', async () => {
    const { root, $ } = dialog();
    vi.spyOn(api, 'get').mockResolvedValue(RUNNING);
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ ok: false, problems: [{ kind: 'port_in_use', params: { port: 8989 } }] });
    await fillInstallExtras('sonarr', root);
    expect($('adm-trust').hidden).toBe(false);
    expect($('adm-trust').textContent).toContain('The catalog installs version 4.0.');
    expect($('adm-wires').hidden).toBe(false);
    expect([...$('adm-wires').querySelectorAll('li')].map((li) => li.textContent.trim())).toEqual([
      'Prowlarr finds releases for it. It is installed: Kiboto offers to connect them after the install.',
      'qBittorrent downloads for it. It is not installed yet.',
      'postgres comes with it and is set up for it.',
      'mystery works with it. It is not installed yet.',
    ]);
    expect(post).toHaveBeenCalledWith('/api/docker/catalog/sonarr/precheck');
    expect($('adm-precheck').hidden).toBe(false);
    expect($('adm-precheck').dataset.tone).toBe('warn');
    expect($('adm-precheck').textContent).toContain('Port 8989 is already in use.');
  });

  it('keeps each box hidden without its data, and the checks hidden on a server without them', async () => {
    const { root, $ } = dialog();
    vi.spyOn(api, 'get').mockRejectedValue(new Error('offline'));
    vi.spyOn(api, 'post').mockRejectedValue(new Error('404'));
    await fillInstallExtras('prowlarr', root); // no trust, no wires
    expect($('adm-trust').hidden).toBe(true);
    expect($('adm-wires').hidden).toBe(true);
    expect($('adm-precheck').hidden).toBe(true);
    // an app that is not in the catalog: only the checks, all fine
    vi.mocked(api.post).mockResolvedValue({ ok: true, problems: [] });
    await fillInstallExtras('unknown', root);
    expect($('adm-trust').hidden).toBe(true);
    expect($('adm-precheck').hidden).toBe(false);
    expect($('adm-precheck').dataset.tone).toBe('ok');
    // wires but the container list could not be read: every partner is "not installed yet"
    vi.mocked(api.post).mockResolvedValue(null);
    await fillInstallExtras('sonarr', root);
    expect($('adm-wires').textContent).toContain('Prowlarr finds releases for it. It is not installed yet.');
    expect($('adm-precheck').hidden).toBe(true);
    expect($('adm-precheck').dataset.tone).toBe('ok');
    // a list that is not a list counts as empty; a page without the boxes is fine
    vi.mocked(api.get).mockResolvedValue({ error: 'x' });
    await fillInstallExtras('sonarr', root);
    expect($('adm-wires').textContent).toContain('It is not installed yet.');
    await expect(fillInstallExtras('sonarr', document.createElement('div'))).resolves.toBeUndefined();
  });
});

describe('the wiring answer', () => {
  it('what is left to do, in words, with the app named when the server did not', () => {
    expect(needText({ key: 'api_key' }, 'Sonarr', 'Prowlarr')).toBe('Copy the API key from the settings of Prowlarr.');
    expect(needText({ key: 'password', params: { app: '' } }, 'Sonarr', 'qB')).toBe(
      'Enter the user name and password of qB.'
    );
    expect(needText({ key: 'new_thing' }, 'Sonarr', 'Prowlarr')).toBe(
      'Open Sonarr and add Prowlarr in its settings with these details.'
    );
    expect(needText(null, 'Sonarr', 'Prowlarr')).toBe(
      'Open Sonarr and add Prowlarr in its settings with these details.'
    );
    expect(needText({ key: 'address', text_key: 'no.such.key' }, 'S', 'P')).toBe(
      'Kiboto could not work out the address of P: enter it in the app yourself.'
    );
  });

  it('a fact of an unknown kind keeps its own name; nothing filled shows no list', () => {
    const div = document.createElement('div');
    div.innerHTML = wiringHtml(ANSWER, 'Sonarr', 'Prowlarr');
    expect([...div.querySelectorAll('dt')].map((d) => d.textContent)).toEqual(['Address', 'API key', 'base_path']);
    expect(div.querySelector('.own-app-help')).toBeNull(); // not linked
    div.innerHTML = wiringHtml({ linked: true }, 'Sonarr', 'Prowlarr');
    expect(div.querySelector('dl')).toBeNull();
    expect(div.querySelector('ol')).toBeNull();
    expect(div.querySelector('.own-app-help')?.textContent).toBe(
      'Sonarr and Prowlarr now share a network, so Sonarr reaches Prowlarr by its name.'
    );
  });
});

describe('the wiring dialog', () => {
  it('says why it could not connect', async () => {
    vi.spyOn(api, 'post').mockRejectedValue(new Error('no such app'));
    expect(await connectApps('sonarr', 'prowlarr', 'Sonarr', 'Prowlarr')).toBe(false);
    expect(showToast).toHaveBeenCalledWith('Sonarr could not be connected to Prowlarr: no such app', 'error');
    expect(document.getElementById('app-wire-dialog')).toBeNull();
  });

  it('copies a value, shows the key when asked, and closes with Done', async () => {
    HTMLDialogElement.prototype.showModal = function showModal() {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function close() {
      this.removeAttribute('open');
      this.dispatchEvent(new Event('close'));
    };
    const post = vi.spyOn(api, 'post').mockResolvedValue(ANSWER);
    expect(await connectApps('sonarr', 'prowlarr')).toBe(true);
    let dlg = /** @type {HTMLDialogElement} */ (document.getElementById('app-wire-dialog'));
    expect(dlg.open).toBe(true);
    expect(dlg.querySelector('h2')?.textContent).toBe('Copy these into sonarr'); // the names stand in
    const msg = () => dlg.querySelector('#app-wire-msg')?.textContent;
    /** @type {HTMLElement} */ (dlg.querySelector('[data-wire-copy="http://prowlarr:9696"]')).click();
    await flush();
    expect(copyText).toHaveBeenCalledWith('http://prowlarr:9696');
    expect(msg()).toBe('Copied.');
    // the browser refuses the clipboard: nothing said, nothing thrown
    vi.mocked(copyText).mockRejectedValueOnce(new Error('denied'));
    dlg.querySelector('#app-wire-msg').textContent = '';
    /** @type {HTMLElement} */ (dlg.querySelector('[data-wire-copy="/prowlarr"]')).click();
    await flush();
    expect(msg()).toBe('');
    dlg.querySelector('.own-app-form')?.dispatchEvent(new Event('click', { bubbles: true })); // not a button
    /** @type {HTMLElement} */ (dlg.querySelector('[data-wire-show]')).click();
    await flush();
    expect(post).toHaveBeenLastCalledWith('/api/docker/apps/sonarr/wire', { to: 'prowlarr', show_key: true });
    expect(dlg.isConnected).toBe(false);
    dlg = /** @type {HTMLDialogElement} */ (document.getElementById('app-wire-dialog'));
    expect(document.querySelectorAll('#app-wire-dialog')).toHaveLength(1);
    /** @type {HTMLElement} */ (dlg.querySelector('#app-wire-done')).click();
    expect(document.getElementById('app-wire-dialog')).toBeNull();
  });

  it('without a modal dialog in the browser it opens in place, and Done removes it', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({ filled: [{ key: 'network', value: 'kiboto_links' }] });
    await connectApps('a', 'b');
    const dlg = /** @type {HTMLElement} */ (document.getElementById('app-wire-dialog'));
    expect(dlg.hasAttribute('open')).toBe(true);
    expect(dlg.querySelector('dl')).toBeNull(); // the shared network is said in words, not copied
    /** @type {HTMLElement} */ (dlg.querySelector('#app-wire-done')).click();
    expect(document.getElementById('app-wire-dialog')).toBeNull();
  });
});

describe('after an install', () => {
  it('offers to connect the installed partners and to install the others', async () => {
    const box = document.createElement('div');
    document.body.append(box);
    vi.spyOn(api, 'get').mockResolvedValue(RUNNING);
    const post = vi.spyOn(api, 'post').mockResolvedValue(ANSWER);
    const install = vi.fn();
    await offerWiring(box, 'sonarr', 'sonarr', install);
    expect(box.hidden).toBe(false);
    const rows = [...box.querySelectorAll('.adm-wire-row span')].map((s) => s.textContent);
    expect(rows).toEqual([
      'Connect Sonarr to Prowlarr?',
      'qBittorrent downloads for it, and it is not installed.',
      'mystery works with it, and it is not installed.',
    ]); // the bundled database is not offered
    const go = /** @type {HTMLButtonElement} */ (box.querySelector('.adm-wire-go'));
    go.click();
    expect(go.disabled).toBe(true);
    await vi.waitFor(() => expect(go.disabled).toBe(false));
    expect(post).toHaveBeenCalledWith('/api/docker/apps/sonarr/wire', { to: 'prowlarr', show_key: false });
    /** @type {HTMLElement} */ (box.querySelector('.adm-wire-install[data-app="qbit"]')).click();
    expect(install).toHaveBeenCalledWith('qbit');
    box.click(); // between the buttons
    expect(install).toHaveBeenCalledTimes(1);
  });

  it('stays hidden without partners, and without an install button handler does nothing', async () => {
    await offerWiring(null, 'sonarr', 'sonarr');
    const box = document.createElement('div');
    await offerWiring(box, 'prowlarr', 'prowlarr');
    expect(box.hidden).toBe(true);
    rememberCatalog([{ id: 'solo', image: 'x/solo', wires: [{ app: 'other' }] }]);
    vi.spyOn(api, 'get').mockResolvedValue([]);
    await offerWiring(box, 'solo', 'my-solo');
    expect(box.querySelector('span')?.textContent).toBe('other works with it, and it is not installed.');
    /** @type {HTMLElement} */ (box.querySelector('.adm-wire-install')).click(); // no handler: nothing
    vi.mocked(api.get).mockRejectedValue(new Error('offline')); // the catalog cannot be loaded
    await offerWiring(box, 'gone', 'gone');
    expect(box.hidden).toBe(true);
  });
});

describe('connect items in the menu', () => {
  it('one per installed partner, for a container or an app row of its parts', async () => {
    const containers = [...RUNNING, { name: 'qbit', image: 'lscr.io/linuxserver/qbittorrent:4' }];
    const items = wireItems({ name: 'sonarr' }, containers);
    expect(items.map((i) => i.label)).toEqual(['Connect Sonarr to Prowlarr?', 'Connect Sonarr to qBittorrent?']);
    const app = wireItems({ __app: true, name: 'arr', parts: [{ name: 'sonarr' }, { name: 'prowlarr' }] }, containers);
    expect(app).toHaveLength(2);
    expect(wireItems({ __app: true, name: 'arr' }, containers)).toEqual([]);
    expect(wireItems({ name: 'prowlarr' }, containers)).toEqual([]); // it lists no partners itself
    expect(wireItems(null, containers)).toEqual([]);
    const post = vi.spyOn(api, 'post').mockResolvedValue(ANSWER);
    await items[1].onClick();
    expect(post).toHaveBeenCalledWith('/api/docker/apps/sonarr/wire', { to: 'qbit', show_key: false });
    // a partner that runs as the same container is not offered; a nameless catalog app uses the container's name
    rememberCatalog([
      { id: 'one', image: 'x/one', wires: [{ app: 'two' }] },
      { id: 'two', image: 'x/one' },
      { id: 'three', image: 'x/three', wires: [{ app: 'one' }] },
      { id: 'empty', image: 'x/three', wires: [] },
    ]);
    const mine = [
      { name: 'one-box', image: 'x/one:1' },
      { name: 'three-box', image: 'x/three:1' },
    ];
    expect(wireItems({ name: 'one-box' }, mine)).toEqual([]);
    expect(wireItems({ name: 'three-box' }, mine).map((i) => i.label)).toEqual(['Connect three-box to one?']);
  });
});
