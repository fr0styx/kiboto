/** Text inside files (ADR 0020): the Inside files choice (filesui-a: in the search's bar), marked snippets, the bar and the admin's folders. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import {
  addToIndex,
  barNotes,
  contentBar,
  isGuest,
  matchParam,
  mayManageIndex,
  searchMatch,
  setIndexAllHomes,
  setSearchMatch,
  snippetCell,
  snippetHtml,
  textIndexAction,
} from '../components/fm-content-search.js';

const get = /** @type {any} */ (api.get);
const post = /** @type {any} */ (api.post);
const put = /** @type {any} */ (api.put);
const ADMIN = { username: 'admin', role: 'superadmin', scopes: ['*'] };
const PERSON = { username: 'ann', role: 'share_user', scopes: ['shares:read'] };

function explorer(path = '/mnt/user/family') {
  const windowEl = document.createElement('div');
  windowEl.innerHTML =
    '<div class="fm-search-wrap"><input class="fm-search-input" /></div><div class="fm-header-row"><span class="col-mtime"></span></div>';
  document.body.append(windowEl);
  return { windowEl, colMtime: windowEl.querySelector('.col-mtime'), currentPath: path };
}

function answer(textIndex) {
  return { match: 'content', text_index: { state: 'ready', covered: true, encrypted_skipped: false, ...textIndex } };
}

