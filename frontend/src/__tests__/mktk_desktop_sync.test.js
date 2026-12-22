// mkt-k: Sync with your computer on the catalog's Syncthing app. Not installed: Set it up (administrators) or
// a note; installed: Connect (administrators), then the person's computers and folders with their state, the
// steps to add a computer with this Kiboto's ID as text and QR, and the form that adds it.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api, ApiError } from '../api.js';
import * as toast from '../toast.js';

const deploy = vi.fn(async () => {});
vi.mock('../components/management/docker.js', () => ({ openAppDeployModal: deploy }));
vi.mock('qrcode', () => ({ default: { toString: vi.fn(async (text) => `<svg id="qr" data-for="${text}"></svg>`) } }));

const ds = await import('../components/desktop-sync.js');
await import('../components/management/card-state.js'); // loaded by a failed read: from the cache here

const NAS = Array(8).fill('NASNASN').join('-');
const LAPTOP = 'LAPTOP2-LAPTOPH-2LAPTOP-2LAPTOQ-P2LAPTO-P2LAPTO-OP2LAPT-OP2LAPZ'; // check characters right
const BASE = {
  installed: true,
  running: true,
  connected: true,
  admin: false,
  web_port: 8384,
  device_id: NAS,
  problem: '',
  folders: [
    { path: '/mnt/user/Family', label: 'Family', state: 'up_to_date' },
    { path: '/mnt/user/homes/sam', label: 'sam', state: 'not_shared' },
  ],
  computers: [
    {
      id: LAPTOP,
      name: 'Sam <laptop>',
      owner: 'sam',
      state: 'syncing',
      folders: ['Family'],
      paths: ['/mnt/user/Family'],
    },
    { id: 'X', name: 'Desk', owner: 'sam', state: 'error', folders: [], paths: [], last_seen: null },
    { id: 'Y', name: 'Old', owner: '', state: 'offline', folders: ['sam'], paths: [], last_seen: 1797757200 },
  ],
};
const page = (s) => {
  const box = document.createElement('div');
  box.innerHTML = String(ds.desktopSyncHtml(s, 'nas.local'));
  return box;
};
const mount = () => /** @type {HTMLElement} */ (document.getElementById('desktop-sync-mount'));
const click = (sel) => /** @type {HTMLElement} */ (mount().querySelector(sel)).click();

beforeEach(() => {
  document.body.innerHTML = '<section id="desktop-sync-mount" hidden></section>';
});
afterEach(() => {
  vi.restoreAllMocks();
  deploy.mockClear();
});

describe('what the card shows', () => {
  it('without Syncthing: administrators get Set it up, others a note', () => {
    const admin = page({ ...BASE, installed: false, admin: true });
    expect(admin.querySelector('[data-dsy="setup"]')).not.toBeNull();
    expect(admin.textContent).toContain('Home folders');
    const sam = page({ ...BASE, installed: false, problem: 'Docker does not answer' });
    expect(sam.querySelector('[data-dsy="setup"]')).toBeNull();
    expect(sam.textContent).toContain('An administrator sets this up first.');
    expect(sam.querySelector('[role="alert"]')?.textContent).toBe('Docker does not answer');
  });

  it('a stopped Syncthing says so; before Connect only administrators can connect', () => {
    expect(page({ ...BASE, running: false }).textContent).toContain('not running');
    expect(page({ ...BASE, connected: false, admin: true }).querySelector('[data-dsy="connect"]')).not.toBeNull();
    const sam = page({ ...BASE, connected: false });
    expect(sam.querySelector('[data-dsy="connect"]')).toBeNull();
    expect(sam.textContent).toContain('An administrator sets this up first.');
  });

  it('lists the computers and folders with their state, names escaped', () => {
    const box = page(BASE);
    const rows = [...box.querySelectorAll('.dsy-row')].map((r) => r.querySelector('.dsy-tag')?.textContent);
    expect(rows).toEqual(['Syncing', 'Needs a look', 'Not connected', 'Up to date', 'On no computer yet']);
    expect(box.querySelector('.dsy-strong')?.textContent).toBe('Sam <laptop>');
    expect(box.textContent).toContain('No folders of yours');
    expect(box.querySelector('[data-dsy="remove"]')?.getAttribute('aria-label')).toBe('Stop syncing with Sam <laptop>');
    expect(box.querySelector('a[target="_blank"]')).toBeNull(); // Syncthing's page and Disconnect: admins only
    expect(box.querySelector('[data-dsy="disconnect"]')).toBeNull();
    const admin = page({ ...BASE, admin: true });
    expect(admin.querySelector('a[target="_blank"]')?.getAttribute('href')).toBe('http://nas.local:8384/');
    expect(admin.textContent).toContain('Family · sam');
    expect(ds.webUrl({ web_port: null }, 'x')).toBe('');
  });

  it('with no folder to offer it says what an administrator does', () => {
    const box = page({ ...BASE, folders: [], computers: [] });
    expect(box.textContent).toContain('Syncthing can’t reach a folder you may change.');
    expect(box.querySelector('[data-dsy="steps"]')).toBeNull();
    expect(page({ ...BASE, computers: [] }).textContent).toContain('No computers yet.');
  });
});

