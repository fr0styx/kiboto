// The layout a new pool starts on follows the free drives, a hand-picked one stays, and the sheet's
// buttons are outside the part that scrolls.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api.js';

const { bestLayout } = await import('../components/pool-layout.js');
const { openCreateStoragePoolModal } = await import('../components/chassis-visualizer.js');

const page = readFileSync(resolve(__dirname, '..', 'windows', 'management-window.html'), 'utf8');
const SHEET = page.slice(
  page.indexOf('<div id="modal-create-storage-pool"'),
  page.indexOf('<!-- Rename Storage Pool Modal -->')
);
const ALONE = 'A single drive has no second copy: if it fails, its files are lost.';
const $ = (sel) => /** @type {any} */ (document.querySelector(sel));

describe('the layout a new pool starts on', () => {
  let free;
  beforeEach(() => {
    document.body.innerHTML = SHEET;
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url === '/api/storage/overview'
        ? { unassigned_disks: Array.from({ length: free }, (_, i) => ({ dev: `vd${'bcdefg'[i]}`, size_bytes: 4e12 })) }
        : {}
    );
  });
  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  const open = async (n) => {
    free = n;
    await openCreateStoragePoolModal();
  };
  const pick = (id, value) => {
    $(id).value = value;
    $(id).dispatchEvent(new Event('change', { bubbles: true }));
  };
  const fs = (value) => pick('#create-pool-fs', value);
  const byHand = (value) => pick('#create-pool-profile', value);
  const path = (value) => $(`input[name="create-pool-path"][value="${value}"]`).click();
  const layout = () => $('#create-pool-profile').value;
  const note = () => ($('#create-pool-one-drive').hidden ? '' : $('#create-pool-one-drive').textContent);

  it.each([
    [1, 'single', 'single'],
    [2, 'raid1', 'mirror'],
    [3, 'raid1', 'mirror'],
    [4, 'raid1', 'raidz2'],
    [6, 'raid1', 'raidz2'],
  ])('%d free drives: %s with btrfs, %s with ZFS', async (n, btrfs, zfs) => {
    await open(n);
    expect(layout()).toBe(btrfs);
    fs('zfs');
    expect(layout()).toBe(zfs);
    fs('ext4');
    expect(layout()).toBe('single');
    fs('btrfs');
    expect(layout()).toBe(btrfs);
    expect(document.querySelectorAll('input[name="pool-disk"]:checked')).toHaveLength(0); // it gets erased
  });

  it('every layout it starts on can be made of the free drives, as the server counts them', () => {
    const rules = readFileSync(resolve(__dirname, '../../../backend/hardware/pal/pool_rules.py'), 'utf8');
    const needs = JSON.parse(`{${/^LAYOUTS = \{([\s\S]*?)^\}/m.exec(rules)[1].replace(/,\s*$/, '')}}`);
    for (const kind of Object.keys(needs))
      for (let n = 1; n <= 8; n++) expect(needs[kind][bestLayout(kind, n)], `${kind} on ${n}`).toBeLessThanOrEqual(n);
  });

  it('says that a single drive has no second copy, and only then', async () => {
    await open(1);
    expect(note()).toBe(ALONE);
    expect($('#create-pool-profile').getAttribute('aria-describedby')).toBe('create-pool-one-drive');
    for (const kind of ['zfs', 'ext4', 'btrfs']) {
      fs(kind);
      expect(note()).toBe(ALONE);
    }
    byHand('raid1');
    expect(note()).toBe('');
    await open(2); // the same sheet, a second drive put in
    expect(note()).toBe('');
    expect(layout()).toBe('raid1');
    expect(document.querySelectorAll('#create-pool-one-drive')).toHaveLength(1);
  });

  it('never changes a layout picked by hand', async () => {
    await open(6);
    byHand('raid10');
    fs('zfs'); // has no such layout: the best one
    expect(layout()).toBe('raidz2');
    byHand('mirror');
    fs('btrfs'); // the same layout, by its name there
    expect(layout()).toBe('raid1');
    byHand('single');
    fs('zfs');
    expect(layout()).toBe('single');
    path('mixed');
    path('same');
    expect([$('#create-pool-fs').value, layout()]).toEqual(['zfs', 'single']);
  });

  it('keeps a layout picked while the drives are still looked for', async () => {
    free = 1;
    const opening = openCreateStoragePoolModal();
    byHand('raid0');
    await opening;
    expect(layout()).toBe('raid0');
  });

  it('is right again after the choice for drives of different sizes', async () => {
    await open(1);
    path('mixed');
    path('same');
    expect(layout()).toBe('single');
    expect(note()).toBe(ALONE);
    fs('zfs');
    path('mixed');
    expect($('#create-pool-fs').value).toBe('btrfs');
    path('media');
    path('same');
    expect([$('#create-pool-fs').value, layout()]).toEqual(['zfs', 'single']);
  });

  it('keeps the buttons and what went wrong outside the part that scrolls', async () => {
    await open(3);
    await vi.waitFor(() => expect($('#create-pool-media')).not.toBeNull());
    const scrolls = $('#create-pool-form > .smart-modal-body');
    const inside = ['create-pool-path', 'create-pool-disks-container', 'create-pool-one-drive', 'create-pool-media'];
    for (const id of inside) expect(scrolls.contains($(`#${id}`)), id).toBe(true);
    const outside = ['create-pool-error-box', 'modal-create-pool-cancel-btn', 'create-pool-submit-btn'];
    for (const id of outside) {
      expect(scrolls.contains($(`#${id}`)), id).toBe(false);
      expect($('#create-pool-form').contains($(`#${id}`)), id).toBe(true);
    }
  });
});
