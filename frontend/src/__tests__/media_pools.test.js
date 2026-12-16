// Media pools, the screens (mkt-v2): the new-pool sheet's third choice, the rows in Settings › Storage, and
// the pool's own page (protection line, Protect now, a held sync's two choices, the replace guide, Remove
// pool with the typed name and the password).
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';

const said = vi.hoisted(() => ({ answers: [], toasts: [], dangers: [] }));
vi.mock('../toast.js', async (importOriginal) => {
  const mod = await importOriginal();
  return {
    ...mod,
    showPromptToast: (title, msg, def, onOk, onCancel) => {
      const next = said.answers.shift();
      return next === null ? onCancel?.() : onOk(next ?? '');
    },
    showDangerConfirm: (title, msg, onOk, onCancel, options) => {
      said.dangers.push({ title, msg, options });
      return said.answers.shift() === false ? onCancel() : onOk();
    },
    showToast: (msg, kind) => said.toasts.push([msg, kind]),
  };
});

const media = await import('../components/media-pools.js');
const { openCreateStoragePoolModal } = await import('../components/chassis-visualizer.js');
const { mediaPlan, protectionLine, driveLine, kindLine, slotName, fitsPlace, sizeText } = media;

const TB = 1e12;
const NOW = Date.UTC(2026, 11, 16, 12, 0, 0) / 1000;
const page = readFileSync(resolve(__dirname, '..', 'windows', 'management-window.html'), 'utf8');
const SHEET = page.slice(
  page.indexOf('<div id="modal-create-storage-pool"'),
  page.indexOf('<!-- Rename Storage Pool Modal -->')
);

const pool = (over = {}) => ({
  name: 'vault',
  fs: 'ext4',
  mountpoint: '/mnt/storage/vault',
  mounted: true,
  space_bytes: 10 * TB,
  drives: [
    { slot: 'd1', role: 'data', device: 'sdb', size_bytes: 6 * TB, mounted: true, health: 'ok', fs: 'ext4' },
    { slot: 'd2', role: 'data', device: 'sdc', size_bytes: 4 * TB, mounted: true, health: '', fs: 'ext4' },
    { slot: 'p1', role: 'parity', device: 'sdd', size_bytes: 6 * TB, mounted: true, health: 'ok', fs: 'ext4' },
  ],
  last_sync_ok_at: NOW - 3600,
  not_protected: 12,
  looked_at: NOW - 3600,
  last_scrub_at: null,
  run: null,
  held: null,
  schedule: { sync_at: '03:00', scrub_day: 'sun' },
  ...over,
});

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW * 1000);
  said.answers = [];
  said.toasts = [];
  said.dangers = [];
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('what the sheet says before a media pool is made', () => {
  const drives = [
    { dev: 'sdb', size: 6 * TB },
    { dev: 'sdc', size: 4 * TB },
    { dev: 'sdd', size: 6 * TB },
  ];

  it('needs a drive for files and a safety drive', () => {
    expect(mediaPlan([], []).problem).toContain('Choose at least two drives');
    expect(mediaPlan(drives.slice(0, 1), ['sdb']).ok).toBe(false);
    expect(mediaPlan(drives, []).ok).toBe(false);
    expect(mediaPlan(drives, ['sdx']).ok).toBe(false);
  });

  it('refuses a safety drive smaller than the largest drive for files, in plain words', () => {
    expect(mediaPlan(drives, ['sdc']).problem).toBe(
      'The safety drive sdc (4 TB) is smaller than the largest drive for files (6 TB). Choose a safety drive at least as large.'
    );
  });

  it('says the space of the drives for files', () => {
    expect(mediaPlan(drives, ['sdd'])).toEqual({
      ok: true,
      problem: '',
      lines: ['These drives give about 10 TB for files. The safety drive holds no files of its own.'],
    });
    expect(sizeText(1.5 * TB)).toBe('1.5 TB');
    expect(sizeText(500e9)).toBe('500 GB');
  });
});

