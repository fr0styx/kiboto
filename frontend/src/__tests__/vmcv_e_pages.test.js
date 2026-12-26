/** vmcv-e: Disc images (VMDiscs, VMDiscsPhone), Backups of all machines (VMBackupsAll) and the ways
 *  into a machine (VMConnect): pages of the VM window and their dialogs. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showConfirmToast, showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { openVmCreateWizard } from '../components/vm/create-wizard.js';
import { closeDiscsPage, leftWords, openDiscsPage, resetDiscs, startFrom } from '../components/vm/iso-manager.js';
import { discKind, discMeta, entryState, usedWords } from '../components/vm/discs-view.js';
import {
  groupBackups,
  madeWords,
  openAllBackups,
  panelHtml,
  planOf,
  resetAllBackups,
  restoredAs,
} from '../components/vm/backups-all.js';
import { openVmConnectModal } from '../components/vm/connect-modal.js';
import { copyToClipboard } from '../components/vm/console.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
  pageHeaders: () => ({ 'X-Kiboto-Page': 'pk' }),
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));
vi.mock('../components/vm/create-wizard.js', () => ({ openVmCreateWizard: vi.fn() }));
vi.mock('../components/vm/console.js', () => ({ copyToClipboard: vi.fn(async () => true), openVmConsole: vi.fn() }));

const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const $$ = (sel) => /** @type {HTMLElement[]} */ ([...document.querySelectorAll(sel)]);

const CATALOG = [
  {
    id: 'debian-13',
    name: 'Debian 13',
    kind: 'installer',
    filename: 'debian-13.iso',
    size_formatted: '0.7 GB',
    downloaded: true,
  },
  { id: 'haos', name: 'Home Assistant OS', kind: 'disk', filename: 'haos_ova-16.qcow2', size_formatted: '0.4 GB' },
  {
    id: 'win11',
    name: 'Windows 11',
    kind: 'guided',
    guided_url: 'https://www.microsoft.com/software-download/windows11',
  },
  { id: 'virtio', name: 'VirtIO drivers', kind: 'drivers', filename: 'virtio-win.iso', size_formatted: '0.7 GB' },
];
const ISOS = [
  {
    name: 'debian-13.iso',
    path: '/srv/isos/debian-13.iso',
    size_bytes: 7e8,
    mtime: 1796000000,
    used_by: [{ id: 'v1', name: 'Debian server', how: 'cd' }],
  },
  {
    name: 'virtio-win.iso',
    path: '/srv/isos/virtio-win.iso',
    size_bytes: 7e8,
    mtime: 1795000000,
    used_by: [{ id: 'v2', name: 'Office PC', how: 'drivers' }],
  },
  {
    name: 'haos_ova-16.qcow2',
    path: '/srv/isos/haos_ova-16.qcow2',
    size_bytes: 4e8,
    mtime: 1794000000,
    disk_image: true,
    used_by: [{ id: 'v3', name: 'Home Assistant', how: 'copy' }],
  },
  {
    name: 'old.ova',
    path: '/srv/isos/exports/old.ova',
    size_bytes: 3e9,
    mtime: 1793000000,
    disk_image: true,
    used_by: [],
  },
];
let tasks = [];

function serveDiscs() {
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/isos?with_disks=true') return ISOS;
    if (url === '/api/vms/catalog') return CATALOG;
    if (url === '/api/vms/catalog/tasks') return tasks;
    if (url === '/api/vms/telemetry') return { iso_dir: '/srv/isos' };
    return [];
  });
}

let xhrs = [];
class FakeXhr {
  constructor() {
    this.upload = {};
    this.headers = {};
    xhrs.push(this);
  }
  open(method, url) {
    Object.assign(this, { method, url });
  }
  setRequestHeader(k, v) {
    this.headers[k] = v;
  }
  send(body) {
    this.body = body;
  }
  abort() {
    this.onabort?.();
  }
}

beforeEach(() => {
  vi.clearAllMocks();
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  document.body.innerHTML =
    '<div id="vm-lib"></div><button id="btn-vm-discs"></button><button id="btn-vm-backups"></button>' +
    '<div class="vmdi" id="vm-discs" hidden></div><div class="vmba" id="vm-backups" hidden></div>';
  vmState.list = [];
  vmState.telemetry = null;
  tasks = [];
  xhrs = [];
  resetDiscs();
  resetAllBackups();
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
  vi.stubGlobal('XMLHttpRequest', FakeXhr);
});
afterEach(() => {
  closeDiscsPage();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  /** @type {any} */ (globalThis).kibotoUser = undefined;
});

