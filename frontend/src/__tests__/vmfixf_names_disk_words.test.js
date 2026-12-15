/** VM trial on the test machine (vmfixf): the copy and restore dialogs say the name rule in words
 *  under the field (not only a red border), and an export or cloud image is deleted as a disk image,
 *  not as an "ISO". */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showConfirmToast, showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { openCloneDialog } from '../components/vm/clone-export.js';
import { restoreAsNew } from '../components/vm/backups.js';
import { deleteWords, openIsoManagerModal } from '../components/vm/iso-manager.js';
import { nameFieldOk, nameRuleHtml } from '../components/vm/words.js';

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

const RULE = 'A name has 2 to 64 characters. Spaces are fine; / \\ < > " and ` are not.';
const IMAGES = [
  { name: 'debian.iso', path: '/isos/debian.iso', size_formatted: '0.6 GB' },
  {
    name: 'Office PC 2-disk0.qcow2',
    path: '/isos/exports/Office PC 2-disk0.qcow2',
    size_formatted: '3 GB',
    disk_image: true,
  },
];
const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));

beforeEach(() => {
  vi.clearAllMocks();
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/isos?with_disks=true') return IMAGES;
    if (url === '/api/vms/telemetry') return { iso_dir: '/isos', memory_budget: {}, cpu_capacity: {} };
    return [];
  });
  api.delete.mockResolvedValue({ status: 'ok' });
  document.body.innerHTML = '<div id="vm-desktop-icon"></div><div class="vmdi" id="vm-discs" hidden></div>';
  vmState.list = [{ id: 'vm-a', name: 'Office PC' }];
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
});
afterEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = undefined;
  document.getElementById('modal-iso-manager')?.remove();
});

describe('the name rule in words (2)', () => {
  it('is hidden under the field until a name breaks it, then said and the field marked', () => {
    document.body.innerHTML = `<input id="n" aria-describedby="r" value="a/b">${nameRuleHtml('r')}`;
    const input = /** @type {HTMLInputElement} */ ($('#n'));
    const rule = $('#r');
    expect(rule.hidden).toBe(true);
    expect(rule.textContent).toBe(RULE);
    expect(nameFieldOk(input, rule)).toBe(false);
    expect(rule.hidden).toBe(false);
    expect(rule.classList.contains('is-bad')).toBe(true);
    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(document.activeElement).toBe(input);
    input.value = 'Office PC 2';
    input.dispatchEvent(new Event('input'));
    expect(input.hasAttribute('aria-invalid')).toBe(false);
    expect(rule.classList.contains('is-bad')).toBe(false);
    expect(nameFieldOk(input, rule)).toBe(true);
  });

  it('the copy dialog says the rule under its field and sends nothing', () => {
    const modal = openCloneDialog({ id: 'vm-a', name: 'Office PC' });
    const input = /** @type {HTMLInputElement} */ (modal.querySelector('#vmx-clone-name'));
    expect(input.getAttribute('aria-describedby')).toBe('vmx-clone-name-rule');
    const rule = /** @type {HTMLElement} */ (modal.querySelector('#vmx-clone-name-rule'));
    expect(rule.hidden).toBe(true);
    input.value = 'bad/name';
    /** @type {HTMLElement} */ (modal.querySelector('[data-x="go"]')).click();
    expect(rule.hidden).toBe(false);
    expect(rule.textContent).toBe(RULE);
    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('restoring as a new machine says the rule too, linked to its field', () => {
    restoreAsNew({ id: 'b1', vm_name: 'Office PC' });
    const input = /** @type {HTMLInputElement} */ ($('#vmx-restore-name'));
    expect(input.getAttribute('aria-describedby')).toBe('vmx-restore-name-rule');
    input.value = 'x';
    /** @type {HTMLElement} */ ($('#modal-vm-restore-new [data-x="go"]')).click();
    expect($('#vmx-restore-name-rule').classList.contains('is-bad')).toBe(true);
    expect(api.post).not.toHaveBeenCalled();
  });
});

describe('a disk image is deleted as a disk image (3)', () => {
  it('words the prompt and toasts for what is deleted', () => {
    const disk = deleteWords('Office PC 2-disk0.qcow2', true);
    expect(disk.title).toBe('Delete disk image');
    expect(disk.done).toBe('Disk image “Office PC 2-disk0.qcow2” was deleted.');
    expect(disk.failed('busy')).toBe('The disk image was not deleted: busy');
    expect(`${disk.title} ${disk.done}`).not.toContain('ISO');
    expect(deleteWords('debian.iso', false).title).toBe('Delete disc image'); // plain words: no 'ISO' (VMDiscs)
  });

  it('Disc images asks and answers in disk-image words for an export', async () => {
    await openIsoManagerModal('local');
    await flush();
    const more = [...$('#vm-discs').querySelectorAll('.vmdi-more .vmx-menu-btn')];
    expect(more.map((b) => b.getAttribute('aria-label'))).toEqual([
      'More for debian.iso',
      'More for Office PC 2-disk0.qcow2',
    ]);
    /** @type {HTMLElement} */ (more[1]).click();
    /** @type {HTMLElement} */ (more[1].closest('.vmx-menu-wrap').querySelector('[data-cmd="delete"]')).click();
    expect(showConfirmToast.mock.calls[0][0]).toBe('Delete disk image');
    await showConfirmToast.mock.calls[0][2]();
    expect(api.delete).toHaveBeenCalledWith(
      `/api/vms/isos?path=${encodeURIComponent('/isos/exports/Office PC 2-disk0.qcow2')}`
    );
    expect(showToast).toHaveBeenCalledWith('Disk image “Office PC 2-disk0.qcow2” was deleted.', 'info');
  });
});
