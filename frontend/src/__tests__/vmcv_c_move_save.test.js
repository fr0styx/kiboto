/** vmcv-c-2: VM Settings › Where machines live › Change (a pool for new machines, moving the machines
 *  made before; a pool for new disc images), "Remove the old copies" once a moved machine has started
 *  from its new place, and the note on a machine's page when it could not be saved as it was at the
 *  last NAS shutdown. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showDangerConfirm, showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { closeVmSettings, openVmSettings } from '../components/vm/settings-page.js';
import {
  machinesHtml,
  oldCopiesHtml,
  openPlaceDialog,
  removeOldCopies,
  whyWords,
} from '../components/vm/move-place.js';
import { runPending, savedNoteHtml } from '../components/vm/pending.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));
vi.mock('../components/vm/page.js', () => ({
  closeMachinePage: vi.fn(),
  hideOtherPages: vi.fn(),
  setLibraryHidden: vi.fn(),
  openMachinePage: vi.fn(),
}));

const GB = 1024 ** 3;
const PLACES = [
  { pool: 'fast', machines: '/mnt/fast/vms', images: '/mnt/fast/vms/isos', asleep: false, space: { free: 400 * GB } },
  { pool: 'tank', machines: '/mnt/tank/vms', images: '/mnt/tank/vms/isos', asleep: true, space: null },
];
const house = (extra = {}) => ({
  settings: { memory: 'auto', network: 'private', shutdown_wait_s: 120, shutdown_mode: 'shutdown' },
  choices: { shutdown_wait_s: [60, 120], places: PLACES },
  memory: { total_gb: 32, kept_gb: 3.2, auto_kept_gb: 3.2, machines_gb: 28.8, mode: 'auto' },
  places: { machines: '/mnt/fast/vms', images: '/mnt/fast/vms/isos', old_copies: [] },
  starts: [],
  makers: [],
  users: [],
  plans: [],
  ...extra,
});
const MOVES = {
  to: '/mnt/tank/vms',
  machines: [
    { id: 'vm-a', name: 'Office PC', bytes: 40 * GB, refusal: null, why: null },
    { id: 'vm-b', name: 'Den', bytes: 20 * GB, refusal: 'Shut it down first.', why: 'running' },
  ],
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const as = (user) => {
  /** @type {any} */ (globalThis).kibotoUser = user;
};
let server = house();

beforeEach(() => {
  vi.clearAllMocks();
  server = house();
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/household') return server;
    if (url.startsWith('/api/vms/household/moves')) return MOVES;
    return {};
  });
  api.put.mockResolvedValue({});
  api.post.mockResolvedValue({ job_id: 'job:1' });
  document.body.innerHTML = '<div id="vm-lib"></div><div id="vm-page" hidden></div><div id="vm-settings" hidden></div>';
  vmState.list = [];
  vmState.backups = null;
  vmState.telemetry = { kvm: { substate: 'active' } };
  as({ scopes: ['*'] });
});
afterEach(() => {
  closeVmSettings();
  document.getElementById('modal-vm-place')?.remove();
  as(undefined);
});

const flush = () => new Promise((r) => setTimeout(r, 0));

describe('Where machines live › Change', () => {
  it('shows Change for an administrator when the server offers pools, and never otherwise', async () => {
    await openVmSettings();
    expect(document.querySelectorAll('[data-card="where"] [data-set^="where-"]')).toHaveLength(2);
    expect($('[data-card="where"]').textContent).toContain('400 GB free');
    closeVmSettings();
    server = house({ choices: { shutdown_wait_s: [60], places: [] } });
    await openVmSettings();
    expect(document.querySelector('[data-set="where-machines"]')).toBeNull();
    closeVmSettings();
    server = house();
    as({ scopes: ['vms:read'] });
    await openVmSettings();
    expect(document.querySelector('[data-set="where-machines"]')).toBeNull();
  });

  it('moves the ticked machines to the chosen pool as a job, and says why the others can’t', async () => {
    await openVmSettings();
    $('[data-set="where-machines"]').click();
    const modal = $('#modal-vm-place');
    expect(modal.textContent).toContain('Where new machines live');
    expect(modal.textContent).toContain('400 GB free');
    expect(modal.textContent).toContain('Its drives are asleep');
    expect(/** @type {HTMLInputElement} */ (modal.querySelector('input[value="/mnt/fast/vms"]')).checked).toBe(true);
    const tank = /** @type {HTMLInputElement} */ (modal.querySelector('input[value="/mnt/tank/vms"]'));
    tank.checked = true;
    tank.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(modal.querySelector('input[data-move="vm-a"]')).not.toBeNull());
    expect(/** @type {HTMLElement} */ (tank.closest('label')).classList.contains('is-on')).toBe(true);
    expect(api.get).toHaveBeenCalledWith('/api/vms/household/moves?to=%2Fmnt%2Ftank%2Fvms');
    const den = /** @type {HTMLInputElement} */ (modal.querySelector('input[data-move="vm-b"]'));
    expect(den.disabled).toBe(true);
    expect(modal.textContent).toContain('Shut it down first: disks are copied only while a machine is off.');
    /** @type {HTMLInputElement} */ (modal.querySelector('input[data-move="vm-a"]')).checked = true;
    $('[data-mv="save"]').click();
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/vms/household/moves', { to: '/mnt/tank/vms', ids: ['vm-a'] })
    );
    expect(api.put).toHaveBeenCalledWith('/api/vms/household', { disks_place: '/mnt/tank/vms' });
    expect(showToast).toHaveBeenCalledWith('The move started. Follow it in Tasks.', 'success');
    expect(document.getElementById('modal-vm-place')).toBeNull();
  });

  it('only changes the place when no machine is ticked', async () => {
    const done = vi.fn();
    openPlaceDialog('machines', server, done);
    $('[data-mv="save"]').click();
    await vi.waitFor(() => expect(done).toHaveBeenCalled());
    expect(api.put).toHaveBeenCalledWith('/api/vms/household', { disks_place: '/mnt/fast/vms' });
    expect(api.post).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith('Saved.', 'success');
  });

  it('sets the place for new disc images, without moving the images kept before', async () => {
    const done = vi.fn();
    const modal = openPlaceDialog('images', server, done);
    expect(modal.textContent).toContain('Images kept before stay where they are.');
    expect(modal.querySelector('[data-mv-list]')).toBeNull();
    /** @type {HTMLInputElement} */ (modal.querySelector('input[value="/mnt/tank/vms/isos"]')).checked = true;
    $('[data-mv="save"]').click();
    await vi.waitFor(() => expect(done).toHaveBeenCalled());
    expect(api.put).toHaveBeenCalledWith('/api/vms/household', { images_place: '/mnt/tank/vms/isos' });
  });

  it('says what went wrong and keeps the dialog open', async () => {
    api.put.mockRejectedValueOnce(new Error('Pick a place on a pool.'));
    const done = vi.fn();
    openPlaceDialog('images', server, done);
    $('[data-mv="save"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Not changed: Pick a place on a pool.', 'error'));
    expect(done).not.toHaveBeenCalled();
    expect(document.getElementById('modal-vm-place')).not.toBeNull();
    $('[data-mv="cancel"]').click();
    expect(document.getElementById('modal-vm-place')).toBeNull();
  });

  it('says when the machines can’t be read', async () => {
    api.get.mockRejectedValueOnce(new Error('offline'));
    const modal = openPlaceDialog('machines', server, vi.fn());
    await vi.waitFor(() => expect(modal.textContent).toContain('The machines could not be read.'));
  });

  it('words every reason in the reader’s language, and the server’s sentence for one it doesn’t know', () => {
    for (const why of [
      'running',
      'copying',
      'moving',
      'old_copies',
      'linked',
      'has_links',
      'no_disk',
      'there',
      'space',
    ])
      expect(whyWords({ why, refusal: 'x' })).not.toBe('x');
    expect(whyWords({ why: 'new', refusal: 'Something else.' })).toBe('Something else.');
    expect(String(machinesHtml([]))).toContain('No machines yet.');
  });
});

