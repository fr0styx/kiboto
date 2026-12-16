// ZFS added when it is first needed (ADR 0027): the note where ZFS is chosen, its steps while it is
// added, the Secure Boot restart, pools that wait for it, and the pool flows that add it first.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';

vi.mock('../toast.js', async (importOriginal) => {
  const mod = await importOriginal();
  return {
    ...mod,
    showToast: vi.fn(),
    showPromptToast: (title, msg, def, onOk) => onOk(globalThis.__zfsAnswers?.shift() ?? ''),
  };
});

const zfs = await import('../components/zfs-add.js');
const { foundPoolsHtml, importFoundPool, openCreateStoragePoolModal } =
  await import('../components/chassis-visualizer.js');

const ABSENT = { managed: true, ready: false, state: 'absent', busy: false, waiting: [], members: [] };
const READY = { managed: true, ready: true, state: 'ready', busy: false };
const now = () => Promise.resolve();
const flush = () => new Promise((r) => setTimeout(r, 0));

/** api.get answers by address; api.post records and answers by address. */
function serve(gets, posts = {}) {
  const sent = [];
  vi.spyOn(api, 'get').mockImplementation((url) => {
    const key = Object.keys(gets).find((k) => url.startsWith(k));
    const answer = key ? gets[key] : {};
    const value = Array.isArray(answer) ? (answer.length > 1 ? answer.shift() : answer[0]) : answer;
    return value instanceof Error ? Promise.reject(value) : Promise.resolve(value);
  });
  vi.spyOn(api, 'post').mockImplementation((url, body) => {
    sent.push([url, body]);
    const answer = posts[url] ?? {};
    return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
  });
  return sent;
}

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('the steps and words', () => {
  it('lists the steps done, the one running, and how it ended', () => {
    const box = document.createElement('div');
    box.innerHTML = String(zfs.progressHtml({ busy: true, step: 'build', done_steps: ['lists', 'headers', 'nope'] }));
    const items = [...box.querySelectorAll('li')].map((li) => li.textContent.replace(/\s+/g, ' ').trim());
    expect(items).toEqual([
      "✓ Reading Debian's package lists",
      '✓ Getting the files for this kernel',
      '… Building ZFS for this kernel (this takes a few minutes)',
    ]);
    box.innerHTML = String(zfs.progressHtml({ state: 'failed', error: '<b>no contrib</b>' }));
    expect(box.querySelector('.zfs-add-end.is-error').textContent).toBe('ZFS could not be added: <b>no contrib</b>');
    box.innerHTML = String(zfs.progressHtml({ state: 'restart' }));
    expect(box.textContent).toContain('blue key screen');
    expect(zfs.progressHtml(null)).toBe('');
    expect(zfs.STEPS.every((s) => zfs.stepWords(s))).toBe(true);
    expect(zfs.stepWords('rm -rf')).toBe('');
  });

  it('says the note for each state', () => {
    expect(zfs.noteText(ABSENT)).toBe('ZFS is added first; it takes a few minutes.');
    expect(zfs.noteText({ state: 'adding' })).toContain('being added now');
    expect(zfs.noteText({ state: 'restart' })).toContain('Secure Boot is on');
  });
});

describe('ensureZfs', () => {
  it('goes on at once where ZFS is there, on Companion, or when the server does not say', async () => {
    for (const st of [READY, { managed: false, ready: true }, {}, new Error('404')]) {
      const sent = serve({ '/api/storage/zfs': st });
      expect(await zfs.ensureZfs(() => {}, now)).toBe(true);
      expect(sent).toEqual([]);
      vi.restoreAllMocks();
    }
  });

  it('adds ZFS and follows its steps until it is ready', async () => {
    const sent = serve(
      {
        '/api/storage/zfs': [
          ABSENT,
          { ...ABSENT, state: 'adding', busy: true, step: 'tools', done_steps: ['lists', 'headers', 'build'] },
          READY,
        ],
      },
      { '/api/storage/zfs': { ...ABSENT, state: 'adding', busy: true, step: 'lists' } }
    );
    const seen = [];
    expect(await zfs.ensureZfs((st) => seen.push(st.state), now)).toBe(true);
    expect(sent).toEqual([['/api/storage/zfs', {}]]);
    expect(seen).toEqual(['adding', 'adding', 'ready']);
  });

  it('stops for a Secure Boot restart, and on a failure', async () => {
    serve({ '/api/storage/zfs': { ...ABSENT, state: 'restart' } });
    const seen = [];
    expect(await zfs.ensureZfs((st) => seen.push(st.state), now)).toBe(false);
    expect(seen).toEqual(['restart']);
    vi.restoreAllMocks();
    serve({ '/api/storage/zfs': [ABSENT, { ...ABSENT, state: 'failed', error: 'no contrib' }] }, {});
    expect(await zfs.ensureZfs(() => {}, now)).toBe(false);
  });

  it('a refusal (an update running, not an administrator) is thrown with its words', async () => {
    serve({ '/api/storage/zfs': ABSENT }, { '/api/storage/zfs': new Error('A Kiboto update is running.') });
    await expect(zfs.ensureZfs(() => {}, now)).rejects.toThrow('update');
  });
});

