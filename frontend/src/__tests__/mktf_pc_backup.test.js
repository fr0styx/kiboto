// mkt-f: Backup › Computers on the catalog's UrBackup app. Not installed: a card that opens the catalog's
// install with a shared folder suggested; installed: Connect (an open UrBackup gets its administrator first),
// then the computers with their state, the steps to add one and Restore in UrBackup's own page.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api, ApiError } from '../api.js';
import * as toast from '../toast.js';

const deploy = vi.fn(async () => {});
vi.mock('../components/management/docker.js', () => ({ openAppDeployModal: deploy }));
vi.mock('qrcode', () => ({ default: { toString: vi.fn(async () => '<svg id="qr"></svg>') } }));

const pcb = await import('../components/pc-backup.js');
await import('../components/management/card-state.js'); // loaded by a failed read: from the cache here

const T0 = 1_800_000_000;
const BASE = {
  installed: true,
  running: true,
  connected: true,
  open: false,
  web_port: 55414,
  client_port: 55415,
  address: '192.0.2.10',
  late_days: 3,
  suggested_share: '',
  problem: '',
  computers: [
    {
      id: 1,
      name: 'Den <PC>',
      os: 'windows',
      os_version: 'Windows 11',
      last_file: T0,
      last_image: 0,
      online: true,
      issues: 0,
      status: 'ok',
    },
    {
      id: 2,
      name: "Ana's laptop",
      os: 'mac',
      os_version: '',
      last_file: T0,
      last_image: T0,
      online: false,
      issues: 0,
      status: 'late',
    },
    {
      id: 3,
      name: 'Alex',
      os: '',
      os_version: '',
      last_file: 0,
      last_image: 0,
      online: true,
      issues: 0,
      status: 'never',
    },
    {
      id: 4,
      name: 'Sam',
      os: '',
      os_version: '',
      last_file: T0,
      last_image: 0,
      online: true,
      issues: 0,
      status: 'failed',
    },
  ],
};
const page = (s) => {
  const box = document.createElement('div');
  box.innerHTML = String(pcb.pcBackupHtml(s, 'nas.local'));
  return box;
};
const mount = () => /** @type {HTMLElement} */ (document.getElementById('pc-backup-mount'));

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(T0 * 1000));
  document.body.innerHTML = '<div id="pc-backup-mount"></div>';
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  deploy.mockClear();
});

describe('what the page shows', () => {
  it('without UrBackup: what it does and Set it up', () => {
    const box = page({ ...BASE, installed: false, running: false, connected: false, computers: [] });
    expect(box.querySelector('[data-pcb="setup"]')).not.toBeNull();
    expect(box.textContent).toContain('Keep on a share');
    expect(box.querySelector('.pcb-row')).toBeNull();
  });

  it('a stopped UrBackup leads to App Center', () => {
    const box = page({ ...BASE, running: false, connected: false });
    expect(box.querySelector('[data-pcb="apps"]')).not.toBeNull();
    expect(box.querySelector('form')).toBeNull();
  });

  it('an open UrBackup asks for its new administrator, twice the password', () => {
    const box = page({ ...BASE, connected: false, open: true, computers: [] });
    expect(box.querySelector('.pcb-warn')?.textContent).toContain('open to anyone');
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[name="name"]')).value).toBe('admin');
    expect(box.querySelector('[name="repeat"]')).not.toBeNull();
    expect(box.querySelector('[name="password"]')?.getAttribute('autocomplete')).toBe('new-password');
  });

  it('an UrBackup with accounts asks an administrator to sign in once, and says why it could not read', () => {
    const box = page({ ...BASE, connected: false, problem: 'Connect again.', computers: [] });
    expect(box.querySelector('[name="repeat"]')).toBeNull();
    expect(box.textContent).toContain('is not kept');
    expect(box.querySelector('[role="alert"]')?.textContent).toBe('Connect again.');
  });

  it('lists each computer with its backups and state, names escaped', () => {
    const box = page(BASE);
    const rows = [...box.querySelectorAll('.pcb-row')];
    expect(rows.map((r) => r.querySelector('.pcb-pc')?.textContent)).toEqual([
      'Den <PC>',
      "Ana's laptop",
      'Alex',
      'Sam',
    ]);
    expect(rows.map((r) => r.querySelector('.kb-tag')?.className.split(' ')[1])).toEqual([
      'kb-tag--ok',
      'kb-tag--warn',
      'kb-tag--plain',
      'kb-tag--crit',
    ]);
    expect(rows.map((r) => r.querySelector('.kb-tag')?.textContent)).toEqual([
      'Backed up',
      'Late',
      'Not backed up yet',
      'Failing',
    ]);
    expect(rows[0].textContent).toContain('Disk image: not yet');
    expect(rows[0].querySelectorAll('[data-pcb="restore"]').length).toBe(1);
    expect(box.querySelector('a[target="_blank"]')?.getAttribute('href')).toBe('http://nas.local:55414/');
    expect(box.textContent).toContain('restore USB stick');
    expect(/** @type {HTMLSelectElement} */ (box.querySelector('[data-pcb="late"]')).value).toBe('3');
  });

  it('without a published page there is no Restore or Open; an unusual late day stays a choice', () => {
    const box = page({ ...BASE, web_port: null, late_days: 6, computers: [] });
    expect(box.querySelector('[data-pcb="restore"], a[target="_blank"]')).toBeNull();
    expect(box.querySelector('.pcb-empty')).not.toBeNull();
    expect(/** @type {HTMLSelectElement} */ (box.querySelector('[data-pcb="late"]')).value).toBe('6');
    expect(pcb.webUrl({ web_port: 1 }, '')).toBe('');
  });

  it('the steps name this NAS, the client port and the official client page', () => {
    const box = document.createElement('div');
    box.innerHTML = String(pcb.stepsHtml({ address: '192.0.2.10', client_port: 15415 }, '<svg></svg>'));
    expect(box.textContent).toContain(pcb.CLIENT_PAGE);
    expect(box.textContent).toContain('192.0.2.10');
    expect(box.textContent).toContain('15415');
    expect(box.querySelector('.pcb-qr svg')).not.toBeNull();
    box.innerHTML = String(pcb.stepsHtml({}, '', 'nas.local'));
    expect(box.textContent).toContain('nas.local');
    expect(box.textContent).toContain('55415');
    expect(box.querySelector('.pcb-qr')).toBeNull();
  });
});