describe('Disc images (VMDiscs)', () => {
  it('lists each file with what it is, who uses it and New machine; the downloads beside them', async () => {
    serveDiscs();
    await openDiscsPage();
    expect($('#vm-lib').hidden).toBe(true);
    expect($('#vmdi-title').textContent).toBe('Disc images');
    expect($('.vmdi-sub').textContent).toContain('4 here, 4.5 GB · kept in /srv/isos');
    const rows = $$('.is-local [data-disc]');
    expect(rows.map((r) => r.querySelector('.vmdi-name').textContent)).toEqual([
      'Debian 13', // the catalog's own name for a file it knows
      'VirtIO drivers',
      'Home Assistant OS',
      'old.ova',
    ]);
    expect(rows.map((r) => r.querySelector('.vmdi-used strong').textContent)).toEqual([
      'Debian server, in its CD drive',
      'Office PC, second CD drive',
      'Home Assistant (a copy)',
      'Nothing yet',
    ]);
    expect(rows[3].querySelector('.vmdi-used-phone').textContent).toBe('Not used yet');
    expect(rows[1].querySelector('[data-di="new"]')).toBeNull(); // the driver disc starts nothing
    expect(rows.map((r) => r.querySelector('.vmdi-meta').textContent.split(' · ')[0])).toEqual([
      'Installer disc',
      'VirtIO drivers',
      'Ready-made disk',
      'Machine copy',
    ]);
    // the catalog: on this Kiboto, a download, a guided one
    const gets = $$('.is-catalog [data-entry]');
    expect(gets.map((g) => g.dataset.entry)).toEqual(['debian-13', 'haos', 'win11', 'virtio']);
    expect(gets[0].textContent).toContain('On this Kiboto');
    expect(gets[2].querySelector('a').textContent).toContain('From Microsoft');
    expect($('#vm-discs').textContent).not.toMatch(/\bISO\b/); // plain words
    expect($('#vm-discs [style]')).toBeNull();
  });

  it('a disc in a CD drive can’t be deleted: the menu says where it is, and the server would refuse too', async () => {
    serveDiscs();
    await openDiscsPage();
    const first = $('[data-disc="/srv/isos/debian-13.iso"]');
    first.querySelector('.vmx-menu-btn').click();
    const del = first.querySelector('[data-cmd="delete"], [data-cmd="delete-why"]');
    expect(del.getAttribute('aria-disabled')).toBe('true');
    expect(del.textContent).toContain('In Debian server’s CD drive');
    // a machine made from a ready-made disk has its own copy: the file may go
    const ha = $('[data-disc="/srv/isos/haos_ova-16.qcow2"]');
    ha.querySelector('.vmx-menu-btn').click();
    ha.querySelector('[data-cmd="delete"]').click();
    expect(showConfirmToast.mock.calls[0][0]).toBe('Delete disk image');
    api.delete.mockResolvedValue({});
    await showConfirmToast.mock.calls[0][2]();
    expect(api.delete).toHaveBeenCalledWith(`/api/vms/isos?path=${encodeURIComponent('/srv/isos/haos_ova-16.qcow2')}`);
  });

  it('starts a new machine the way each file needs', () => {
    startFrom(ISOS[0], CATALOG);
    expect(openVmCreateWizard).toHaveBeenLastCalledWith({ isoPath: '/srv/isos/debian-13.iso' });
    startFrom(ISOS[2], CATALOG);
    expect(openVmCreateWizard).toHaveBeenLastCalledWith({ pick: 'haos' });
    startFrom({ name: 'mine.vmdk', path: '/srv/isos/mine.vmdk', disk_image: true }, CATALOG);
    expect(openVmCreateWizard).toHaveBeenLastCalledWith({ diskImagePath: '/srv/isos/mine.vmdk' });
    startFrom(ISOS[3], CATALOG);
    expect(openVmCreateWizard).toHaveBeenLastCalledWith({ importPath: '/srv/isos/exports/old.ova' });
    startFrom(null);
    expect(openVmCreateWizard).toHaveBeenCalledTimes(4);
  });

  it('searches, and a phone switches between its two lists', async () => {
    serveDiscs();
    await openDiscsPage('catalog');
    expect($('.vmdi-cols').dataset.tab).toBe('catalog');
    $('[data-di-tab="local"]').click();
    expect($('.vmdi-cols').dataset.tab).toBe('local');
    expect($('[data-di-tab="local"]').getAttribute('aria-selected')).toBe('true');
    const box = /** @type {HTMLInputElement} */ ($('[data-di="search"]'));
    box.value = 'virtio';
    box.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() =>
      expect($$('.is-local [data-disc]').map((r) => r.dataset.disc)).toEqual(['/srv/isos/virtio-win.iso'])
    );
    // the official downloads have their own search: this one finds files on this Kiboto
    expect($$('.is-catalog [data-entry]')).toHaveLength(4);
  });

  it('Get one finds a system by another name, on a shelf, and offers your own disc when nothing matches', async () => {
    serveDiscs();
    api.get.mockImplementation(async (url) =>
      url === '/api/vms/catalog'
        ? [
            ...CATALOG.slice(0, 2),
            { id: 'omarchy', name: 'Omarchy 4.6.1', section: 'desktop', aliases: ['omarchy', 'dhh', 'hyprland'] },
            { id: 'mint', name: 'Linux Mint 27 Cinnamon', section: 'desktop', aliases: ['mint', 'cinnamon'] },
            { id: 'opnsense', name: 'OPNsense 26.7', section: 'network', aliases: ['opnsense', 'pfsense'] },
          ]
        : url === '/api/vms/isos?with_disks=true'
          ? ISOS
          : []
    );
    await openDiscsPage('catalog');
    const entries = () => $$('.is-catalog [data-entry]').map((r) => r.dataset.entry);
    const none = () => /** @type {HTMLElement} */ ($('.vmdi-cat-none'));
    expect($$('[data-di-shelf]').map((b) => b.textContent)).toEqual([
      'All',
      'Desktop',
      'Server',
      'Network and firewall',
      'Home automation',
    ]);
    expect(none().hidden).toBe(true);
    const box = /** @type {HTMLInputElement} */ ($('[data-di="cat-search"]'));
    expect(box.getAttribute('aria-label')).toBe('Search the official downloads');
    box.focus();
    for (const [typed, found] of [
      ['PFSENSE', ['opnsense']],
      ['hyprland', ['omarchy']],
      ['linux mint', ['mint']],
      ['home automation', ['haos']],
    ]) {
      box.value = typed;
      box.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.waitFor(() => expect(entries()).toEqual(found));
    }
    expect(document.activeElement).toBe(box); // typing goes on: only the entries were drawn again
    box.value = '';
    box.dispatchEvent(new Event('input', { bubbles: true }));
    $('[data-di-shelf="desktop"]').click();
    expect(entries()).toEqual(['omarchy', 'mint']);
    expect($('[data-di-shelf="desktop"]').getAttribute('aria-pressed')).toBe('true');
    expect($('[data-di-shelf="all"]').getAttribute('aria-pressed')).toBe('false');
    box.value = 'pfsense'; // it is on another shelf
    box.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(entries()).toEqual([]));
    expect(none().hidden).toBe(false);
    expect(none().textContent).toContain('No match. You can also add your own disc image from a file.');
    const input = /** @type {HTMLInputElement} */ ($('[data-di="file"]'));
    const picked = vi.spyOn(input, 'click');
    /** @type {HTMLElement} */ (none().querySelector('[data-di="choose"]')).click();
    expect(picked).toHaveBeenCalled();
    $('[data-di-shelf="all"]').click();
    expect(entries()).toEqual(['opnsense']);
    expect(none().hidden).toBe(true);
    closeDiscsPage();
    await openDiscsPage('catalog'); // a new visit starts on every shelf, with no search
    expect(entries()).toHaveLength(5);
    expect(/** @type {HTMLInputElement} */ ($('[data-di="cat-search"]')).value).toBe('');
  });

  it('a phone opens a file’s sheet: New machine from it, Show in Files, Delete', async () => {
    serveDiscs();
    window.openFileManager = vi.fn();
    await openDiscsPage();
    $('[data-disc="/srv/isos/debian-13.iso"] [data-di="sheet"]').click();
    const sheet = $('#modal-vm-disc');
    expect(sheet.textContent).toContain('New machine from it');
    expect(sheet.querySelector('[data-di="delete"]').getAttribute('aria-disabled')).toBe('true');
    sheet.querySelector('[data-di="delete"]').click(); // nothing: it is held
    expect(showConfirmToast).not.toHaveBeenCalled();
    sheet.querySelector('[data-di="files"]').click();
    expect(window.openFileManager).toHaveBeenCalledWith('/srv/isos');
    expect($('#modal-vm-disc')).toBeNull();
    delete window.openFileManager;
  });

  it('uploads a dropped file with its percent and time left, one at a time, and can cancel', async () => {
    serveDiscs();
    await openDiscsPage();
    const file = new File(['x'.repeat(10)], 'my-distro.iso');
    const drop = new Event('drop', { bubbles: true, cancelable: true });
    Object.defineProperty(drop, 'dataTransfer', { value: { files: [file] } });
    $('[data-di="drop"]').dispatchEvent(drop);
    expect(xhrs).toHaveLength(1);
    expect(xhrs[0].url).toBe('/api/vms/isos/upload');
    expect(xhrs[0].headers['x-filename']).toBe('my-distro.iso');
    expect(xhrs[0].headers['X-Kiboto-Page']).toBe('pk');
    expect($('[data-upload]').textContent).toContain('Uploading 0%');
    xhrs[0].upload.onprogress({ lengthComputable: true, loaded: 5, total: 10 });
    expect($('[data-upload]').textContent).toContain('Uploading 50%');
    // a second file waits
    const input = /** @type {HTMLInputElement} */ ($('[data-di="file"]'));
    Object.defineProperty(input, 'files', { value: [new File(['y'], 'other.iso')] });
    input.dispatchEvent(new Event('change', { bubbles: true }));
    expect(xhrs).toHaveLength(1);
    expect(showToast).toHaveBeenCalledWith('One upload at a time: wait for this one, or cancel it.', 'info');
    $('[data-di="cancel-up"]').click();
    await flush();
    expect($('[data-upload]')).toBeNull();
  });

  it('says when an upload is done or why it failed', async () => {
    serveDiscs();
    await openDiscsPage();
    const pick = () => {
      const input = /** @type {HTMLInputElement} */ ($('[data-di="file"]')); // drawn again after each upload
      Object.defineProperty(input, 'files', { value: [new File(['y'], 'a.iso')], configurable: true });
      input.dispatchEvent(new Event('change', { bubbles: true }));
    };
    pick();
    Object.assign(xhrs[0], { status: 413, responseText: JSON.stringify({ detail: 'Too big' }) });
    xhrs[0].onload();
    await flush();
    expect(showToast).toHaveBeenCalledWith('Upload failed: Too big', 'error');
    pick();
    Object.assign(xhrs[1], { status: 200, responseText: '{}' });
    xhrs[1].onload();
    await flush();
    expect(showToast).toHaveBeenCalledWith('“a.iso” was uploaded.', 'success');
    pick();
    xhrs[2].onerror();
    await flush();
    expect(showToast).toHaveBeenCalledWith('Upload failed: Network error', 'error');
  });

  it('downloads from the catalog with its percent, cancels, and says when one arrived', async () => {
    serveDiscs();
    await openDiscsPage('catalog');
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    api.post.mockResolvedValue({ status: 'started', task_id: 't1' });
    $('[data-entry="haos"] [data-di="download"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/catalog/haos/download');
    const going = $('[data-entry="haos"] [data-di="cancel-dl"]');
    expect(going.textContent).toContain('0% · Cancel');
    expect(going.style.getPropertyValue('--pct')).toBe('0%');
    tasks = [{ task_id: 't1', catalog_id: 'haos', name: 'Home Assistant OS', status: 'downloading', progress_pct: 40 }];
    await vi.advanceTimersByTimeAsync(1000);
    expect($('[data-entry="haos"] [data-di="cancel-dl"]').textContent).toContain('40% · Cancel');
    tasks = [{ task_id: 't1', catalog_id: 'haos', name: 'Home Assistant OS', status: 'completed', progress_pct: 100 }];
    await vi.advanceTimersByTimeAsync(1000);
    expect(showToast).toHaveBeenCalledWith('Home Assistant OS is on this Kiboto.', 'success');
    vi.useRealTimers();
    tasks = [{ task_id: 't2', catalog_id: 'virtio', status: 'downloading', progress_pct: 10 }];
    api.delete.mockResolvedValue({});
    api.post.mockResolvedValue({ status: 'started', task_id: 't2' });
    $('[data-entry="virtio"] [data-di="download"]').click();
    await flush();
    $('[data-entry="virtio"] [data-di="cancel-dl"]').click();
    await flush();
    expect(api.delete).toHaveBeenCalledWith('/api/vms/catalog/tasks/t2');
  });

  it('back returns to the machines', async () => {
    serveDiscs();
    await openDiscsPage();
    $('[data-di="back"]').click();
    expect($('#vm-discs').hidden).toBe(true);
    expect($('#vm-lib').hidden).toBe(false);
    expect(document.activeElement).toBe($('#btn-vm-discs'));
  });

  it('words', () => {
    expect(leftWords(9)).toBe('9 s');
    expect(leftWords(-3)).toBe('0 s');
    expect(usedWords([])).toBe('Nothing yet');
    expect(discKind({ name: 'x.img', path: '/x.img' })).toBe('installer');
    expect(entryState({ downloaded: true }, null)).toBe('here');
    expect(entryState({}, { status: 'checksum_mismatch' })).toBe('failed');
    expect(entryState({}, { status: 'failed' })).toBe('failed');
    expect(String(discMeta({ name: 'a.iso', size_bytes: 1e9 }, []))).toContain('Installer disc');
  });
});

