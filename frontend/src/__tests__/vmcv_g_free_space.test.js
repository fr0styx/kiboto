/** vmcv-g: "Free 6 GB" on a machine's Disk fact (its disk made smaller while it is off, the disk as it
 *  was kept until it has started from the smaller one), and the older VM board differences: the new
 *  machine's head with ✕ and its steps, the Express checks' marks, the warning sign on a card's
 *  problem, the outlined "See why and fix", and the snapshots' thumbnails. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { raw } from '../html.js';
import { showDangerConfirm, showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { cardHtml, mainActions } from '../components/vm/card.js';
import { diskAct, factGridHtml, timelineHtml, wholeGb } from '../components/vm/page-overview.js';
import { checkIcon, expressHtml } from '../components/vm/create-picker.js';
import { openVmDialog } from '../components/vm/dialog.js';
import { confirmHtml, freeWhy, openFreeSpaceDialog, openKeptCopyDialog } from '../components/vm/free-space.js';
import { runCardAction } from '../components/vm-manager.js';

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

const GB = 1024 ** 3;
const UBU = {
  id: 'vm-ubu',
  name: 'Ubuntu desktop',
  description: 'Ubuntu 24.04',
  state: 'stopped',
  vcpus: 4,
  ram_gb: 6,
  disk_size_gb: 64,
  reclaim: { bytes: 6.2 * GB, at: 1 },
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const box = (markup) => {
  const el = document.createElement('div');
  el.innerHTML = String(markup);
  return el;
};
const until = async (check) => {
  await vi.waitFor(() => {
    if (!check()) throw new Error('not yet');
  });
};

beforeEach(() => {
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
  vmState.list = [UBU];
  vmState.reload = vi.fn();
  vmState.act = vi.fn();
  vi.mocked(api.get).mockReset();
  vi.mocked(api.post).mockReset();
  vi.mocked(showToast).mockReset();
  vi.mocked(showDangerConfirm).mockReset();
});
afterEach(() => {
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('the Disk fact', () => {
  it('offers Free N GB from 1 GB, and only to people who manage machines', () => {
    const facts = box(factGridHtml(UBU));
    expect([...facts.querySelectorAll('dt')].map((d) => d.textContent)).toContain('Disk');
    expect(facts.querySelector('[data-act="free-space"]').textContent).toBe('Free 6 GB');
    expect(String(diskAct(UBU, false))).toBe('');
    expect(String(diskAct({ ...UBU, reclaim: { bytes: 0.4 * GB } }))).toBe('');
    expect(String(diskAct({ ...UBU, reclaim: null }))).toBe('');
    expect(wholeGb(0.2 * GB)).toBe('1');
  });

  it('names the kept copy while it is there, in place of Free', () => {
    const kept = box(diskAct({ ...UBU, compact_kept: { bytes: 41 * GB, started: false } }));
    expect(kept.querySelector('[data-act="free-kept"]').textContent).toBe('Kept copy: 41 GB');
    expect(kept.querySelector('[data-act="free-space"]')).toBeNull();
  });

  it('opens its dialogs from the page’s buttons', () => {
    vi.mocked(api.get).mockResolvedValue({ why: 'kept' });
    runCardAction('vm-ubu', 'free-space');
    expect($('#modal-vm-free')).not.toBeNull();
    runCardAction('vm-ubu', 'free-kept');
    expect($('#modal-vm-kept')).not.toBeNull();
  });
});

describe('Free N GB', () => {
  it('only says to shut it down while it runs', () => {
    const modal = openFreeSpaceDialog({ ...UBU, state: 'running' });
    expect(modal.textContent).toContain('Shut Ubuntu desktop down first');
    expect(api.get).not.toHaveBeenCalled();
    /** @type {HTMLElement} */ (modal.querySelector('[data-x="stop"]')).click();
    expect(vmState.act).toHaveBeenCalledWith('vm-ubu', 'stop');
    expect($('#modal-vm-free')).toBeNull();
  });

  it('reads the disk, then asks once naming the machine and the space', async () => {
    vi.mocked(api.get).mockResolvedValue({
      why: null,
      reclaim_bytes: 9.3 * GB,
      allocated_bytes: 38 * GB,
      needs_bytes: 39.9 * GB,
      free_bytes: 1600 * GB,
    });
    const modal = openFreeSpaceDialog(UBU);
    const go = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-x="go"]'));
    expect(go.disabled).toBe(true);
    expect(go.title).toBe('Looking at its disk…');
    await /** @type {any} */ (modal).ready;
    expect(api.get).toHaveBeenCalledWith('/api/vms/vm-ubu/free-space');
    expect(go.disabled).toBe(false);
    expect(go.hasAttribute('data-i18n-title')).toBe(false);
    expect(go.textContent).toBe('Free 9 GB');
    expect(modal.querySelector('.smart-modal-title').textContent).toBe('Free 9 GB on Ubuntu desktop?');
    expect(modal.textContent).toContain('About 9 GB comes back');
    expect(modal.textContent).toContain('Ubuntu desktop can’t start while this runs.');
    vi.mocked(api.post).mockResolvedValue({ job_id: 'job:1' });
    vi.mocked(api.get).mockResolvedValue({ active: [], history: [{ id: 'job:1', status: 'done' }] });
    go.click();
    await until(() => vi.mocked(showToast).mock.calls.length > 0);
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-ubu/free-space', {});
    expect(showToast.mock.calls[0][0]).toContain('Ubuntu desktop’s disk is smaller');
    expect(vmState.reload).toHaveBeenCalled();
    expect($('#modal-vm-free')).toBeNull();
  });

  it('says why when it can’t be done, and when the job fails', async () => {
    vi.mocked(api.get).mockResolvedValue({ why: 'snapshots', refusal: 'x' });
    let modal = openFreeSpaceDialog(UBU);
    await /** @type {any} */ (modal).ready;
    expect(modal.textContent).toContain('Its disk holds snapshots');
    expect(/** @type {HTMLElement} */ (modal.querySelector('[data-x="go"]')).hidden).toBe(true);
    vi.mocked(api.get).mockRejectedValue(new Error('Gone'));
    modal = openFreeSpaceDialog(UBU);
    await /** @type {any} */ (modal).ready;
    expect(modal.textContent).toContain('Gone');
    vi.mocked(api.get).mockResolvedValueOnce({ why: null, reclaim_bytes: 2 * GB, needs_bytes: 1, free_bytes: 2 });
    modal = openFreeSpaceDialog(UBU);
    await /** @type {any} */ (modal).ready;
    vi.mocked(api.post).mockResolvedValue({ job_id: 'job:2' });
    vi.mocked(api.get).mockResolvedValue({
      active: [],
      history: [{ id: 'job:2', status: 'error', error: 'The smaller copy does not match it.' }],
    });
    /** @type {HTMLElement} */ (modal.querySelector('[data-x="go"]')).click();
    await until(() => vi.mocked(showToast).mock.calls.length > 0);
    expect(showToast).toHaveBeenCalledWith(
      'The disk was not made smaller: The smaller copy does not match it.',
      'error'
    );
    vi.mocked(api.get).mockResolvedValue({ active: [], history: [{ id: 'job:2', status: 'cancelled' }] });
    /** @type {HTMLElement} */ (modal.querySelector('[data-x="go"]')).click();
    await until(() => !document.getElementById('modal-vm-free'));
  });

  it('says snapshots hold the space and promises none of it now (A11-REL-15)', async () => {
    const held = { ...UBU, reclaim: { bytes: 6.2 * GB, at: 1, held: true } };
    expect(box(diskAct(held)).querySelector('[data-act="free-space"]').textContent).toBe('Make its disk smaller');
    vi.mocked(api.get).mockResolvedValue({
      why: null,
      reclaim_bytes: 9.3 * GB,
      needs_bytes: 39.9 * GB,
      free_bytes: 1600 * GB,
      held_by_snapshots: true,
    });
    const modal = openFreeSpaceDialog(held);
    expect(modal.querySelector('.smart-modal-title').textContent).toBe('Make the disk of Ubuntu desktop smaller?');
    await /** @type {any} */ (modal).ready;
    expect(modal.querySelector('.smart-modal-title').textContent).toBe('Make the disk of Ubuntu desktop smaller?');
    expect(modal.querySelector('[data-x="go"]').textContent).toBe('Make its disk smaller');
    expect(modal.querySelector('.vmfree-held').textContent).toContain(
      'Snapshots of Ubuntu desktop still hold this space: about 9 GB comes back only when they expire.'
    );
    expect(modal.querySelector('.vmfree-gain')).toBeNull();
  });

  it('words every refusal in the reader’s language', () => {
    for (const code of [
      'running',
      'copying',
      'moving',
      'kept',
      'backup',
      'linked',
      'no_disk',
      'format',
      'holes',
      'reads_other',
      'snapshots',
      'encrypted',
      'space',
    ])
      expect(freeWhy(code)).toBeTruthy();
    expect(freeWhy('new', 'The server’s words')).toBe('The server’s words');
    const words = box(confirmHtml('Den', { reclaim_bytes: GB, needs_bytes: GB, free_bytes: 2 * GB })).textContent;
    expect(words).toContain('It needs 1 GB free beside the disk; 2 GB is free.');
  });
});