describe('what the page does', () => {
  it('Set it up opens the catalog install with the suggested shared folder', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...BASE, installed: false, running: false, suggested_share: 'Backup' });
    await pcb.renderPcBackup(mount());
    /** @type {HTMLElement} */ (mount().querySelector('[data-pcb="setup"]')).click();
    await vi.waitFor(() => expect(deploy).toHaveBeenCalledWith('urbackup', { recommendedShare: 'Backup' }));
  });

  it('Open App Center goes to the installed apps', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...BASE, running: false });
    await pcb.renderPcBackup(mount());
    /** @type {HTMLElement} */ (mount().querySelector('[data-pcb="apps"]')).click();
    expect(window.location.hash).toBe('#/apps/installed');
    window.location.hash = '';
  });

  it('Connect checks the two passwords, then sends name and password once', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...BASE, connected: false, open: true, computers: [] });
    const post = vi.spyOn(api, 'post').mockResolvedValue(BASE);
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    await pcb.renderPcBackup(mount());
    const form = /** @type {HTMLFormElement} */ (mount().querySelector('form'));
    const set = (n, v) => {
      /** @type {HTMLInputElement} */ (form.querySelector(`[name="${n}"]`)).value = v;
    };
    set('name', '');
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(form.querySelector('.pcb-said')?.textContent).toBe('Type the name and the password.');
    set('name', 'admin');
    set('password', 'a long password');
    set('repeat', 'another');
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(form.querySelector('.pcb-said')?.textContent).toBe('The two passwords are not the same.');
    expect(post).not.toHaveBeenCalled();
    set('repeat', 'a long password');
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(mount().querySelectorAll('.pcb-row').length).toBe(4));
    expect(post).toHaveBeenCalledWith('/api/backup/computers/connect', { name: 'admin', password: 'a long password' });
    expect(said).toHaveBeenCalledWith('Kiboto is connected to UrBackup.', 'success');
  });

  it('a refused Connect says the server’s reason and can be tried again', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...BASE, connected: false, computers: [] });
    vi.spyOn(api, 'post')
      .mockRejectedValueOnce(new ApiError('UrBackup did not accept that name and password.', { status: 400 }))
      .mockRejectedValueOnce({});
    await pcb.renderPcBackup(mount());
    const form = /** @type {HTMLFormElement} */ (mount().querySelector('form'));
    /** @type {HTMLInputElement} */ (form.querySelector('[name="name"]')).value = 'sam';
    /** @type {HTMLInputElement} */ (form.querySelector('[name="password"]')).value = 'wrong';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    const said = () => form.querySelector('.pcb-said')?.textContent;
    await vi.waitFor(() => expect(said()).toBe('UrBackup did not accept that name and password.'));
    const btn = /** @type {HTMLButtonElement} */ (form.querySelector('[type="submit"]'));
    expect(btn.disabled).toBe(false);
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(said()).toBe('Kiboto could not connect to UrBackup.'));
  });

  it('Add a computer shows the steps with the code, and hides them again', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(BASE);
    await pcb.renderPcBackup(mount());
    const add = /** @type {HTMLElement} */ (mount().querySelector('[data-pcb="add"]'));
    const box = /** @type {HTMLElement} */ (mount().querySelector('#pcb-steps'));
    add.click();
    await vi.waitFor(() => expect(box.querySelector('#qr')).not.toBeNull());
    expect(box.hidden).toBe(false);
    expect(add.getAttribute('aria-expanded')).toBe('true');
    add.click();
    await vi.waitFor(() => expect(box.hidden).toBe(true));
    expect(add.getAttribute('aria-expanded')).toBe('false');
  });

  it('Restore opens UrBackup’s own page in a new tab', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(BASE);
    const open = vi.spyOn(window, 'open').mockImplementation(() => null);
    await pcb.renderPcBackup(mount());
    await pcb.renderPcBackup(mount()); // drawn again: still one listener
    /** @type {HTMLElement} */ (mount().querySelector('[data-pcb="restore"]')).click();
    expect(open).toHaveBeenCalledTimes(1);
    expect(open).toHaveBeenCalledWith(`http://${window.location.hostname}:55414/`, '_blank', 'noopener');
  });

  it('the late days are saved, and a failed save says so', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(BASE);
    const put = vi
      .spyOn(api, 'put')
      .mockResolvedValueOnce({ ...BASE, late_days: 7 })
      .mockRejectedValueOnce({});
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    await pcb.renderPcBackup(mount());
    const pick = () => /** @type {HTMLSelectElement} */ (mount().querySelector('[data-pcb="late"]'));
    pick().value = '7';
    pick().dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(pick().value).toBe('7'));
    expect(put).toHaveBeenCalledWith('/api/backup/computers/settings', { late_days: 7 });
    pick().value = '2';
    pick().dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(said).toHaveBeenCalledWith('This was not saved.', 'error'));
  });

  it('a refused read is a calm note; a failed one says why with Try again', async () => {
    const get = vi
      .spyOn(api, 'get')
      .mockRejectedValueOnce(new ApiError('Forbidden', { status: 403 }))
      .mockRejectedValueOnce(new ApiError('The server is busy', { status: 500 }))
      .mockResolvedValueOnce(BASE);
    await pcb.renderPcBackup(mount());
    expect(mount().textContent).toContain('Only an administrator can see and change this.');
    await pcb.renderPcBackup(mount());
    expect(mount().textContent).toContain('The server is busy');
    /** @type {HTMLElement} */ (mount().querySelector('[data-try-again]')).click();
    await vi.waitFor(() => expect(mount().querySelectorAll('.pcb-row').length).toBe(4));
    expect(get).toHaveBeenCalledTimes(3);
    await pcb.renderPcBackup(null); // no mount: nothing
  });
});