const BACKUPS = [
  {
    id: 'b1',
    vm_id: 'v1',
    vm_name: 'Ubuntu desktop',
    created_at: 1797000000,
    size_bytes: 18e9,
    consistency: 'snapshot_frozen',
    reason: 'scheduled',
  },
  {
    id: 'b2',
    vm_id: 'v1',
    vm_name: 'Ubuntu desktop',
    created_at: 1796900000,
    size_bytes: 18e9,
    consistency: 'stopped',
  },
  {
    id: 'b3',
    vm_id: 'v1',
    vm_name: 'Ubuntu desktop',
    created_at: 1796800000,
    size_bytes: 17e9,
    consistency: 'stopped',
  },
  { id: 'b4', vm_id: 'gone', vm_name: 'Old Pi-hole', created_at: 1790000000, size_bytes: 2e9, vm_exists: false },
];
const PLANS = [
  {
    id: 'p1',
    name: 'Nightly',
    schedule: 'daily',
    hour: 3,
    keep: 7,
    machines: [{ id: 'v1', name: 'Ubuntu desktop' }],
    last_test: { at: 1797000500, vm_id: 'v1', vm_name: 'Ubuntu desktop', result: 'ok', how: 'boot' },
  },
];

function serveBackups() {
  vmState.list = [
    { id: 'v1', name: 'Ubuntu desktop', state: 'running' },
    { id: 'v5', name: 'Game server', state: 'stopped' },
  ];
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/backups') return { backups: BACKUPS };
    if (url === '/api/vms/backup-plans') return { plans: PLANS };
    if (url === '/api/jobs') return { active: [], history: [{ id: 'j1', status: 'done', percent: 100 }] };
    return [];
  });
}

