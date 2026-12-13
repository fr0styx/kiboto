// Files' one details panel (filesui-b), in place of the Inspector, the Preview pane and the
// Properties dialog: a preview, the facts, "Who can open this" per person in plain words, links,
// earlier versions, and the Linux permissions under "For experts" for administrators only.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import {
  isAdmin,
  parentOf,
  sizeWords,
  shareOf,
  levelWord,
  whoRows,
  modeWords,
  previewKind,
  detailsTarget,
  detailsWanted,
  fillDetails,
  DetailsPanel,
  openDetailsDialog,
} from '../components/fm-details.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { getToken: vi.fn().mockReturnValue('t') },
  ApiError: class ApiError extends Error {},
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

// waits up to 5 s (a busy test machine draws slowly) and fails with what it waited for, never silently
const until = async (fn, tries = 500) => {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`gave up waiting for: ${fn}`);
};

const g = /** @type {any} */ (globalThis);

beforeEach(() => {
  document.body.innerHTML = '';
  localStorage.clear();
  vi.mocked(api.get).mockReset();
  vi.mocked(api.post).mockReset();
  vi.mocked(api.get).mockResolvedValue({});
  vi.mocked(api.post).mockResolvedValue({});
});

afterEach(() => {
  vi.useRealTimers();
  delete g.kibotoUser;
});

/** A box in the page to fill, and a side (window or pane) with `files`. */
function setup(files, selected = [], extra = {}) {
  const box = document.createElement('div');
  document.body.append(box);
  const side = {
    currentPath: '/mnt/user/docs',
    selectedPaths: new Set(selected),
    fileList: files,
    total: files.length,
    ...extra,
  };
  return { box, side };
}

describe('the details in words', () => {
  it('says sizes, shares, access levels and permissions in words', () => {
    expect(isAdmin({ scopes: ['shares:manage'] })).toBe(true);
    expect(isAdmin({ user: { scopes: ['*'] } })).toBe(true);
    expect(isAdmin({ scopes: ['files:read'] })).toBe(false);
    expect(isAdmin(null)).toBe(false);
    expect(parentOf('/mnt/user/a/b.txt')).toBe('/mnt/user/a');
    expect(parentOf('/top')).toBe('/');
    expect(sizeWords(null)).toBe('Counting…');
    expect(sizeWords({ state: 'ok', bytes: 2048, items: 3 })).toBe('2 KB · 3 items');
    expect(sizeWords({ state: 'too_big', bytes: 1024, items: 1 })).toBe('At least 1 KB · 1 item');
    expect(sizeWords({ state: 'asleep' })).toContain('asleep');
    expect(sizeWords({ state: 'denied' })).toContain("can't see everything");
    expect(sizeWords({ state: 'pending' })).toBe('Counting…');
    const shares = [
      { name: 'media', path: '/mnt/user/media' },
      { name: 'films', path: '/mnt/user/media/films/' },
    ];
    expect(shareOf(shares, '/mnt/user/media/films/x.mkv').name).toBe('films');
    expect(shareOf(shares, '/mnt/user/media').name).toBe('media');
    expect(shareOf(shares, '/mnt/user/mediaX')).toBeNull();
    expect(shareOf(null, '/x')).toBeNull();
    expect([levelWord('write'), levelWord('read'), levelWord('none'), levelWord(undefined)]).toEqual([
      'Read & write',
      'Read only',
      'No access',
      'No access',
    ]);
    const rows = whoRows(
      [
        { username: 'jo', name: 'Jo', level: 'read' },
        { username: 'den', level: 'none' },
        { username: 'sam', name: 'Sam', admin: true },
        { username: 'alex', name: 'Alex', level: 'write' },
      ],
      { family: 'read', guests: 'none' }
    );
    expect(rows.map((r) => `${r.name}: ${levelWord(r.level)}`)).toEqual([
      'Alex: Read & write',
      'Sam (administrator): Read & write',
      'Group family: Read only',
      'Jo: Read only',
      'den: No access',
      'Group guests: No access',
    ]);
    expect(modeWords('-rw-r-----', 'sam', 'users')).toBe(
      'Owner sam: read + change · Group users: read · Everyone else: nothing'
    );
    expect(modeWords('short')).toBe('');
  });

  it('knows what it can preview, and what it is about', () => {
    expect(previewKind({ name: 'a.JPG' })).toBe('picture');
    expect(previewKind({ name: 'a.svg' })).toBe('picture');
    expect(previewKind({ name: 'a.mkv' })).toBe('poster');
    expect(previewKind({ name: 'a.pdf' })).toBe('pdf');
    expect(previewKind({ name: 'notes.md', size: 10 })).toBe('text');
    expect(previewKind({ name: 'big.log', size: 5 * 1024 * 1024 })).toBe('icon');
    expect(previewKind({ name: 'dir', is_dir: true })).toBe('icon');
    expect(previewKind(null)).toBe('icon');
    const files = [
      { path: '/mnt/user/docs/a.txt', name: 'a.txt' },
      { path: '/mnt/user/docs/b', name: 'b', is_dir: true },
    ];
    const { side } = setup(files, ['/mnt/user/docs/a.txt']);
    expect(detailsTarget(side)).toEqual({ kind: 'one', item: files[0] });
    expect(detailsTarget(side, true)).toEqual({
      kind: 'folder',
      item: { path: '/mnt/user/docs', name: 'docs', is_dir: true },
    });
    side.selectedPaths = new Set(files.map((f) => f.path));
    expect(detailsTarget(side).kind).toBe('many');
    side.selectedPaths = new Set();
    expect(detailsTarget(side).kind).toBe('folder');
  });
});

