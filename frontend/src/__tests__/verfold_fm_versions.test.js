/**
 * D6: File Explorer's right-click offers "Earlier versions…" for files AND folders, where the
 * server says there are some this person may use. The panel shows Restore a copy and Replace
 * current only as the server's answer allows (can_copy, can_replace): the page never guesses from a
 * role, and says why a button is missing. A folder's versions have no Open and no size, and its
 * Replace current says the folder as it is now goes to the Recycle Bin.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
const confirms = vi.hoisted(() => /** @type {any[]} */ ([]));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn((title, msg, ok) => {
    confirms.push([title, msg]);
    ok();
  }),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

const { api } = await import('../api.js');
const { openPreviousVersions } = await import('../components/file-versions.js');
const { FmContextMenu } = await import('../components/file-manager-helpers.js');

const flush = () => new Promise((r) => setTimeout(r, 0));
const V = [
  { id: 'v-1a2b', label: '', created: 2000, size: 0, mtime: 1900 },
  { id: 'v-3c4d', label: '', created: 1000, size: 0, mtime: 900 },
];
const TRIP = '/mnt/user/Family/trip';
const acts = (el) => [...el.querySelectorAll('[data-act]')].map((r) => /** @type {HTMLElement} */ (r).dataset.act);

beforeEach(() => {
  document.body.innerHTML = '<button id="opener">x</button>';
  confirms.length = 0;
  vi.clearAllMocks();
});

describe('the right-click menu', () => {
  const open = (item) => {
    const menu = new FmContextMenu({
      currentPath: '/mnt/user/Family',
      currentSortBy: 'name',
      currentSortDir: 'asc',
      selectedPaths: new Set([item.path]),
      loadPath: vi.fn(),
    });
    menu.show(new MouseEvent('contextmenu', { clientX: 5, clientY: 5 }), item);
    return /** @type {HTMLElement} */ (document.getElementById('fm-context-menu'));
  };

  it('offers Earlier versions on a folder the server says has some, and opens them', async () => {
    api.get.mockImplementation(async (url) => ({ available: String(url).includes('trip'), count: 2, state: 'ok' }));
    const plain = open({ name: 'empty', path: '/mnt/user/Family/empty', is_dir: true, mtime: 5 });
    await flush();
    expect(acts(plain)).not.toContain('versions');
    const el = open({ name: 'trip', path: TRIP, is_dir: true, mtime: 5 });
    await vi.waitFor(() => expect(acts(el)).toContain('versions'));
    expect(api.get).toHaveBeenCalledWith('/api/fs/versions/available?path=%2Fmnt%2Fuser%2FFamily%2Ftrip');
    const row = /** @type {HTMLElement} */ (el.querySelector('[data-act="versions"]'));
    expect(row.textContent).toContain('Earlier versions…');
    api.get.mockResolvedValue({ folder: true, versions: V, can_copy: true, can_replace: false });
    row.click();
    await vi.waitFor(() => expect(document.getElementById('fm-versions-dialog')).not.toBeNull());
    expect(document.getElementById('fm-versions-dialog-title')?.textContent).toBe('Earlier versions of trip');
  });
});

describe('the panel does what the server allows', () => {
  it('a folder in a shared folder: Restore a copy only, with a word on why, and no Open', async () => {
    api.get.mockResolvedValue({ folder: true, versions: V, can_copy: true, can_replace: false });
    api.post.mockResolvedValue({ path: `${TRIP} (version 2026-12-01 0100)` });
    const onChange = vi.fn();
    const dialog = await openPreviousVersions(TRIP, 'trip', onChange);
    expect(acts(dialog).filter((a) => a !== 'close')).toEqual(['copy', 'copy']);
    expect(dialog.querySelector('.fm-versions-note')?.textContent).toContain('only an administrator replaces');
    expect(dialog.textContent).toContain('kept');
    expect(dialog.textContent).not.toContain('0 B'); // a folder has no size here
    /** @type {HTMLElement} */ (dialog.querySelector('[data-version="v-3c4d"] [data-act="copy"]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/fs/versions/restore', {
      path: TRIP,
      version: 'v-3c4d',
      overwrite: false,
    });
    expect(onChange).toHaveBeenCalled();
  });

  it('where the server allows both, Replace current says what happens to the folder as it is now', async () => {
    api.get.mockResolvedValue({ folder: true, versions: V, can_copy: true, can_replace: true });
    api.post.mockResolvedValue({ path: TRIP });
    const dialog = await openPreviousVersions(TRIP, 'trip');
    expect(dialog.querySelector('.fm-versions-note')).toBeNull();
    /** @type {HTMLElement} */ (dialog.querySelector('[data-version="v-1a2b"] [data-act="replace"]')).click();
    await flush();
    expect(confirms).toEqual([
      ['Replace trip?', 'The folder as it is now goes to the Recycle Bin, and this earlier version takes its place.'],
    ]);
    expect(api.post).toHaveBeenCalledWith('/api/fs/versions/restore', {
      path: TRIP,
      version: 'v-1a2b',
      overwrite: true,
    });
  });

  it('someone who only reads a file can open its versions, and is told why nothing restores', async () => {
    const files = [{ id: 'v-9', label: '', created: 2000, size: 11, mtime: 1900 }];
    api.get.mockResolvedValue({ folder: false, versions: files, can_copy: false, can_replace: false });
    const dialog = await openPreviousVersions('/mnt/user/Family/plan.txt', 'plan.txt');
    expect(acts(dialog).filter((a) => a !== 'close')).toEqual(['open']);
    expect(dialog.querySelector('.fm-versions-note')?.textContent).toContain('you only read this folder');
  });

  it('an answer without the rights (an older server) shows no restore buttons rather than guessing', async () => {
    api.get.mockResolvedValue({ versions: [{ id: 'zfs:a', label: 'a', created: 1, size: 1, mtime: 1 }] });
    const dialog = await openPreviousVersions('/mnt/user/Family/plan.txt', 'plan.txt');
    expect(acts(dialog).filter((a) => a !== 'close')).toEqual(['open']);
  });
});

describe('the words', () => {
  it('are in all five languages, the menu and title as Earlier versions', async () => {
    const keys = [
      'fm.versions_menu',
      'fm.versions_title',
      'fm.versions_look_only',
      'fm.versions_copy_only',
      'fm.versions_folder_replace_msg',
    ];
    for (const lang of ['en', 'de', 'fr', 'es', 'zh']) {
      const { default: words } = await import(`../locales/${lang}.js`);
      for (const key of keys) expect(typeof words[key], `${lang} ${key}`).toBe('string');
      expect(words['fm.versions_menu'], lang).toContain(words['fm.own_go'].replace(/…$/, ''));
    }
  });
});
