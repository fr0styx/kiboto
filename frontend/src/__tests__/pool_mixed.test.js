// Drives of different sizes (mkt-t): the space a btrfs two-copy pool gives, said before anything is made,
// the guided path of the new-pool sheet, and the same sum in "Add a drive".
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';

vi.mock('../toast.js', async (importOriginal) => {
  const mod = await importOriginal();
  return { ...mod, showPromptToast: (title, msg, def, onOk) => onOk(globalThis.__mixedAnswers?.shift() ?? '') };
});

const { fits, poolSpace, mirrorSpace, sizeText, spaceLines, growLines, showLines } =
  await import('../components/pool-mixed.js');
const { openCreateStoragePoolModal } = await import('../components/chassis-visualizer.js');
const { bodyHtml, follow } = await import('../components/pool-grow.js');

const TB = 1e12;
const page = readFileSync(resolve(__dirname, '..', 'windows', 'management-window.html'), 'utf8');
const SHEET = page.slice(
  page.indexOf('<div id="modal-create-storage-pool"'),
  page.indexOf('<!-- Rename Storage Pool Modal -->')
);

const MIB = 1024 * 1024;
const GIB = 1024 * MIB;
const OWN = GIB + 32 * MIB; // btrfs's own first pieces on a pool over 50 GiB
const G = 1e9;

describe('what fits on drives of different sizes, per btrfs profile', () => {
  // [profile, drives' free bytes, what fits]: the same table as tests/test_poolfix1_btrfs_space.py
  const table = [
    ['single', [4 * TB, 4 * TB, 4 * TB], 12 * TB],
    ['single', [12 * TB, 4 * TB, 6 * TB], 22 * TB],
    ['raid0', [12 * TB, 4 * TB, 6 * TB], 22 * TB],
    ['dup', [4 * TB], 2 * TB],
    ['raid1', [4 * TB, 4 * TB, 4 * TB], 6 * TB],
    ['raid1', [12 * TB, 4 * TB, 6 * TB], 10 * TB],
    ['raid1', [12 * TB, 2 * TB], 2 * TB],
    ['raid1', [1 * TB, 1 * TB, 1 * TB, 1 * TB, 4 * TB], 4 * TB],
    ['raid1', [4 * TB], 0],
    ['raid1c3', [4 * TB, 4 * TB, 4 * TB], 4 * TB],
    ['raid1c3', [12 * TB, 4 * TB, 6 * TB], 4 * TB],
    ['raid1c3', [4 * TB, 4 * TB, 4 * TB, 4 * TB, 4 * TB], (20 * TB) / 3],
    ['raid1c4', [12 * TB, 4 * TB, 6 * TB], 0],
    ['raid1c4', [1 * TB, 1 * TB, 1 * TB, 1 * TB, 4 * TB], (4 * TB) / 3],
    ['raid10', [12 * TB, 4 * TB, 6 * TB], 10 * TB],
    ['raid10', [1 * TB, 1 * TB, 1 * TB, 1 * TB, 4 * TB], (8 * TB) / 3],
    ['raid10', [4 * TB, 4 * TB, 4 * TB, 4 * TB], 8 * TB],
    ['raid5', [4 * TB, 4 * TB, 4 * TB], 8 * TB],
    ['raid5', [12 * TB, 4 * TB, 6 * TB], 10 * TB],
    ['raid6', [1 * TB, 1 * TB, 1 * TB, 1 * TB, 4 * TB], 3 * TB],
  ];
  it.each(table)('%s on %j holds %d', (profile, free, held) => {
    expect(Math.abs(fits(profile, free) - held) / Math.max(held, 1)).toBeLessThan(0.001);
  });

  it('a profile it does not know: no answer', () => {
    expect(fits('raid7', [4 * TB, 4 * TB])).toBeNull();
    expect(fits('RAID1', [4 * TB, 4 * TB])).toBe(4 * TB);
  });

  it('striped profiles with drives left out wait for the others to come down to them', () => {
    // three equal drives in raid10: two at a time, all three used in turn
    expect(Math.abs(fits('raid10', [4 * TB, 4 * TB, 4 * TB]) - 6 * TB) / (6 * TB)).toBeLessThan(0.001);
    expect(fits('raid10', [4 * TB])).toBe(0);
    expect(fits('raid6', [4 * TB, 4 * TB])).toBe(0);
  });
});