describe('the details of an item', () => {
  it('a file for someone who is not an administrator: its facts, their own access, no experts part', async () => {
    g.kibotoUser = { username: 'jo', role_id: 'user', scopes: ['files:read'] };
    const file = {
      path: '/mnt/user/docs/report.pdf',
      name: 'report.pdf',
      is_dir: false,
      size: 123456,
      mtime: 1700000000,
    };
    const { box, side } = setup([file], [file.path], { canWrite: false, currentPath: '/mnt/user' });
    const shown = vi.fn();
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url === '/api/fs/share-links') return [{ path: file.path, kind: 'download', is_active: true, expires_at: 0 }];
      if (url.startsWith('/api/fs/versions/available')) return { available: true };
      return {};
    });
    const versions = vi.fn();
    fillDetails(box, side, detailsTarget(side), { onShowFolder: shown, onShare: vi.fn(), onVersions: versions });
    expect(box.querySelector('.fm-det-name').textContent).toBe('report.pdf');
    expect(box.textContent).toContain('120.56 KB (123,456 bytes)');
    await until(() => box.textContent.includes('Can only look') && box.textContent.includes('Never ends'));
    expect(box.textContent).toContain('An administrator can see who else can open it.');
    expect(box.querySelector('.fm-det-experts')).toBeNull(); // the Linux permissions are for administrators
    expect(vi.mocked(api.get).mock.calls.some(([u]) => String(u).startsWith('/api/storage/share-access'))).toBe(false);
    expect([...box.querySelectorAll('button')].some((b) => b.textContent === 'Share…')).toBe(false); // read only here
    [...box.querySelectorAll('button')].find((b) => b.textContent === 'Open the folder it is in').click();
    expect(shown).toHaveBeenCalledWith(file);
    await until(() => [...box.querySelectorAll('button')].some((b) => b.textContent === 'Earlier versions…'));
    [...box.querySelectorAll('button')].find((b) => b.textContent === 'Earlier versions…').click();
    expect(versions).toHaveBeenCalledWith(file);
  });

  it('a kid sees no links part, and the checksum is worked out when asked', async () => {
    g.kibotoUser = { username: 'den', role_id: 'kid', scopes: ['files:read'] };
    const file = { path: '/mnt/user/docs/a.txt', name: 'a.txt', size: 5, mtime: 1 };
    const { box, side } = setup([file], [file.path]);
    vi.mocked(api.get).mockImplementation(async (url) =>
      url.startsWith('/api/fs/preview') ? { type: 'text', content: 'hello <b>' } : { available: false }
    );
    vi.mocked(api.post).mockResolvedValueOnce({ checksum: 'abc123' });
    fillDetails(box, side, detailsTarget(side), { checksum: true });
    await until(() => box.querySelector('.fm-det-sha')?.textContent === 'abc123');
    expect(api.post).toHaveBeenCalledWith('/api/fs/checksum', { path: file.path, algorithm: 'sha256' });
    await until(() => box.querySelector('pre')?.textContent === 'hello <b>');
    expect(box.querySelector('pre b')).toBeNull(); // text, never markup
    await until(() => box.textContent.includes('No earlier versions were found.'));
    expect(box.textContent).not.toContain('Links');
    expect(vi.mocked(api.get).mock.calls.some(([u]) => u === '/api/fs/share-links')).toBe(false);
  });

  it('for an administrator: a folder counted until done, everyone who can open it, and For experts', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    g.kibotoUser = { username: 'sam', scopes: ['*'] };
    const dir = { path: '/mnt/user/media/films', name: 'films', is_dir: true, mtime: 0 };
    vi.mocked(api.post)
      .mockResolvedValueOnce({ sizes: { [dir.path]: { state: 'pending' } } })
      .mockResolvedValueOnce({ sizes: { [dir.path]: { state: 'ok', bytes: 1024, items: 2 } } });
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url === '/api/storage/share-access')
        return { shares: [{ name: 'media', path: '/mnt/user/media', groups: { family: 'read' } }] };
      if (url === '/api/storage/share-access/who')
        return { host: '', shares: [{ name: 'media', people: [{ username: 'alex', name: 'Alex', level: 'write' }] }] };
      if (url.startsWith('/api/fs/permissions'))
        return { mode_octal: '0755', mode_human: 'drwxr-xr-x', owner: 'nobody', group: 'users' };
      return [];
    });
    const { box, side } = setup([dir], [dir.path], { currentPath: '/mnt/user/media' });
    fillDetails(box, side, detailsTarget(side));
    await vi.advanceTimersByTimeAsync(0);
    expect(box.textContent).toContain('Counting…');
    await vi.advanceTimersByTimeAsync(2600);
    vi.useRealTimers();
    await until(
      () => box.textContent.includes('1 KB · 2 items') && box.textContent.includes('In the shared folder media.')
    );
    const who = [...box.querySelectorAll('.fm-det-who-row .fm-det-who-words')].map((r) => r.textContent);
    expect(who).toEqual(['AlexCan change and delete', 'Group familyCan only look']); // filescv-a: plain rights
    expect(box.querySelector('.fm-det-who-row .fm-det-avatar')?.textContent).toBe('A');
    expect(box.querySelector('.fm-det-link-btn')?.textContent).toBe('Change who can open media ›');
    expect(box.querySelector('.fm-det-sha-btn')).toBeNull(); // no checksum for a folder
    const experts = /** @type {HTMLDetailsElement} */ (box.querySelector('.fm-det-experts'));
    expect(experts.open).toBe(false); // folded until asked
    experts.open = true;
    experts.dispatchEvent(new Event('toggle'));
    await until(() => experts.textContent.includes('0755 (drwxr-xr-x)'));
    expect(experts.textContent).toContain('Owner nobody: read + change');
    [...experts.querySelectorAll('button')].find((b) => b.textContent === 'Change permissions').click();
    await until(() => document.getElementById('fm-perm-editor'));
    expect(document.querySelector('#fm-perm-editor h3').textContent).toBe('Permissions of films');
  });

  it('says when an item is in no shared folder, when the server could not say, and in your own folder', async () => {
    g.kibotoUser = { scopes: ['shares:manage'] };
    vi.mocked(api.get).mockImplementation(async (url) =>
      url.startsWith('/api/storage/share-access') ? { shares: [] } : {}
    );
    const one = setup([{ path: '/boot/x', name: 'x', size: 10 }], ['/boot/x']);
    fillDetails(one.box, one.side, detailsTarget(one.side));
    await until(() => one.box.textContent.includes('not in a shared folder'));
    vi.mocked(api.get).mockRejectedValue(new Error('down'));
    vi.mocked(api.post).mockRejectedValue(new Error('size failed'));
    const two = setup([{ path: '/mnt/user/a', name: 'a', is_dir: true }], ['/mnt/user/a']);
    fillDetails(two.box, two.side, detailsTarget(two.side));
    await until(
      () => two.box.textContent.includes("couldn't be read: down") && two.box.textContent.includes('size failed')
    );
  });

  it('several items: what they are and their size; the folder in view: what is inside', async () => {
    const files = [
      { path: '/mnt/user/docs/a.txt', name: 'a.txt', size: 1024 },
      { path: '/mnt/user/docs/b.txt', name: 'b.txt', size: 1024 },
      { path: '/mnt/user/docs/c', name: 'c', is_dir: true },
    ];
    const { box, side } = setup(
      files,
      files.map((f) => f.path)
    );
    fillDetails(box, side, detailsTarget(side));
    expect(box.querySelector('.fm-det-name').textContent).toBe('3 items');
    expect(box.textContent).toContain('2 files and 1 folder');
    expect(box.textContent).toContain('2 KB');
    await until(() => box.textContent.includes('Open one item to see its earlier copies.'));
    fillDetails(box, side, detailsTarget(side, true));
    expect(box.querySelector('.fm-det-name').textContent).toBe('docs');
    expect(box.textContent).toContain('3 items');
  });

  it('a deleted item shows its facts only', () => {
    const item = {
      path: '/mnt/user/.RecycleBin/x',
      name: 'x.bin',
      size: 3,
      mtime: 1700000000,
      original_path: '/mnt/user/docs/x.bin',
    };
    const { box, side } = setup([item], [item.path], { _inBin: true });
    fillDetails(box, side, detailsTarget(side));
    expect(box.textContent).toContain('Deleted');
    expect(box.textContent).toContain('/mnt/user/docs/x.bin');
    expect(box.querySelector('.fm-det-slot, .fm-det-experts, .fm-det-sha-btn')).toBeNull();
    expect(api.get).not.toHaveBeenCalled();
  });

  it('opens as a dialog on a phone', () => {
    const file = { path: '/mnt/user/docs/a.bin', name: 'a.bin', size: 1 };
    const { side } = setup([file], [file.path]);
    const dlg = openDetailsDialog(side, { kind: 'one', item: file });
    expect(dlg.title.textContent).toBe('Details of a.bin');
    expect(dlg.body.querySelector('.fm-det-icon').textContent).toBe('📄');
    dlg.close();
    expect(document.getElementById('fm-details')).toBeNull();
  });
});