describe('what the card does', () => {
  it('Set it up opens the catalog install of Syncthing', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...BASE, installed: false, admin: true });
    await ds.renderDesktopSync(mount());
    expect(mount().hidden).toBe(false);
    click('[data-dsy="setup"]');
    await vi.waitFor(() => expect(deploy).toHaveBeenCalledWith('syncthing', {}));
  });

  it('Connect asks the server, which reads the key itself', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...BASE, connected: false, admin: true });
    const post = vi.spyOn(api, 'post').mockResolvedValue({ ...BASE, admin: true });
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    await ds.renderDesktopSync(mount());
    click('[data-dsy="connect"]');
    await vi.waitFor(() => expect(mount().querySelectorAll('.dsy-row').length).toBe(5));
    expect(post).toHaveBeenCalledWith('/api/desktop-sync/connect', {});
    expect(said).toHaveBeenCalledWith('Kiboto is connected to Syncthing.', 'success');
    click('[data-dsy="disconnect"]');
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/desktop-sync/disconnect', {}));
  });

  it('Add a computer shows this Kiboto’s ID as text and QR, then sends the computer’s ID and ticked folders', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(BASE);
    const post = vi
      .spyOn(api, 'post')
      .mockRejectedValueOnce(new ApiError('That is not a Syncthing ID.', { status: 400 }))
      .mockResolvedValueOnce({ ...BASE, computers: [] });
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    await ds.renderDesktopSync(mount());
    click('[data-dsy="steps"]');
    await vi.waitFor(() => expect(mount().querySelector('#qr')).not.toBeNull());
    expect(mount().querySelector('#qr')?.getAttribute('data-for')).toBe(NAS);
    expect(mount().querySelector('.dsy-id')?.textContent).toBe(NAS);
    expect(mount().querySelector('[data-dsy="steps"]')?.getAttribute('aria-expanded')).toBe('true');
    const form = /** @type {HTMLFormElement} */ (mount().querySelector('form[data-dsy="add"]'));
    const alert = () => form.querySelector('.dsy-said')?.textContent;
    form.requestSubmit();
    expect(alert()).toBe('Paste the computer’s ID.');
    /** @type {HTMLInputElement} */ (form.querySelector('[name="device_id"]')).value = ` ${LAPTOP} `;
    form.requestSubmit();
    expect(alert()).toBe('Tick at least one folder.');
    /** @type {HTMLInputElement} */ (form.querySelector('[name="name"]')).value = 'Laptop';
    /** @type {HTMLInputElement} */ (form.querySelector('#dsy-f-1')).checked = true;
    form.requestSubmit();
    await vi.waitFor(() => expect(alert()).toBe('That is not a Syncthing ID.'));
    form.requestSubmit();
    await vi.waitFor(() =>
      expect(said).toHaveBeenCalledWith('The computer is added. Accept the folders on it.', 'success')
    );
    expect(post).toHaveBeenLastCalledWith('/api/desktop-sync/computers', {
      device_id: LAPTOP,
      name: 'Laptop',
      folders: ['/mnt/user/homes/sam'],
    });
    click('[data-dsy="steps"]');
    click('[data-dsy="steps"]');
    expect(/** @type {HTMLElement} */ (mount().querySelector('#dsy-steps')).hidden).toBe(true);
  });

  it('Stop syncing asks first, then removes the computer; a refusal is said', async () => {
    const asked = vi.spyOn(toast, 'showDangerConfirm').mockImplementation((_t, _m, yes) => yes());
    vi.spyOn(api, 'get').mockResolvedValue(BASE);
    const del = vi
      .spyOn(api, 'delete')
      .mockResolvedValueOnce({ ...BASE, computers: [] })
      .mockRejectedValueOnce(new ApiError('Someone else added this computer.', { status: 403 }));
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    await ds.renderDesktopSync(mount());
    click('[data-dsy="remove"]');
    await vi.waitFor(() => expect(mount().textContent).toContain('No computers yet.'));
    expect(del).toHaveBeenCalledWith(`/api/desktop-sync/computers/${LAPTOP}`);
    expect(asked.mock.calls[0][0]).toBe('Stop syncing with Sam <laptop>?');
    expect(asked.mock.calls[0][1]).toContain('The files stay on this Kiboto and on the computer.');
    await ds.renderDesktopSync(mount());
    vi.spyOn(api, 'get').mockResolvedValue(BASE);
    mount().innerHTML = String(ds.desktopSyncHtml(BASE));
    click('[data-dsy="remove"]');
    await vi.waitFor(() => expect(said).toHaveBeenCalledWith('Someone else added this computer.', 'error'));
  });

  it('a failed read says why with Try again', async () => {
    const get = vi
      .spyOn(api, 'get')
      .mockRejectedValueOnce(new ApiError('The server is busy', { status: 500 }))
      .mockResolvedValueOnce(BASE);
    await ds.renderDesktopSync(mount());
    expect(mount().textContent).toContain('The server is busy');
    click('[data-try-again]');
    await vi.waitFor(() => expect(mount().querySelectorAll('.dsy-row').length).toBe(5));
    expect(get).toHaveBeenCalledTimes(2);
    await ds.renderDesktopSync(null); // no mount: nothing
  });
});