describe('Backups of all machines (VMBackupsAll)', () => {
  it('groups by machine, two newest in sight, the rest folded; a deleted machine keeps its card', async () => {
    serveBackups();
    await openAllBackups();
    expect($('#vmba-title').textContent).toBe('Backups of all machines');
    expect($('.vmdi-sub').textContent).toBe('4 in all · 51.2 GB');
    const cards = $$('.vmba-card');
    expect(cards.map((c) => c.getAttribute('aria-label'))).toEqual(['Ubuntu desktop', 'Old Pi-hole']);
    expect(cards[0].querySelectorAll('[data-bk]')).toHaveLength(2);
    expect(cards[0].querySelector('.vmba-made').textContent).toBe('Made while it ran, its files held still');
    expect(cards[0].querySelector('[data-ba="older"]').textContent).toBe('Older backups: 1');
    cards[0].querySelector('[data-ba="older"]').click();
    expect($$('[data-group="v1"] [data-bk]')).toHaveLength(3);
    expect($('[data-group="gone"]').textContent).toContain('Machine deleted');
    expect($('[data-group="gone"] .vmba-made').textContent).toBe('Made before it was deleted');
    // the machine with no backup and no plan is named, with a way to set it up
    expect($('.vmba-note').textContent).toContain('No backup yet: Game server.');
    expect($('#vm-backups [style]')).toBeNull();
  });

  it('Back up now shows its progress on the card and reads the list again', async () => {
    serveBackups();
    api.post.mockResolvedValue({ job_id: 'j1' });
    await openAllBackups();
    $('[data-group="v1"] [data-ba="now"]').click();
    expect($('[data-group="v1"] .vmba-going')).not.toBeNull();
    await flush(10);
    expect(api.post).toHaveBeenCalledWith('/api/vms/v1/backup', { reason: 'on-demand' });
    expect(showToast).toHaveBeenCalledWith("Backup of VM 'Ubuntu desktop' saved.", 'success');
    expect($('[data-group="v1"] .vmba-going')).toBeNull();
  });

  it('deletes a backup after asking, from its menu', async () => {
    serveBackups();
    api.delete.mockResolvedValue({});
    await openAllBackups();
    const row = $('[data-bk="b2"]');
    row.querySelector('.vmx-menu-btn').click();
    row.querySelector('[data-cmd="delete"]').click();
    expect(showConfirmToast.mock.calls[0][0]).toBe('Delete the backup “b2”? This can’t be undone.');
    await showConfirmToast.mock.calls[0][1]();
    expect(api.delete).toHaveBeenCalledWith('/api/vms/backups/b2', { confirmed: true });
  });

  it('a name that breaks the rule is said before anything is sent; Escape closes the panel', async () => {
    serveBackups();
    await openAllBackups();
    $('[data-bk="b1"] [data-ba="restore"]').click();
    const input = /** @type {HTMLInputElement} */ ($('#vmba-new-name'));
    input.value = 'x';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    $('[data-ba="go"]').click();
    expect($('#vmba-name-rule').hidden).toBe(false);
    expect(api.post).not.toHaveBeenCalled();
    $('.vmba-panel').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect($('.vmba-panel')).toBeNull();
  });

  it('Set them up opens the machine; Back returns', async () => {
    serveBackups();
    await openAllBackups();
    expect($('[data-ba="setup"]').dataset.vm).toBe('v5');
    $('[data-ba="back"]').click();
    expect($('#vm-backups').hidden).toBe(true);
    expect(document.activeElement).toBe($('#btn-vm-backups'));
  });

  it('helpers', () => {
    vmState.list = [{ id: 'v1', name: 'Ubuntu desktop' }];
    expect(groupBackups(BACKUPS).map((g) => [g.id, g.backups.length])).toEqual([
      ['v1', 3],
      ['gone', 1],
    ]);
    expect(planOf('v1', PLANS).id).toBe('p1');
    expect(planOf('v9', PLANS)).toBeNull();
    expect(madeWords({ consistency: 'snapshot' })).toBe('Made while it ran');
    expect(madeWords({})).toBe('');
    expect(restoredAs({ vm_name: 'Ubuntu desktop', created_at: 1797000000 })).toMatch(/^Ubuntu desktop \(.+\)$/);
    expect(String(panelHtml(null, null))).toBe('');
    const panel = String(
      panelHtml(BACKUPS[1], { id: 'v1', name: 'Ubuntu desktop', vm: { id: 'v1', state: 'stopped' } }, 'back')
    );
    expect(panel).toContain('It is off, so this can start now.');
    expect(panel).toContain('Kiboto, on its schedule');
  });
});