describe('a media pool in words', () => {
  it('says how well the files are protected', () => {
    expect(protectionLine(pool({ run: { action: 'sync', status: 'running', percent: 42 } }), NOW)).toEqual([
      'Protecting the files now: 42% done',
      'busy',
    ]);
    expect(protectionLine(pool({ run: { action: 'fix', status: 'running', percent: null } }), NOW)).toEqual([
      'Rebuilding a drive',
      'busy',
    ]);
    expect(protectionLine(pool({ held: { removed: 80 } }), NOW)[1]).toBe('warn');
    expect(protectionLine(pool({ run: { status: 'error', reason: 'empty_drive' } }), NOW)[0]).toContain(
      'a drive for files is empty or missing'
    );
    expect(protectionLine(pool({ run: { status: 'error', reason: 'failed' } }), NOW)[0]).toContain('did not finish');
    expect(protectionLine(pool({ last_sync_ok_at: null }), NOW)).toEqual([
      'Not protected yet: the first safety copy is made tonight at 03:00, or now with Protect now.',
      'warn',
    ]);
    const stale = protectionLine(pool({ last_sync_ok_at: NOW - 4 * 86400 }), NOW);
    expect(stale[0]).toContain('more than three days ago');
    expect(stale[1]).toBe('warn');
    expect(protectionLine(pool({ not_protected: 0 }), NOW)[1]).toBe('ok');
    const some = protectionLine(pool(), NOW);
    expect(some[0]).toMatch(/^Protected up to .*\. Files changed since, not protected yet: 12$/);
    expect(some[1]).toBe('idle');
    expect(protectionLine(pool({ not_protected: null }), NOW)[0]).toContain('protected by the next sync');
  });

  it('says each drive and what the pool is made of', () => {
    expect(kindLine(pool())).toBe('Media pool · Drives: 3 · ext4');
    expect(kindLine(pool({ fs: 'xfs' }))).toBe('Media pool · Drives: 3 · XFS');
    expect(slotName('d2')).toBe('Drive for files 2');
    expect(slotName('p1')).toBe('Safety drive');
    expect(slotName('p2')).toBe('Second safety drive');
    expect(driveLine({ device: 'sdb', size_bytes: 6 * TB, mounted: true, health: 'ok' })).toEqual([
      'sdb · 6 TB · healthy',
      'ok',
    ]);
    expect(driveLine({ device: 'sdb', size_bytes: 6 * TB, mounted: true, health: 'now' })[1]).toBe('warn');
    expect(driveLine({ device: 'sdd', size_bytes: 3 * TB, mounted: true, health: 'watch' })[1]).toBe('warn');
    expect(driveLine({ device: '', size_bytes: 6 * TB, mounted: false })).toEqual(['? · 6 TB · missing', 'warn']);
  });

  it('offers a place only drives large enough for it', () => {
    const free = [
      { dev: 'sde', size_bytes: 3 * TB },
      { dev: 'sdf', size_bytes: 4 * TB },
      { dev: 'sdg', size_bytes: 8 * TB },
    ];
    expect(fitsPlace(pool(), 'd2', free).map((d) => d.dev)).toEqual(['sdf', 'sdg']);
    expect(fitsPlace(pool(), 'p1', free).map((d) => d.dev)).toEqual(['sdg']);
  });
});