describe('the panel beside the list', () => {
  it('is off until turned on, remembers it, and follows the selection', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    document.body.innerHTML =
      '<div id="w"><div class="fm-toolbar"><button class="fm-details-btn"></button></div><aside hidden></aside></div>';
    const files = [
      { path: '/p/a.jpg', name: 'a.jpg', size: 2048, mtime: 1700000000 },
      { path: '/p/c.pdf', name: 'c.pdf', size: 10, mtime: 1 },
      { path: '/p/d.mp4', name: 'd.mp4', size: 10, mtime: 1 },
      { path: '/p/f.svg', name: 'f.svg', size: 10, mtime: 1 },
    ];
    const win = {
      windowEl: document.getElementById('w'),
      currentPath: '/p',
      selectedPaths: new Set(),
      fileList: files,
    };
    const el = /** @type {HTMLElement} */ (document.querySelector('aside'));
    const panel = new DetailsPanel(win, el);
    expect(detailsWanted()).toBe(false);
    panel.show(win); // off: nothing
    expect(el.querySelector('.fm-det-name')).toBeNull();
    expect(panel.toggle()).toBe(true);
    expect(detailsWanted()).toBe(true);
    expect(el.hidden).toBe(false);
    expect(document.querySelector('.fm-details-btn').getAttribute('aria-pressed')).toBe('true');
    expect(el.querySelector('.fm-det-name').textContent).toBe('p'); // nothing selected: the folder in view
    const pick = async (...paths) => {
      win.selectedPaths = new Set(paths);
      panel.show(win);
      await vi.advanceTimersByTimeAsync(150);
    };
    await pick('/p/a.jpg');
    expect(el.querySelector('img').getAttribute('src')).toContain('a.jpg');
    expect(el.textContent).toContain('2 KB');
    el.querySelector('img').dispatchEvent(new Event('error'));
    expect(el.querySelector('img')).toBeNull();
    const calls = vi.mocked(api.get).mock.calls.length;
    await pick('/p/a.jpg'); // the same item: not drawn again
    expect(vi.mocked(api.get).mock.calls.length).toBe(calls);
    await pick('/p/c.pdf');
    expect(el.querySelector('iframe').getAttribute('src')).toContain('#page=1');
    await pick('/p/d.mp4');
    expect(el.querySelector('.fm-det-play')).toBeTruthy();
    await pick('/p/f.svg');
    expect(el.querySelector('img').getAttribute('src')).toContain('/api/fs/download?path=%2Fp%2Ff.svg');
    /** @type {HTMLElement} */ (el.querySelector('.fm-det-close')).click();
    expect(el.hidden).toBe(true);
    expect(detailsWanted()).toBe(false);
    expect(document.querySelector('.fm-details-btn').getAttribute('aria-pressed')).toBe('false');
  });
});