describe('the space of a two-copy btrfs pool', () => {
  it("equal drives: half of them, less btrfs's own first pieces", () => {
    expect(mirrorSpace([4 * TB, 4 * TB])).toMatchObject({ usable: 4 * TB - MIB - OWN, unused: 0 });
    expect(mirrorSpace([4 * TB, 4 * TB, 4 * TB])).toMatchObject({ unused: 0 });
    expect(mirrorSpace([4 * TB, 4 * TB, 4 * TB]).usable).toBe(6 * TB - 1.5 * MIB - OWN);
  });

  it('mixed drives: the largest pairs with the others', () => {
    expect(mirrorSpace([12 * TB, 4 * TB, 6 * TB])).toMatchObject({
      usable: 10 * TB - 2 * MIB - OWN,
      unused: 2 * TB,
      largest: 12 * TB,
    });
    expect(mirrorSpace([8 * TB, 4 * TB, 4 * TB])).toMatchObject({ usable: 8 * TB - 2 * MIB - OWN, unused: 0 });
    expect(mirrorSpace([3 * TB, 2 * TB, 2 * TB]).usable).toBe(3.5 * TB - 1.5 * MIB - OWN);
  });

  it('one big drive: only as much as the others hold', () => {
    expect(mirrorSpace([12 * TB, 2 * TB])).toMatchObject({ usable: 2 * TB - MIB - OWN, unused: 10 * TB });
  });

  it('small drives: what the pool really held in a trial (1, 1.5 and 3 GiB: 2.38 GB)', () => {
    const space = mirrorSpace([GIB, 1.5 * GIB, 3 * GIB]);
    expect(space.usable).toBe(2.5 * GIB - 2 * MIB - 288 * MIB);
    expect(Math.abs(space.usable - 2382364672) / 2382364672).toBeLessThan(0.01);
    expect(spaceLines([GIB, 1.5 * GIB, 3 * GIB])[0]).toContain('about 2.4 GB of space');
    expect(poolSpace('raid10', [GIB, GIB, GIB, GIB]).usable).toBe(2 * GIB - 2 * MIB - 288 * MIB);
    expect(poolSpace('raid7', [GIB, GIB]).usable).toBe(0);
  });

  it('fewer than two drives give nothing; unknown sizes are left out', () => {
    expect(mirrorSpace([12 * TB])).toMatchObject({ drives: 1, usable: 0, unused: 0 });
    expect(mirrorSpace([])).toMatchObject({ drives: 0, usable: 0 });
    expect(mirrorSpace([0, 'x', 4 * TB])).toMatchObject({ drives: 1, usable: 0 });
  });

  it('says sizes as drive labels do', () => {
    expect(sizeText(2.38 * G)).toBe('2.4 GB');
    expect(sizeText(12 * G)).toBe('12 GB');
    expect(sizeText(12 * TB)).toBe('12 TB');
    expect(sizeText(1.5 * TB)).toBe('1.5 TB');
    expect(sizeText(500e9)).toBe('500 GB');
  });

  it('says the space, that any one drive may fail, and what stays unused', () => {
    expect(spaceLines([12 * TB])).toEqual(['Choose at least two drives: every file is kept on two of them.']);
    const lines = spaceLines([12 * TB, 4 * TB, 6 * TB]);
    expect(lines[0]).toBe(
      'These drives give about 10 TB of space. Every file is kept on two drives, so any one drive may fail without losing a file.'
    );
    expect(lines[1]).toBe('2 TB of the 12 TB drive stays unused until you add another drive.');
    expect(spaceLines([4 * TB, 4 * TB])).toHaveLength(1);
  });

  it('says the space after adding a drive beside the space now', () => {
    expect(growLines([4 * TB, 4 * TB], [8 * TB])).toEqual([
      'With this drive the pool gives about 8 TB of space (now 4 TB). Any one drive may still fail.',
    ]);
    expect(growLines([2 * TB, 2 * TB], [12 * TB])[1]).toBe(
      '8 TB of the 12 TB drive stays unused until you add another drive.'
    );
    const box = document.createElement('div');
    showLines(box, ['a', '<b>']);
    expect([...box.querySelectorAll('p')].map((p) => p.textContent)).toEqual(['a', '<b>']);
    expect(box.hidden).toBe(false);
    showLines(null, ['ignored']);
  });
});