describe('pools that wait for ZFS', () => {
  it('names the pools from the list and the drives, and adds ZFS on a press', async () => {
    const host = document.createElement('div');
    document.body.append(host);
    serve(
      {
        '/api/storage/zfs?drives=1': { ...ABSENT, waiting: ['tank'], members: [{ name: 'old', id: '1' }] },
        '/api/storage/zfs': READY,
      },
      { '/api/storage/zfs': READY }
    );
    const then = vi.fn();
    expect(await zfs.drawWaiting(host, { drives: true, then })).toBe(true);
    expect(host.textContent).toContain('These ZFS pools wait for ZFS, which is not on this machine yet: tank, old.');
    host.querySelector('.zfs-add-go').click();
    await flush();
    await flush();
    expect(then).toHaveBeenCalled();
  });

  it('draws nothing when none wait or ZFS is there, and no button while a restart is due', async () => {
    const host = document.createElement('div');
    serve({ '/api/storage/zfs': { ...ABSENT } });
    expect(await zfs.drawWaiting(host)).toBe(false);
    expect(host.hidden).toBe(true);
    vi.restoreAllMocks();
    serve({ '/api/storage/zfs': { ...ABSENT, state: 'restart', waiting: ['tank'] } });
    expect(await zfs.drawWaiting(host)).toBe(true);
    expect(host.querySelector('.zfs-add-go')).toBeNull();
    expect(host.textContent).toContain('blue key screen');
    vi.restoreAllMocks();
    serve({ '/api/storage/zfs': { ...ABSENT, state: 'adding', waiting: ['tank'] } });
    await zfs.drawWaiting(host);
    const busy = host.querySelector('.zfs-add-go');
    expect(busy.disabled).toBe(true);
    expect(busy.title).toContain('being added');
    expect(await zfs.drawWaiting(null)).toBe(false);
  });
});

describe('a ZFS pool found on the drives without ZFS', () => {
  it('offers to add ZFS first, then looks again instead of importing', async () => {
    document.body.innerHTML = `<div id="found">${foundPoolsHtml([
      { pool_id: 'tank', fs_type: 'zfs', status: 'NEEDS_ZFS', numeric_id: '4711', needs_zfs: true },
    ])}</div>`;
    const btn = /** @type {HTMLButtonElement} */ (document.querySelector('.btn-import-external-pool'));
    expect(btn.dataset.needsZfs).toBe('1');
    expect(btn.textContent).toContain('Add ZFS, then import');
    expect(document.body.textContent).toContain('ZFS is not on this machine yet');
    expect(document.body.textContent).not.toContain('NEEDS_ZFS');
    const sent = serve(
      { '/api/storage/zfs': ABSENT, '/api/storage/pools/discover': { discovered_pools: [] } },
      { '/api/storage/zfs': READY }
    );
    await importFoundPool(document.getElementById('found'), btn);
    expect(sent).toEqual([['/api/storage/zfs', {}]]); // never an import before ZFS is there
    expect(api.get).toHaveBeenCalledWith('/api/storage/pools/discover');
  });

  it('an ordinary found pool imports as before', () => {
    const html = foundPoolsHtml([{ pool_id: 'tank', fs_type: 'zfs', status: 'ONLINE', numeric_id: '1' }]);
    expect(html).not.toContain('data-needs-zfs');
    expect(html).toContain('Import pool');
  });
});