describe('the new-pool sheet: Media pool', () => {
  let post;
  let available;
  beforeEach(() => {
    available = true;
    document.body.innerHTML = SHEET;
    vi.spyOn(api, 'get').mockImplementation((url) =>
      Promise.resolve(
        url === '/api/storage/overview'
          ? {
              unassigned_disks: [
                { dev: 'sdb', size: '6 TB', size_bytes: 6 * TB },
                { dev: 'sdc', size: '4 TB', size_bytes: 4 * TB },
                { dev: 'sdd', size: '8 TB', size_bytes: 8 * TB },
              ],
            }
          : url === '/api/storage/media-pools'
            ? { available, pools: [] }
            : {}
      )
    );
    post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'provisioned' });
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

  it('is a third choice that hides the layout and says what is protected', async () => {
    await openCreateStoragePoolModal();
    await vi.waitFor(() => expect($('#create-pool-media')).not.toBeNull());
    expect($('#create-pool-media').hidden).toBe(true);
    choose('media');
    expect($('#create-pool-form').classList.contains('is-media')).toBe(true);
    expect($('#create-pool-media').hidden).toBe(false);
    expect($('#create-pool-media').textContent).toContain('not protected yet');
    expect($('#create-pool-mountpoint').closest('.cpool-box').classList.contains('pmx-not-media')).toBe(true);
    tick('sdb', 'sdc', 'sdd');
    expect($('#create-pool-media-safety').value).toBe('sdd'); // the largest
    expect($('#create-pool-media-sum').textContent).toContain('about 10 TB for files');
    expect($('#create-pool-media-safety2-box').hidden).toBe(true);
    $('#create-pool-media-safety').value = 'sdc';
    $('#create-pool-media-safety').dispatchEvent(new Event('change'));
    expect($('#create-pool-media-sum').dataset.tone).toBe('warn');
    expect($('#create-pool-media-sum').textContent).toContain('smaller than the largest drive for files');
    tick('sdb', 'sdc', 'sdd');
    expect($('#create-pool-media-safety').value).toBe('sdc'); // a chosen safety drive stays chosen
    choose('same');
    expect($('#create-pool-media').hidden).toBe(true);
    expect($('#create-pool-form').classList.contains('is-media')).toBe(false);
  });

  it('makes the media pool with the typed name, the password and the file system', async () => {
    await openCreateStoragePoolModal();
    await vi.waitFor(() => expect($('#create-pool-media')).not.toBeNull());
    choose('media');
    tick('sdb', 'sdd');
    $('#create-pool-name').value = 'bad.name';
    submit();
    await vi.waitFor(() => expect($('#create-pool-error-box').textContent).toContain('Pool name: letters'));
    $('#create-pool-name').value = 'films';
    $('#create-pool-media-fs').value = 'xfs';
    said.answers = ['films', 'pw'];
    submit();
    await vi.waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0]).toEqual([
      '/api/storage/media-pools',
      { name: 'films', data: ['sdb'], parity: ['sdd'], fs: 'xfs', confirm_name: 'films', current_password: 'pw' },
      { confirmed: true },
    ]);
    await vi.waitFor(() => expect(said.toasts.at(-1)?.[0]).toContain('The media pool films is ready'));
    expect($('#modal-create-storage-pool').style.display).toBe('none');
  });

  it('asks again before erasing drives that hold data, and stops at a no', async () => {
    post.mockRejectedValueOnce(
      Object.assign(new Error('sdb holds files'), { error: 'disks_not_safe', body: { erasable: true } })
    );
    await openCreateStoragePoolModal();
    await vi.waitFor(() => expect($('#create-pool-media')).not.toBeNull());
    choose('media');
    tick('sdb', 'sdd');
    $('#create-pool-name').value = 'films';
    said.answers = ['films', 'pw', true];
    submit();
    await vi.waitFor(() => expect(post).toHaveBeenCalledTimes(2));
    expect(post.mock.calls[1][1].erase_existing_data).toBe(true);
    post.mockRejectedValueOnce(
      Object.assign(new Error('sdb holds files'), { error: 'disks_not_safe', body: { erasable: true } })
    );
    said.answers = ['films', 'pw', false];
    submit();
    await vi.waitFor(() => expect($('#create-pool-error-box').textContent).toBe('sdb holds files'));
    expect(post).toHaveBeenCalledTimes(3);
  });

  it('on Kiboto Companion the choice is greyed out: Available on Kiboto OS', async () => {
    available = false;
    await openCreateStoragePoolModal();
    await vi.waitFor(() => expect($('input[name="create-pool-path"][value="media"]').disabled).toBe(true));
    expect($('#create-pool-media-os').hidden).toBe(false);
    expect($('#create-pool-media-os').textContent).toBe('Available on Kiboto OS');
  });
});