describe('text inside files', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
    /** @type {any} */ (globalThis).kibotoUser = PERSON;
    get.mockReset();
    post.mockReset();
    put.mockReset();
    /** @type {any} */ (showToast).mockReset();
  });
  afterEach(() => {
    /** @type {any} */ (globalThis).kibotoUser = null;
  });

  it('keeps the window’s Inside files choice and remembers it in this browser', () => {
    const fm = explorer();
    expect(matchParam(fm)).toBe('');
    expect(setSearchMatch(fm, 'content')).toBe('content');
    expect(matchParam(fm)).toBe('&match=content');
    expect(searchMatch({})).toBe('content'); // a new window starts with the browser's choice
    expect(setSearchMatch(fm, 'anything else')).toBe('names');
    expect(fm.windowEl.querySelector('.fm-search-wrap select')).toBeNull(); // no menu in the search box any more
  });

  it('gives guests names only, whatever is asked', () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'gus', role: 'guest', scopes: [] };
    expect(isGuest()).toBe(true);
    expect(setSearchMatch(explorer(), 'content')).toBe('names');
    expect(searchMatch({ _match: 'content' })).toBe('names');
    expect(isGuest(PERSON)).toBe(false);
  });

  it('marks the words found and escapes the rest', () => {
    const file = {
      found_by: 'text',
      snippet_parts: [
        { text: 'the <b>', hit: false },
        { text: 'boiler', hit: true },
      ],
    };
    expect(snippetHtml(file)).toBe('the &lt;b&gt;<mark>boiler</mark>');
    expect(snippetCell(file)).toBe('<span class="fm-row-snippet">the &lt;b&gt;<mark>boiler</mark></span>');
    expect(snippetHtml({ snippet: 'a & b' })).toBe('a &amp; b');
    expect(snippetCell({ found_by: 'name', snippet: 'x' })).toBe('');
    expect(snippetHtml(null)).toBe('');
  });

  it('says what the text search covered, and nothing when all was searched', () => {
    expect(barNotes(answer({}))).toEqual([]);
    expect(barNotes({ match: 'names' })).toEqual([]);
    expect(barNotes(answer({ state: 'none' }))[0]).toContain("hasn't read");
    expect(barNotes(answer({ covered: false }))[0]).toContain('folders Kib reads');
    expect(barNotes(answer({ encrypted_skipped: true }))[0]).toContain('Encrypted folders');
    // inside a cloud folder or server: names only, never "not read yet" or "add this folder"
    expect(barNotes(answer({ remote: true, state: 'none', covered: false }))).toEqual([
      'Cloud folders and other servers are searched by name only, never for text inside files.',
    ]);
  });

  it('never offers to add a cloud folder or server to the text index', () => {
    const fm = explorer('/mnt/remotes/photos');
    const bar = /** @type {HTMLElement} */ (contentBar(fm, answer({ remote: true, covered: false }), ADMIN));
    expect(bar.textContent).toContain('by name only');
    expect(bar.querySelector('button')).toBeNull();
  });

  it('shows the bar above the results and hides it again', () => {
    const fm = explorer();
    const bar = /** @type {HTMLElement} */ (contentBar(fm, answer({ encrypted_skipped: true })));
    expect(bar.hidden).toBe(false);
    expect(bar.nextElementSibling?.classList.contains('fm-header-row')).toBe(true);
    expect(bar.querySelector('button')).toBeNull(); // nothing to add for someone who does not manage Kib
    expect(contentBar(fm, null)).toBeNull();
    expect(bar.hidden).toBe(true);
    expect(contentBar({ windowEl: document.createElement('div') }, answer({ covered: false }))).toBeNull();
  });

  it('lets an administrator add the folder, and index everyone’s home inside the homes folder', async () => {
    const fm = explorer('/mnt/user/homes/ann/letters');
    post.mockResolvedValue({ status: 'ok', queued: false });
    put.mockResolvedValue({});
    const bar = /** @type {HTMLElement} */ (
      contentBar(fm, answer({ covered: false, homes: '/mnt/user/homes', index_all_homes: false }), ADMIN)
    );
    const [add, homes] = [...bar.querySelectorAll('button')];
    expect(add.textContent).toBe('Add this folder');
    expect(homes.textContent).toBe('Index everyone’s home folder'.replace('’', "'"));
    add.click();
    await vi.waitFor(() => expect(bar.hidden).toBe(true));
    expect(post).toHaveBeenCalledWith('/api/fs/content-index', { path: '/mnt/user/homes/ann/letters' });
    contentBar(fm, answer({ covered: false, homes: '/mnt/user/homes', index_all_homes: false }), ADMIN);
    /** @type {HTMLElement} */ ([...bar.querySelectorAll('button')][1]).click();
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith('/api/fs/content-index/settings', { index_all_homes: true })
    );
    const elsewhere = explorer('/mnt/user/media');
    const other = /** @type {HTMLElement} */ (
      contentBar(elsewhere, answer({ covered: false, homes: '/mnt/user/homes' }), ADMIN)
    );
    expect(other.querySelectorAll('button').length).toBe(1);
  });

  it('says when a folder waits for its disk, and when adding failed', async () => {
    post.mockResolvedValueOnce({ queued: true });
    expect(await addToIndex('/mnt/disk3/films')).toBe(true);
    expect(/** @type {any} */ (showToast).mock.calls[0][0]).toContain('asleep');
    post.mockRejectedValueOnce(new Error('nope'));
    expect(await addToIndex('/x')).toBe(false);
    expect(/** @type {any} */ (showToast).mock.calls[1]).toEqual(["Couldn't add the folder: nope", 'error']);
    put.mockRejectedValueOnce(new Error('no'));
    expect(await setIndexAllHomes(false)).toBe(false);
    put.mockResolvedValueOnce({});
    expect(await setIndexAllHomes(false)).toBe(true);
    expect(/** @type {any} */ (showToast).mock.calls[3][0]).toContain('no longer');
  });

  it('who may manage the index', () => {
    expect(mayManageIndex(ADMIN)).toBe(true);
    expect(mayManageIndex({ scopes: ['ai:manage'] })).toBe(true);
    expect(mayManageIndex(PERSON)).toBe(false);
    expect(mayManageIndex(null)).toBe(false);
  });

  describe('the menu entry "Text search for this folder…" (filesui-b: in the menu from the start)', () => {
    it('adds a folder that is outside the index', async () => {
      get.mockResolvedValue({ can_add: true, covered: false, encrypted: false, homes: '/mnt/user/homes' });
      post.mockResolvedValue({ queued: false });
      expect(await textIndexAction('/mnt/user/media', ADMIN)).toBe('added');
      expect(post).toHaveBeenCalledWith('/api/fs/content-index', { path: '/mnt/user/media' });
    });

    it('on the homes folder, turns indexing everyone’s home on or off', async () => {
      get.mockResolvedValue({ can_add: true, covered: true, homes: '/mnt/user/homes', index_all_homes: true });
      put.mockResolvedValue({});
      expect(await textIndexAction('/mnt/user/homes/', ADMIN)).toBe('homes');
      expect(put).toHaveBeenCalledWith('/api/fs/content-index/settings', { index_all_homes: false });
    });

    it('says why for covered, encrypted or cloud folders; does nothing for others or offline', async () => {
      expect(await textIndexAction('/mnt/user/media', PERSON)).toBeNull();
      expect(get).not.toHaveBeenCalled();
      get.mockResolvedValue({ can_add: true, covered: true, homes: '/mnt/user/homes' });
      expect(await textIndexAction('/mnt/user/media', ADMIN)).toBe('covered');
      get.mockResolvedValue({ can_add: true, covered: false, encrypted: true });
      expect(await textIndexAction('/mnt/encrypted/vault', ADMIN)).toBe('refused');
      get.mockResolvedValue({ can_add: true, covered: false, encrypted: false, remote: true });
      expect(await textIndexAction('/mnt/remotes/photos', ADMIN)).toBe('refused');
      expect(post).not.toHaveBeenCalled();
      get.mockRejectedValue(new Error('offline'));
      expect(await textIndexAction('/mnt/user/media', ADMIN)).toBeNull();
      expect(showToast).toHaveBeenCalled();
    });
  });
});