describe('Other ways in (VMConnect)', () => {
  it('copies a command and downloads an .rdp file', async () => {
    const urls = { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() };
    vi.stubGlobal('URL', { ...URL, ...urls });
    openVmConnectModal('w1', {
      id: 'w1',
      name: 'Office PC',
      state: 'running',
      ip_address: '192.0.2.61',
      os_family: 'windows',
    });
    const modal = $('#modal-vm-connect');
    modal.querySelector('[data-wi="copy"]').click();
    await flush();
    expect(copyToClipboard).toHaveBeenCalledWith('ssh 192.0.2.61');
    expect(showToast).toHaveBeenCalledWith('Copied.', 'info');
    modal.querySelector('[data-wi="rdp"]').click();
    expect(urls.createObjectURL).toHaveBeenCalled();
    expect(urls.revokeObjectURL).toHaveBeenCalledWith('blob:x');
  });

  it('reads a machine it does not know yet, and says when there is none', async () => {
    api.get.mockResolvedValueOnce({ id: 'z1', name: 'Fresh', state: 'stopped' });
    openVmConnectModal('z1');
    await flush();
    expect($('#modal-vm-connect .vmwi-title').textContent).toBe('Other ways into Fresh');
    api.get.mockResolvedValueOnce({});
    openVmConnectModal('z2');
    await flush();
    expect(showToast).toHaveBeenCalledWith("Virtual machine 'z2' not found", 'error');
  });
});