// mkt-r: My account › Connected services gets the card for every adult: the same API, their own computers
// and folders only, without the administrator's tools (the household's card stays in Settings).
describe('My account › Sync with your computer', () => {
  const services = () =>
    '<section id="acc-g-services"><section class="account-section" data-admin-only id="acc-api"></section></section>';
  const own = () => /** @type {HTMLElement} */ (document.getElementById('account-dsync-mount'));
  afterEach(() => {
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });

  it('shows an adult their own computers and folders, before the administrators’ part', async () => {
    document.body.innerHTML = services();
    /** @type {any} */ (globalThis).kibotoUser = { username: 'Sam', role_id: 'admin' };
    const get = vi.spyOn(api, 'get').mockResolvedValue({ ...BASE, admin: true });
    expect(await ds.installMyDesktopSync()).toBe(own());
    expect(get).toHaveBeenCalledWith('/api/desktop-sync');
    const section = /** @type {HTMLElement} */ (own().closest('section'));
    expect(section.nextElementSibling?.id).toBe('acc-api');
    expect(section.querySelector('h4')?.textContent).toBe('Sync with your computer');
    const names = [...own().querySelectorAll('.dsy-row .dsy-strong')].map((e) => e.textContent);
    expect(names).toEqual(['Sam <laptop>', 'Desk', 'Family', 'sam']); // never one with no person
    expect(own().querySelector('[data-dsy="disconnect"]')).toBeNull(); // no administrator's tools here
    expect(own().querySelector('a[href*="8384"]')).toBeNull();
    expect(own().querySelector('[aria-controls="dsym-steps"]')).not.toBeNull();
    await ds.installMyDesktopSync(); // again: the same section
    expect(document.querySelectorAll('#account-dsync-mount')).toHaveLength(1);
  });

  it('the steps and the form have ids of their own beside the Settings card', async () => {
    document.body.innerHTML = `${services()}<section id="desktop-sync-mount" hidden></section>`;
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', role_id: 'share_user' };
    vi.spyOn(api, 'get').mockResolvedValue(BASE);
    await ds.renderDesktopSync(mount());
    await ds.installMyDesktopSync();
    /** @type {HTMLElement} */ (own().querySelector('[data-dsy="steps"]')).click();
    await vi.waitFor(() => expect(own().querySelector('#dsym-f-1')).not.toBeNull());
    expect(/** @type {HTMLElement} */ (own().querySelector('#dsym-steps')).hidden).toBe(false);
    expect(/** @type {HTMLElement} */ (mount().querySelector('#dsy-steps')).hidden).toBe(true);
    const post = vi.spyOn(api, 'post').mockResolvedValue(BASE);
    vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    const form = /** @type {HTMLFormElement} */ (own().querySelector('form'));
    /** @type {HTMLInputElement} */ (form.querySelector('[name="device_id"]')).value = LAPTOP;
    /** @type {HTMLInputElement} */ (form.querySelector('#dsym-f-0')).checked = true;
    form.requestSubmit();
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/desktop-sync/computers', {
        device_id: LAPTOP,
        name: '',
        folders: ['/mnt/user/Family'],
      })
    );
  });

  it('until it is set up an adult sees nothing and an administrator one line', () => {
    const box = document.createElement('div');
    box.innerHTML = String(ds.mineHtml({ ...BASE, connected: false, admin: true }, 'sam'));
    expect(box.textContent).toContain('Settings › Shared folders › Ways to connect');
    expect(box.querySelector('[data-dsy="connect"]')).toBeNull();
    box.innerHTML = String(ds.mineHtml({ ...BASE, installed: false, admin: true, computers: undefined }, 'sam'));
    expect(box.querySelector('[data-dsy="setup"]')?.textContent).toBe('Set up desktop sync in App Center');
    expect(box.children).toHaveLength(1);
    for (const s of [{ installed: false }, { running: false }, { connected: false }])
      expect(String(ds.mineHtml({ ...BASE, ...s, computers: undefined }, 'sam'))).toBe('');
  });

  it('an adult’s section stays hidden until Syncthing is connected; an administrator opens App Center', async () => {
    document.body.innerHTML = services();
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', role_id: 'share_user' };
    vi.spyOn(api, 'get').mockResolvedValue({ ...BASE, installed: false });
    await ds.installMyDesktopSync();
    expect(/** @type {HTMLElement} */ (own().closest('section')).hidden).toBe(true);
    expect(own().innerHTML).toBe('');
    document.body.innerHTML = services();
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', role_id: 'admin' };
    vi.spyOn(api, 'get').mockResolvedValue({ ...BASE, installed: false, admin: true });
    await ds.installMyDesktopSync();
    expect(/** @type {HTMLElement} */ (own().closest('section')).hidden).toBe(false);
    /** @type {HTMLElement} */ (own().querySelector('[data-dsy="setup"]')).click();
    await vi.waitFor(() => expect(deploy).toHaveBeenCalledWith('syncthing', {}));
  });

  it('kids, guests and a page with no account see nothing', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue(BASE);
    for (const user of [{ username: 'ana', role_id: 'kid' }, { username: 'gus', role_id: 'guest' }, undefined]) {
      document.body.innerHTML = services();
      /** @type {any} */ (globalThis).kibotoUser = user;
      expect(await ds.installMyDesktopSync()).toBeNull();
      expect(own()).toBeNull();
    }
    document.body.innerHTML = '<div></div>'; // no Connected services group
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', role_id: 'share_user' };
    expect(await ds.installMyDesktopSync()).toBeNull();
    expect(get).not.toHaveBeenCalled();
  });
});