describe('Settings › Storage and the media pool’s page', () => {
  let current;
  let post;
  beforeEach(() => {
    current = pool();
    vi.spyOn(api, 'get').mockImplementation((url) =>
      Promise.resolve(
        url === '/api/storage/overview'
          ? {
              unassigned_disks: [
                { dev: 'sde', size_bytes: 3 * TB },
                { dev: 'sdf', size_bytes: 8 * TB, model: 'New' },
              ],
            }
          : { available: true, pools: current ? [current] : [] }
      )
    );
    post = vi.spyOn(api, 'post').mockResolvedValue({ started: true });
  });
  const $ = (sel) => document.querySelector(sel);
  const click = (sel) => $(sel).dispatchEvent(new MouseEvent('click', { bubbles: true }));

  it('lists each media pool in Storage, opening only its own page', async () => {
    document.body.innerHTML = '<ul id="sth-pools"><li class="sth-empty">No storage pool was found here.</li></ul>';
    const shown = await media.drawMediaRows(document, { admin: false });
    expect(shown).toHaveLength(1);
    expect($('.sth-empty')).toBeNull();
    const row = $('.mpl-row');
    expect(row.textContent).toContain('vault');
    expect(row.textContent).toContain('Media pool · Drives: 3 · ext4');
    expect(row.querySelector('.mpl-state').dataset.tone).toBe('idle');
    await media.drawMediaRows(document, { admin: false }); // drawn again: still one row
    expect(document.querySelectorAll('.mpl-row')).toHaveLength(1);
    click('.mpl-row');
    await vi.waitFor(() => expect($('#media-pool-page .mpl-line')).not.toBeNull());
    expect($('#media-pool-page [data-mpl="protect"]')).toBeNull(); // not an administrator: no buttons
    expect($('#media-pool-page [data-mpl="remove"]')).toBeNull();
  });

  it('Protect now starts a sync', async () => {
    await media.openMediaPool('vault', { admin: true });
    await vi.waitFor(() => expect($('[data-mpl="protect"]')).not.toBeNull());
    expect($('.mpl-line').textContent).toContain('not protected yet: 12');
    expect($('.mpl-drives').textContent).toContain('Safety drive');
    click('[data-mpl="protect"]');
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/storage/media-pools/vault/run', { action: 'sync' }));
  });

  it('a held sync: Look first lists the files, Sync anyway asks the password', async () => {
    current = pool({ held: { removed: 80, counts: { removed: 80 } } });
    post.mockImplementation((url, body) =>
      Promise.resolve(body.choice === 'look_first' ? { removed: ['Films/a.mkv', 'Films/b.mkv'], counts: {} } : {})
    );
    await media.openMediaPool('vault', { admin: true });
    await vi.waitFor(() => expect($('.mpl-banner')).not.toBeNull());
    expect($('.mpl-banner').textContent).toContain('removed from the safety copy at once: 80');
    expect($('[data-mpl="protect"]').disabled).toBe(true);
    expect($('[data-mpl="protect"]').title).toBe('Choose Look first or Sync anyway above.');
    click('[data-mpl="look"]');
    await vi.waitFor(() => expect($('.mpl-removed')).not.toBeNull());
    expect([...document.querySelectorAll('.mpl-removed li')].map((li) => li.textContent)).toEqual([
      'Films/a.mkv',
      'Films/b.mkv',
    ]);
    said.answers = [null]; // the password asked, then cancelled: nothing is sent
    click('[data-mpl="anyway"]');
    await vi.waitFor(() => expect($('[data-mpl="anyway"]').disabled).toBe(false));
    expect(post).toHaveBeenCalledTimes(1);
    said.answers = ['pw'];
    click('[data-mpl="anyway"]');
    await vi.waitFor(() =>
      expect(post).toHaveBeenLastCalledWith('/api/storage/media-pools/vault/hold', {
        choice: 'sync_anyway',
        current_password: 'pw',
      })
    );
  });

  it('the replace guide offers drives large enough and rebuilds onto the chosen one', async () => {
    current = pool({
      drives: pool().drives.map((d) => (d.slot === 'd2' ? { ...d, mounted: false, device: '' } : d)),
    });
    await media.openMediaPool('vault', { admin: true });
    await vi.waitFor(() => expect($('#mpl-replace')).not.toBeNull());
    expect($('#mpl-replace').open).toBe(true); // a drive is missing: the guide is open
    expect($('#mpl-slot').value).toBe('d2');
    expect([...$('#mpl-disk').options].map((o) => o.value)).toEqual(['sdf']);
    $('#mpl-slot').value = 'p1';
    $('#mpl-slot').dispatchEvent(new Event('change'));
    expect([...$('#mpl-disk').options].map((o) => o.value)).toEqual(['sdf']);
    $('#mpl-slot').value = 'd2';
    $('#mpl-slot').dispatchEvent(new Event('change'));
    click('[data-mpl="replace"]');
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/storage/media-pools/vault/replace', { slot: 'd2', disk: 'sdf' })
    );
    expect(said.toasts.at(-1)[0]).toBe('Rebuilding onto sdf. Tasks shows how far it is.');
  });

  it('says when no free drive fits the place', async () => {
    vi.mocked(api.get).mockImplementation((url) =>
      Promise.resolve(url === '/api/storage/overview' ? { unassigned_disks: [] } : { pools: [current] })
    );
    await media.openMediaPool('vault', { admin: true });
    await vi.waitFor(() => expect($('#mpl-no-drive')).not.toBeNull());
    expect($('#mpl-no-drive').hidden).toBe(false);
    expect($('[data-mpl="replace"]').disabled).toBe(true);
  });

  it('Remove pool asks the typed name and the password, and erases nothing', async () => {
    const changed = vi.fn();
    await media.openMediaPool('vault', { admin: true, changed });
    await vi.waitFor(() => expect($('[data-mpl="remove"]')).not.toBeNull());
    expect($('.mpl-remove').textContent).toContain('Nothing is erased');
    said.answers = [false]; // No at the question
    click('[data-mpl="remove"]');
    await vi.waitFor(() => expect(said.dangers).toHaveLength(1));
    expect(said.dangers[0].options).toMatchObject({ typeToConfirm: 'vault', okText: 'Remove pool' });
    await vi.waitFor(() => expect($('[data-mpl="remove"]').disabled).toBe(false));
    expect(post).not.toHaveBeenCalled();
    said.answers = [true, 'pw'];
    post.mockResolvedValueOnce({ removed: 'vault', drives: [], left: [] });
    click('[data-mpl="remove"]');
    await vi.waitFor(() => expect(changed).toHaveBeenCalled());
    expect(post).toHaveBeenCalledWith(
      '/api/storage/media-pools/vault/remove',
      { confirm_name: 'vault', current_password: 'pw' },
      { confirmed: true }
    );
    expect(said.toasts.at(-1)).toEqual(['vault was removed. Its drives keep their files.', 'success']);
    expect($('#media-pool-page')).toBeNull();
  });

  it('a refusal is said on the page and in a toast', async () => {
    await media.openMediaPool('vault', { admin: true });
    await vi.waitFor(() => expect($('[data-mpl="protect"]')).not.toBeNull());
    post.mockRejectedValueOnce(new Error('A run of this pool is under way'));
    click('[data-mpl="protect"]');
    await vi.waitFor(() => expect($('#mpl-error').hidden).toBe(false));
    expect($('#mpl-error').textContent).toBe('A run of this pool is under way');
    said.answers = [true, 'pw'];
    post.mockRejectedValueOnce(new Error('Shared folders still use vault: Films.'));
    click('[data-mpl="remove"]');
    await vi.waitFor(() => expect(said.toasts.at(-1)).toEqual(['Shared folders still use vault: Films.', 'error']));
    expect($('#media-pool-page')).not.toBeNull();
  });

  it('a pool that is gone closes its page; Close closes it', async () => {
    await media.openMediaPool('vault', { admin: true });
    await vi.waitFor(() => expect($('[data-mpl="close"]')).not.toBeNull());
    click('[data-mpl="close"]');
    expect($('#media-pool-page')).toBeNull();
    current = null;
    await media.openMediaPool('vault', { admin: true });
    await vi.waitFor(() => expect($('#media-pool-page')).toBeNull());
  });
});