describe('the kept copy', () => {
  it('stays until the machine has started from the smaller disk', () => {
    const modal = openKeptCopyDialog({ ...UBU, compact_kept: { bytes: 41 * GB, started: false } });
    expect(modal.textContent).toContain('It stays until Ubuntu desktop has run from its smaller disk for a minute.');
    expect(modal.querySelector('[data-x="remove"]')).toBeNull();
    /** @type {HTMLElement} */ (modal.querySelector('[data-x="cancel"]')).click();
    expect($('#modal-vm-kept')).toBeNull();
  });

  it('is removed after a yes once it has started', async () => {
    const modal = openKeptCopyDialog({ ...UBU, compact_kept: { bytes: 41 * GB, started: true } });
    expect(modal.textContent).toContain('has run from its smaller disk');
    /** @type {HTMLElement} */ (modal.querySelector('[data-x="remove"]')).click();
    const [title, question, yes] = vi.mocked(showDangerConfirm).mock.calls[0];
    expect(title).toBe('Remove the kept copy');
    expect(question).toContain('Delete the disk of Ubuntu desktop as it was');
    vi.mocked(api.post).mockResolvedValue({ removed: 1 });
    await yes();
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-ubu/free-space/kept/remove', {});
    expect(showToast).toHaveBeenCalledWith('The kept copy was deleted.', 'success');
    vi.mocked(api.post).mockRejectedValue(new Error('Start it first'));
    await yes();
    expect(showToast).toHaveBeenLastCalledWith('Not changed: Start it first', 'error');
  });
});