describe('Remove the old copies', () => {
  const OLD = [
    { id: 'vm-a', name: 'Office PC', bytes: 40 * GB, ready: true },
    { id: 'vm-b', name: 'Den', bytes: 20 * GB, ready: false },
  ];

  it('lists the copies kept, and offers the button once a machine started from its new place', async () => {
    expect(oldCopiesHtml([], true)).toBe('');
    const waiting = String(oldCopiesHtml([OLD[1]], true));
    expect(waiting).toContain('Old copies kept: Den (20 GB).');
    expect(waiting).toContain('Each stays until its machine has started from the new place.');
    expect(waiting).not.toContain('data-set="old-copies"');
    expect(String(oldCopiesHtml(OLD, true))).toContain('data-set="old-copies"');
    expect(String(oldCopiesHtml(OLD, false))).not.toContain('data-set="old-copies"');
    server = house({ places: { machines: '/mnt/fast/vms', images: '', old_copies: OLD } });
    await openVmSettings();
    $('[data-set="old-copies"]').click();
    expect(showDangerConfirm).toHaveBeenCalledWith(
      'Remove the old copies',
      'Delete the old disks of Office PC? They can’t be brought back.',
      expect.any(Function)
    );
  });

  it('deletes only the ready machines’ copies after the yes', async () => {
    const done = vi.fn();
    removeOldCopies(OLD, done);
    await showDangerConfirm.mock.calls[0][2]();
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-a/old-copies/remove', {});
    expect(showToast).toHaveBeenCalledWith('The old copies were deleted.', 'success');
    expect(done).toHaveBeenCalled();
    api.post.mockRejectedValueOnce(new Error('in use'));
    removeOldCopies(OLD, done);
    await showDangerConfirm.mock.calls[1][2]();
    expect(showToast).toHaveBeenCalledWith('Not changed: in use', 'error');
    showDangerConfirm.mockClear();
    removeOldCopies([OLD[1]], done);
    expect(showDangerConfirm).not.toHaveBeenCalled();
  });
});

describe('Save them as they are: the note when a machine could not be saved', () => {
  it('says why in the reader’s language, with Dismiss for someone who manages machines', () => {
    expect(savedNoteHtml({ id: 'vm-a' }, true)).toBe('');
    const note = String(savedNoteHtml({ id: 'vm-a', save_failed: { at: 1797000000, why: 'x', code: 'pci' } }, true));
    expect(note).toContain('Not saved when this Kiboto shut down (');
    expect(note).toContain('A device passed through to it (a graphics card or another PCI card) can’t be saved.');
    expect(note).toContain('It was shut down instead.');
    expect(note).toContain('data-pending="save-ok"');
    const qemu = String(
      savedNoteHtml({ id: 'vm-a', save_failed: { at: 0, why: 'QEMU could not save it.', code: 'qemu' } }, false)
    );
    expect(qemu).toContain('QEMU could not save it.');
    expect(qemu).not.toContain('data-pending');
    for (const code of ['disk', 'extra_disk'])
      expect(String(savedNoteHtml({ save_failed: { code, why: 'x' } }, true))).toContain('qcow2');
  });

  it('Dismiss clears the note on the server', async () => {
    api.get.mockResolvedValue({ vms: [] });
    await runPending('vm a', 'save-ok');
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm%20a/save-note/dismiss', {});
    await flush();
  });
});