describe('the new-pool sheet', () => {
  let post;
  beforeEach(() => {
    document.body.innerHTML = SHEET;
    vi.spyOn(api, 'get').mockImplementation((url) =>
      Promise.resolve(
        url === '/api/storage/overview'
          ? {
              unassigned_disks: [
                { dev: 'sdb', size: '12 TB', size_bytes: 12 * TB, model: 'Big' },
                { dev: 'sdc', size: '4 TB', size_bytes: 4 * TB, model: 'Small' },
                { dev: 'sdd', size: '6 TB', size_bytes: 6 * TB, model: 'Middle' },
              ],
            }
          : {}
      )
    );
    post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'provisioned', name: 'vault' });
  });
  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  const $ = (sel) => document.querySelector(sel);
  const tick = (...devs) => {
    for (const box of document.querySelectorAll('input[name="pool-disk"]')) box.checked = devs.includes(box.value);
    $('#create-pool-disks-container').dispatchEvent(new Event('change', { bubbles: true }));
  };
  const choose = (path) => {
    const radio = $(`input[name="create-pool-path"][value="${path}"]`);
    radio.checked = true;
    radio.dispatchEvent(new Event('change', { bubbles: true }));
  };
  const submit = () => $('#create-pool-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

  it('tells equal drives apart, and never lists the system disk', async () => {
    const drives = [
      { dev: 'sda', size_bytes: 4 * TB, model: 'Twin', serial: 'WD-000000AAAA11' },
      { dev: 'sdb', size_bytes: 4 * TB, model: 'Twin', serial: 'WD-000000BBBB22' },
      { dev: 'nvme0n1', size_bytes: TB, model: 'System', role: 'os' },
    ];
    let overview = null; // it did not answer: every drive is asked for
    api.get.mockImplementation(async (url) =>
      url === '/api/storage/overview' ? overview : url === '/api/storage/disks' ? { disks: drives } : {}
    );
    await openCreateStoragePoolModal();
    const listed = () => [...document.querySelectorAll('input[name="pool-disk"]')].map((b) => b.value);
    expect(listed()).toEqual(['sda', 'sdb']);
    expect($('#create-pool-disks-container').textContent).toContain('Serial …\u2060AAAA11');
    expect($('#create-pool-disks-container').textContent).toContain('Serial …\u2060BBBB22');
    overview = { unassigned_disks: [] }; // none free is an answer
    await openCreateStoragePoolModal();
    expect(listed()).toEqual([]);
    expect($('#create-pool-disks-container').textContent).toContain('No free drives');
  });

  it('closes on Escape by itself: neither its own question nor what is under it takes that key', async () => {
    const under = vi.fn();
    document.addEventListener('keydown', under);
    const escape = () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await openCreateStoragePoolModal();
    const sheet = $('#modal-create-storage-pool');
    document.body.insertAdjacentHTML('beforeend', '<div id="confirm-toast-modal" style="display: flex"></div>');
    escape(); // the question's own
    expect(sheet.classList.contains('open')).toBe(true);
    expect(under).toHaveBeenCalledTimes(1);
    $('#confirm-toast-modal').style.display = 'none';
    escape();
    expect(sheet.classList.contains('open')).toBe(false);
    expect(under).toHaveBeenCalledTimes(1);
    escape(); // closed: the key is everyone's again
    expect(under).toHaveBeenCalledTimes(2);
    document.removeEventListener('keydown', under);
  });

  it('opens on the same-size path, as before', async () => {
    await openCreateStoragePoolModal();
    expect($('input[name="create-pool-path"][value="same"]').checked).toBe(true);
    expect($('#create-pool-form').classList.contains('is-mixed')).toBe(false);
    expect($('#create-pool-mixed-sum').hidden).toBe(true);
    expect($('input[name="pool-disk"][value="sdb"]').dataset.size).toBe(String(12 * TB));

    $('#create-pool-name').value = 'vault';
    $('#create-pool-fs').value = 'zfs';
    $('#create-pool-fs').dispatchEvent(new Event('change'));
    $('#create-pool-profile').value = 'mirror';
    tick('sdc', 'sdd');
    globalThis.__mixedAnswers = ['vault', 'pw'];
    submit();
    await vi.waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][1]).toMatchObject({ fs_type: 'zfs', profile: 'mirror', disks: ['sdc', 'sdd'] });
  });

  it('the guided path says the space first and makes a btrfs pool with two copies', async () => {
    await openCreateStoragePoolModal();
    $('#create-pool-fs').value = 'zfs';
    $('#create-pool-fs').dispatchEvent(new Event('change'));
    choose('mixed');
    expect($('#create-pool-form').classList.contains('is-mixed')).toBe(true);
    expect($('#create-pool-fs').value).toBe('btrfs');
    expect($('#create-pool-profile').value).toBe('raid1');
    expect($('#create-pool-mixed-sum').textContent).toContain('Choose at least two drives');

    tick('sdb', 'sdc', 'sdd');
    const said = $('#create-pool-mixed-sum').textContent;
    expect(said).toContain('about 10 TB of space');
    expect(said).toContain('any one drive may fail');
    expect(said).toContain('2 TB of the 12 TB drive stays unused until you add another drive.');

    $('#create-pool-name').value = 'vault';
    tick('sdb');
    submit();
    await vi.waitFor(() =>
      expect($('#create-pool-error-box').textContent).toBe(
        'Choose at least two drives: every file is kept on two of them.'
      )
    );
    expect(post).not.toHaveBeenCalled();

    tick('sdb', 'sdc', 'sdd');
    globalThis.__mixedAnswers = ['vault', 'pw'];
    submit();
    await vi.waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][1]).toMatchObject({ fs_type: 'btrfs', profile: 'raid1', disks: ['sdb', 'sdc', 'sdd'] });

    choose('same');
    expect($('#create-pool-form').classList.contains('is-mixed')).toBe(false);
    expect($('#create-pool-mixed-sum').hidden).toBe(true);
  });

  it('a sheet opened again starts on the same-size path', async () => {
    await openCreateStoragePoolModal();
    choose('mixed');
    await openCreateStoragePoolModal();
    expect($('input[name="create-pool-path"][value="same"]').checked).toBe(true);
    expect($('#create-pool-form').classList.contains('is-mixed')).toBe(false);
    expect(document.querySelectorAll('#create-pool-path, #create-pool-mixed-sum')).toHaveLength(2);
    expect($('#create-pool-fs').parentElement.classList.contains('pmx-same-only')).toBe(true);
    expect($('#create-pool-profile').closest('.cpool-grid-box').classList.contains('pmx-same-only')).toBe(true);
  });
});