describe('Backup loads the page when it opens', () => {
  it('reads nothing until Computers is shown', async () => {
    const bk = await import('../components/management/backup.js');
    const get = vi.spyOn(api, 'get').mockResolvedValue({ jobs: [], snapshots: [], schedules: [], ...BASE });
    document.body.innerHTML = `<div id="mgmt-pane-backups">
      <div class="set-part" id="bkp-computers" hidden><div id="pc-backup-mount"></div></div></div>`;
    bk.loadBackupPane(document);
    await new Promise((r) => setTimeout(r, 20));
    expect(get.mock.calls.map((c) => String(c[0]))).not.toContain('/api/backup/computers');
    /** @type {HTMLElement} */ (document.getElementById('bkp-computers')).hidden = false;
    await vi.waitFor(() => expect(mount().querySelectorAll('.pcb-row').length).toBe(4));
  });
});

describe('who sees the page', () => {
  it('only those who may change settings: a backup reader keeps Backup but not Computers', async () => {
    const { canOpen } = await import('../route-access.js');
    expect(canOpen('backup/computers', { scopes: ['backup:read', 'backup:manage'] })).toBe(false);
    expect(canOpen('backup', { scopes: ['backup:read'] })).toBe(true);
    expect(canOpen('backup/computers', { scopes: ['system:config'] })).toBe(true);
  });
});