describe('a new ZFS pool on a machine without ZFS', () => {
  const page = readFileSync(resolve(__dirname, '..', 'windows', 'management-window.html'), 'utf8');
  const SHEET = page.slice(
    page.indexOf('<div id="modal-create-storage-pool"'),
    page.indexOf('<!-- Rename Storage Pool Modal -->')
  );
  const $ = (sel) => /** @type {any} */ (document.querySelector(sel));
  let sent;
  beforeEach(() => {
    document.body.innerHTML = SHEET;
    sent = serve(
      {
        '/api/storage/overview': {
          unassigned_disks: [
            { dev: 'sdc', size_bytes: 4e12 },
            { dev: 'sdd', size_bytes: 4e12 },
          ],
        },
        '/api/storage/zfs': [ABSENT, ABSENT, READY],
      },
      { '/api/storage/zfs': READY, '/api/storage/pools': { status: 'provisioned' } }
    );
  });

  it('says ZFS is added first when it is chosen, and only then', async () => {
    await openCreateStoragePoolModal();
    const note = $('#create-pool-zfs-note');
    expect(note.hidden).toBe(true); // btrfs stays the default
    expect($('#create-pool-fs').value).toBe('btrfs');
    $('#create-pool-fs').value = 'zfs';
    $('#create-pool-fs').dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(note.hidden).toBe(false));
    expect(note.textContent).toBe('ZFS is added first; it takes a few minutes.');
    expect($('#create-pool-fs').getAttribute('aria-describedby')).toBe('create-pool-zfs-note');
    $('#create-pool-fs').value = 'btrfs';
    $('#create-pool-fs').dispatchEvent(new Event('change'));
    expect(note.hidden).toBe(true);
  });

  it('adds ZFS after the questions, then makes the pool', async () => {
    await openCreateStoragePoolModal();
    $('#create-pool-name').value = 'vault';
    $('#create-pool-fs').value = 'zfs';
    $('#create-pool-fs').dispatchEvent(new Event('change'));
    $('#create-pool-profile').value = 'mirror';
    for (const box of document.querySelectorAll('input[name="pool-disk"]')) box.checked = true;
    globalThis.__zfsAnswers = ['vault', 'pw'];
    $('#create-pool-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(sent.map(([url]) => url)).toEqual(['/api/storage/zfs', '/api/storage/pools']));
    expect(sent[1][1]).toMatchObject({ fs_type: 'zfs', profile: 'mirror', disks: ['sdc', 'sdd'] });
    expect(document.querySelector('.cpool-zfs-steps .zfs-add-box').textContent).toContain('ZFS is ready.');
  });

  it('makes no pool when a Secure Boot restart is due first', async () => {
    vi.restoreAllMocks();
    sent = serve(
      {
        '/api/storage/overview': { unassigned_disks: [{ dev: 'sdc', size_bytes: 4e12 }] },
        '/api/storage/zfs': { ...ABSENT, state: 'restart' },
      },
      {}
    );
    await openCreateStoragePoolModal();
    $('#create-pool-name').value = 'vault';
    $('#create-pool-fs').value = 'zfs';
    $('#create-pool-fs').dispatchEvent(new Event('change'));
    $('#create-pool-profile').value = 'single';
    for (const box of document.querySelectorAll('input[name="pool-disk"]')) box.checked = true;
    globalThis.__zfsAnswers = ['vault', 'pw'];
    $('#create-pool-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(document.querySelector('.cpool-zfs-steps')?.textContent).toContain('blue key screen')
    );
    expect(sent).toEqual([]);
    expect($('#create-pool-submit-btn').disabled).toBe(false);
  });
});

describe('the settings copy card after settings came back with ZFS pools', () => {
  it('shows the pools that wait with Add ZFS, and looks on the drives again once ZFS is there', async () => {
    const { renderPoolCopyCard } = await import('../components/pool-copy-card.js');
    document.body.innerHTML = '<section id="pool-copy-card"></section>';
    const sent = serve(
      {
        '/api/storage/zfs?drives=1': { ...ABSENT, members: [{ name: 'attic', id: '9' }] },
        '/api/storage/zfs': [{ ...ABSENT, waiting: ['tank'] }, { ...ABSENT, waiting: ['tank'] }, READY],
      },
      { '/api/storage/zfs': READY, '/api/system/settings-copy/look': { found: [] } }
    );
    await renderPoolCopyCard(document.getElementById('pool-copy-card'), { managed: true, pools: [], found: [] });
    const slot = /** @type {HTMLElement} */ (document.getElementById('pcopy-zfs'));
    await vi.waitFor(() => expect(slot.hidden).toBe(false));
    expect(slot.textContent).toContain('wait for ZFS, which is not on this machine yet: tank.');
    /** @type {HTMLButtonElement} */ (slot.querySelector('.zfs-add-go')).click();
    await vi.waitFor(() => expect(sent.map(([url]) => url)).toContain('/api/system/settings-copy/look'));
    expect(sent[0][0]).toBe('/api/storage/zfs');
    // after a look, the ZFS pools seen on the drives are named too
    await vi.waitFor(() => expect(document.getElementById('pcopy-zfs').textContent).toContain('attic'));
  });
});