describe('Add a drive to a two-copy btrfs pool', () => {
  const plan = (profile) => ({
    pool: 'media',
    ways: [{ way: 'add', to: '', label: '', count: 1, min: 1, profile, sizes: [4 * TB, 4 * TB] }],
    drives: [{ path: '/dev/vdg', dev: 'vdg', size_bytes: 8 * TB }],
    progress: { running: false, percent: null },
  });
  const open = (p) => {
    const el = document.createElement('div');
    el.innerHTML = bodyHtml(p) + '<button id="pg-start" disabled></button>';
    document.body.replaceChildren(el);
    return el;
  };

  it('shows the space with the ticked drive before anything is added', () => {
    const dlg = open(plan('raid1'));
    follow(dlg, plan('raid1'));
    expect(dlg.querySelector('#pg-space').hidden).toBe(true);
    dlg.querySelector('input[name="pg-drive"]').checked = true;
    follow(dlg, plan('raid1'));
    expect(dlg.querySelector('#pg-space').hidden).toBe(false);
    expect(dlg.querySelector('#pg-space').textContent).toContain('about 8 TB of space (now 4 TB)');
  });

  it('says nothing of the kind for other layouts', () => {
    const dlg = open(plan('single'));
    dlg.querySelector('input[name="pg-drive"]').checked = true;
    follow(dlg, plan('single'));
    expect(dlg.querySelector('#pg-space').hidden).toBe(true);
  });
});