// synccard: last seen, the steps per system, a checked device ID, and the folders of a computer chosen again
describe('Sync with your computer: computers and their folders', () => {
  it('says when each computer was last there', () => {
    const words = [...page(BASE).querySelectorAll('.dsy-seen')].map((e) => e.textContent);
    expect(words[0]).toBe('Connected now');
    expect(words[1]).toBe('Not seen yet');
    expect(words[2]).toMatch(/^Last seen .*2026/);
  });

  it('the steps name what to install on Windows, Mac and Linux', () => {
    const box = document.createElement('div');
    box.innerHTML = String(ds.stepsHtml(BASE));
    const os = [...box.querySelectorAll('.dsy-os > li')].map((li) => li.querySelector('.dsy-strong')?.textContent);
    expect(os).toEqual(['Windows', 'macOS', 'Linux']);
    expect(box.textContent).toContain('SyncTrayzor');
    expect(box.textContent).toContain('systemctl --user enable --now syncthing');
  });

  it('checks the computer’s ID as Syncthing does', () => {
    expect(ds.idProblem(LAPTOP)).toBe('');
    expect(ds.idProblem(LAPTOP.toLowerCase().replaceAll('-', ' '))).toBe('');
    expect(ds.idProblem('MFZWI3D-BONSGYC-YLTMRWG-C43ENR5-QXGZDMM-FZWI3DP-BONSGYY-LTMRWAD')).toBe(''); // Syncthing's own
    expect(ds.idProblem(LAPTOP.replace('LAPTOPH', 'LAPTOPA'))).toBe('typo');
    expect(ds.idProblem(LAPTOP.slice(0, -1))).toBe('shape');
    expect(ds.idProblem(LAPTOP.replace('2', '1'))).toBe('shape');
  });

  it('a mistyped ID is said in the form and nothing is sent', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(BASE);
    const post = vi.spyOn(api, 'post');
    await ds.renderDesktopSync(mount());
    click('[data-dsy="steps"]');
    await vi.waitFor(() => expect(mount().querySelector('form[data-dsy="add"]')).not.toBeNull());
    const form = /** @type {HTMLFormElement} */ (mount().querySelector('form[data-dsy="add"]'));
    const field = /** @type {HTMLInputElement} */ (form.querySelector('[name="device_id"]'));
    /** @type {HTMLInputElement} */ (form.querySelector('#dsy-f-0')).checked = true;
    field.value = 'not an id';
    form.requestSubmit();
    expect(form.querySelector('.dsy-said')?.textContent).toContain('That is not a Syncthing ID.');
    field.value = LAPTOP.replace('LAPTOPH', 'LAPTOPA');
    form.requestSubmit();
    expect(form.querySelector('.dsy-said')?.textContent).toContain('has a typo');
    expect(post).not.toHaveBeenCalled();
  });

  it('Folders opens the computer’s folders ticked, and Save sends the new choice', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(BASE);
    const put = vi
      .spyOn(api, 'put')
      .mockRejectedValueOnce(new ApiError('Pick at least one of the folders listed.', { status: 400 }))
      .mockResolvedValueOnce(BASE);
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    await ds.renderDesktopSync(mount());
    const btn = /** @type {HTMLElement} */ (mount().querySelector(`[data-dsy="edit"][data-id="${LAPTOP}"]`));
    expect(btn.getAttribute('aria-label')).toBe('Choose the folders Sam <laptop> syncs');
    btn.click();
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    const form = /** @type {HTMLFormElement} */ (mount().querySelector('form.dsy-edit'));
    expect(form.closest('.dsy-row')?.getAttribute('data-pc')).toBe(LAPTOP);
    const box = (i) => /** @type {HTMLInputElement} */ (form.querySelector(`#dsy-e-${i}`));
    expect([box(0).checked, box(1).checked]).toEqual([true, false]);
    expect(document.activeElement).toBe(box(0));
    box(0).checked = false;
    form.requestSubmit();
    expect(form.querySelector('.dsy-said')?.textContent).toBe('Tick at least one folder.');
    expect(put).not.toHaveBeenCalled();
    box(1).checked = true;
    form.requestSubmit();
    await vi.waitFor(() =>
      expect(form.querySelector('.dsy-said')?.textContent).toBe('Pick at least one of the folders listed.')
    );
    form.requestSubmit();
    await vi.waitFor(() =>
      expect(said).toHaveBeenCalledWith('The folders are saved. Accept any new one on the computer.', 'success')
    );
    expect(put).toHaveBeenLastCalledWith(`/api/desktop-sync/computers/${LAPTOP}/folders`, {
      folders: ['/mnt/user/homes/sam'],
    });
    expect(mount().querySelector('form.dsy-edit')).toBeNull(); // drawn again from the answer
  });

  it('one choice is open at a time; Keep as it was and a second click close it', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(BASE);
    await ds.renderDesktopSync(mount());
    const edit = (id) => /** @type {HTMLElement} */ (mount().querySelector(`[data-dsy="edit"][data-id="${id}"]`));
    edit(LAPTOP).click();
    edit('X').click();
    expect(mount().querySelectorAll('form.dsy-edit')).toHaveLength(1);
    expect(edit(LAPTOP).getAttribute('aria-expanded')).toBe('false');
    click('[data-dsy="edit-cancel"]');
    expect(mount().querySelector('form.dsy-edit')).toBeNull();
    expect(document.activeElement).toBe(edit('X'));
    edit('X').click();
    edit('X').click();
    expect(mount().querySelector('form.dsy-edit')).toBeNull();
  });

  it('in My account the choice has ids of its own', async () => {
    document.body.innerHTML =
      '<section id="acc-g-services"><section class="account-section" data-admin-only></section></section>';
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', role_id: 'share_user' };
    vi.spyOn(api, 'get').mockResolvedValue(BASE);
    const mine = /** @type {HTMLElement} */ (await ds.installMyDesktopSync());
    /** @type {HTMLElement} */ (mine.querySelector('[data-dsy="edit"]')).click();
    expect(mine.querySelector('#dsym-e-0')).not.toBeNull();
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });
});