describe('the older board differences', () => {
  it('heads the new machine page with ✕, its title and the steps, without window buttons', () => {
    document.body.innerHTML = '<div id="host"></div>';
    const { modal } = openVmDialog({
      id: 'modal-x',
      title: 'New machine',
      host: $('#host'),
      aside: raw('<ol class="vmcr-steps"><li>1</li></ol>'),
      body: 'b',
    });
    const head = modal.querySelector('.vmx-page-head');
    expect(head.firstElementChild.classList.contains('vmx-page-x')).toBe(true);
    expect(head.querySelector('.smart-modal-title').textContent).toBe('New machine');
    expect(head.lastElementChild.classList.contains('vmcr-steps')).toBe(true);
    expect(modal.querySelector('.smart-modal-header')).toBeNull();
    /** @type {HTMLElement} */ (head.querySelector('.vmx-page-x')).click();
    expect($('#modal-x')).toBeNull();
  });

  it('marks the Express checks with a tick, a warning sign or an arrow', () => {
    expect(String(checkIcon('ok'))).toContain('M5 12.5');
    expect(String(checkIcon('warn'))).toContain('M12 4l9 16');
    expect(String(checkIcon(''))).toContain('M12 4v11');
    expect(String(checkIcon('other'))).toContain('M12 4v11');
    const s = {
      choice: 'download',
      name: 'HA',
      hw: { vcpus: 2, ram_gb: 4, disk_size_gb: 32 },
      entry: { size_formatted: '1 GB' },
    };
    const el = box(expressHtml(s, { memory_budget: { safe_headroom_gb: 8 } }));
    expect(
      [...el.querySelectorAll('.vmcr-checks > span')].map((c) => c.firstElementChild.getAttribute('class'))
    ).toEqual(['vmcr-chk', 'vmcr-chk']);
  });

  it('puts a warning sign on a card’s problem and draws See why and fix outlined', () => {
    const fed = { ...UBU, id: 'vm-fed', name: 'Fedora test', ram_gb: 10, reclaim: null };
    const card = box(cardHtml(fed, { mem: { safe_headroom_gb: 8 } }));
    expect(card.querySelector('.vmx-problem svg')).not.toBeNull();
    const main = box(mainActions(fed, true, true, false, true)).querySelector('.vmx-main');
    expect(main.classList.contains('is-outline')).toBe(true);
    expect(main.textContent).toBe('See why and fix');
  });

  it('gives each snapshot a thumbnail in the machine’s colour', () => {
    const snaps = [{ name: 'auto-1', description: 'Automatic', created_at: 1 }];
    const el = box(timelineHtml({ ...UBU, os_family: 'linux' }, snaps, null));
    expect(el.querySelectorAll('.vmov-thumb').length).toBe(2);
    expect(el.querySelector('.vmov-thumb').getAttribute('data-hue')).toMatch(/^[0-4]$/);
  });
});
