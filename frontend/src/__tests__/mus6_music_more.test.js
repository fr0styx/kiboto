// music-6: music keys, the library's folders and one's own Music folder of Kiboto's own music server.
// Settings › Apps › Music (administrators): the library's folders, an added one removable, a new one
// chosen in the folder browser (never typed); My account › Music: music keys made (shown once), listed
// and removed, and the person's own Music folder switched on and off. Drawn by music-more.js (its own
// words) into the spots music-own.js leaves.
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../components/management/docker.js', () => ({ openAppDeployModal: vi.fn(async () => {}) }));

const more = await import('../components/music-more.js');
const own = await import('../components/music-own.js');

const ADMIN = {
  on: true,
  admin: true,
  may_use: true,
  user: 'alex',
  passwords: [],
  keys: [],
  home: { on: false, folder: '', songs: 0 },
  folders: ['Music', 'Concerts'],
  library_folders: [
    { name: 'Music', path: '/mnt/user/Music', kind: 'named', songs: 1520 },
    { name: 'Concerts', path: '/srv/pool/Media/Concerts', place: ['Media', 'Concerts'], kind: 'added', songs: 230 },
  ],
  songs: 1750,
  albums: 150,
  formats: ['mp3'],
};
const SAM = {
  ...ADMIN,
  admin: false,
  user: 'sam',
  library_folders: [],
  keys: [{ token_id: 'k1', name: 'Pixel', last_used_at: 1765800000 }],
};
const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  document.body.innerHTML = '';
  delete (/** @type {any} */ (window).openFolderBrowser);
});

function mount(html) {
  const root = document.createElement('div');
  root.innerHTML = html;
  document.body.append(root);
  return root;
}

describe('the library’s folders (administrators)', () => {
  it('lists the Music folders and the added ones, with their songs; only added ones can go', () => {
    const html = String(more.foldersHtml(ADMIN));
    expect(html).toContain('Music folders');
    expect(html).toContain('Shared folder called Music: always in the library · Songs: 1,520');
    expect(html).toContain('Media › Concerts · Songs: 230');
    expect(html).toContain('data-mfold-remove="/srv/pool/Media/Concerts"');
    expect(html).not.toContain('data-mfold-remove="/mnt/user/Music"');
    expect(html).toContain('Choose a folder…');
    expect(html).toContain('People’s own Music folders');
    expect(more.placeWords('/srv/music/a')).toBe('srv › music › a');
    expect(String(own.ownCardHtml(ADMIN))).toContain('data-mfold');
    expect(String(own.ownCardHtml({ ...ADMIN, on: false }))).not.toContain('data-mfold');
    expect(String(own.ownCardHtml(SAM))).not.toContain('data-mfold');
  });

  it('adds a folder through the folder browser and removes an added one; a refusal says why', async () => {
    const root = mount('<div data-mfold></div>');
    const post = vi.fn(async (_url, body) => ({
      ...ADMIN,
      library_folders:
        body.action === 'add'
          ? [...ADMIN.library_folders, { name: 'Live', path: body.path, kind: 'added', songs: 0 }]
          : ADMIN.library_folders.slice(0, 1),
    }));
    const heard = [];
    more.fill(root, ADMIN, { post }, (o) => heard.push(o));
    const add = () => /** @type {HTMLElement} */ (root.querySelector('[data-mfold-add]'));
    add().click();
    expect(root.querySelector('[data-mfold-said]')?.textContent).toContain('could not open');
    expect(root.querySelector('[data-mfold-said]')?.classList.contains('is-err')).toBe(true);
    /** @type {any} */ (window).openFolderBrowser = vi.fn((start, done) => done('/mnt/user/Docs/Live/'));
    add().click();
    await flush();
    expect(post).toHaveBeenCalledWith('/api/music/own/folders', { action: 'add', path: '/mnt/user/Docs/Live' });
    expect(root.textContent).toContain('Docs › Live');
    expect(root.querySelector('[data-mfold-said]')?.textContent).toContain('Added.');
    expect(heard).toHaveLength(1);
    expect(document.activeElement).toBe(add());
    /** @type {HTMLElement} */ (root.querySelector('[data-mfold-remove="/srv/pool/Media/Concerts"]')).click();
    await flush();
    expect(post).toHaveBeenLastCalledWith('/api/music/own/folders', {
      action: 'remove',
      path: '/srv/pool/Media/Concerts',
    });
    expect(root.textContent).not.toContain('Concerts');
    expect(root.querySelector('[data-mfold-said]')?.textContent).toContain('Removed.');
    post.mockRejectedValueOnce(
      Object.assign(new Error('English words'), { error: 'music_folder_inside', body: { params: { name: 'Music' } } })
    );
    add().click();
    await flush();
    const said = root.querySelector('[data-mfold-said]');
    expect(said?.textContent).toBe('This folder is in the library already, in Music.');
    expect(said?.classList.contains('is-err')).toBe(true);
    post.mockRejectedValueOnce(Object.assign(new Error('x'), { error: 'music_folders_full', body: {} }));
    add().click();
    await flush();
    expect(root.querySelector('[data-mfold-said]')?.textContent).toBe('At most 0 added folders. Remove one first.');
    /** @type {any} */ (window).openFolderBrowser = vi.fn((start, done) => done(''));
    add().click();
    expect(post).toHaveBeenCalledTimes(4); // nothing chosen: nothing sent
  });

  it('draws nothing for someone who is no administrator', () => {
    const root = mount('<div data-mfold></div>');
    more.fill(root, SAM, {});
    expect(root.querySelector('[data-mfold]')?.innerHTML).toBe('');
  });
});

describe('My account: music keys and one’s own Music folder', () => {
  it('lists keys without the key, and says the own folder is off', () => {
    const html = String(more.mineHtml(SAM));
    expect(html).toContain('Music keys');
    expect(html).toContain('<b>Pixel</b>');
    expect(html).toContain('Last used');
    expect(html).toContain('data-mkey-remove="k1"');
    expect(html).toContain('My own Music folder');
    expect(html).toMatch(/data-mhome aria-label="My own Music folder" >/);
    expect(String(more.mineHtml({ ...SAM, keys: [] }))).toContain('No music keys yet.');
    const on = String(more.mineHtml({ ...SAM, home: { on: true, folder: 'music', songs: 42 } }));
    expect(on).toContain('the music folder in your own folder is in your music');
    expect(on).toContain('Songs: 42');
    expect(on).toContain('checked');
    expect(String(own.myOwnHtml(SAM))).toContain('data-mmine');
  });

  it('makes a key shown once, removes one, and a failure says why', async () => {
    const root = mount('<div data-mmine></div>');
    let state = { ...SAM, keys: [] };
    const http = {
      get: vi.fn(async () => state),
      post: vi.fn(async (_url, body) => {
        state = { ...state, keys: [{ token_id: 'k2', name: body.name }] };
        return { key: 'kbm_abc', item: state.keys[0] };
      }),
      delete: vi.fn(async () => {
        state = { ...state, keys: [] };
        return { status: 'ok' };
      }),
    };
    more.fill(root, state, http);
    const form = () => /** @type {HTMLFormElement} */ (root.querySelector('[data-mkey-add]'));
    form().dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    expect(root.querySelector('[data-mkey-said]')?.textContent).toBe('Give the phone a name.');
    /** @type {HTMLInputElement} */ (form().elements.namedItem('name')).value = ' Pixel ';
    form().dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    await flush();
    await flush();
    expect(http.post).toHaveBeenCalledWith('/api/music/own/keys', { name: 'Pixel' });
    expect(root.textContent).toContain('Pixel');
    expect(root.querySelector('[data-mkey-said]')?.textContent).toContain('it is not shown again: kbm_abc');
    /** @type {HTMLElement} */ (root.querySelector('[data-mkey-remove="k2"]')).click();
    await flush();
    await flush();
    expect(http.delete).toHaveBeenCalledWith('/api/music/own/keys/k2');
    expect(root.textContent).toContain('No music keys yet.');
    http.post.mockRejectedValueOnce(new Error('At most 20 music keys each.'));
    /** @type {HTMLInputElement} */ (form().elements.namedItem('name')).value = 'Tablet';
    form().dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    await flush();
    expect(root.querySelector('[data-mkey-said]')?.textContent).toContain('At most 20 music keys');
    expect(root.querySelector('[data-mkey-said]')?.classList.contains('is-err')).toBe(true);
    state = { ...state, keys: [{ token_id: 'k3', name: 'Old' }] };
    more.fill(root, state, http);
    http.delete.mockRejectedValueOnce(new Error('gone'));
    const remove = /** @type {HTMLElement} */ (root.querySelector('[data-mkey-remove="k3"]'));
    remove.click();
    await flush();
    expect(remove.hasAttribute('disabled')).toBe(false);
    expect(root.querySelector('[data-mkey-said]')?.textContent).toContain('gone');
  });

  it('switches the own Music folder; a refusal puts the switch back and says why', async () => {
    const root = mount('<div data-mmine></div>');
    const heard = [];
    const put = vi.fn(async (_url, body) => ({ ...SAM, home: { on: body.on, folder: 'Music', songs: 0 } }));
    more.fill(root, SAM, { put }, (o) => heard.push(o));
    const sw = () => /** @type {HTMLInputElement} */ (root.querySelector('[data-mhome]'));
    sw().checked = true;
    sw().dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(put).toHaveBeenCalledWith('/api/music/own/home', { on: true });
    expect(sw().checked).toBe(true);
    expect(heard[0].home.on).toBe(true);
    expect(document.activeElement).toBe(sw());
    put.mockRejectedValueOnce(Object.assign(new Error('x'), { error: 'music_no_own_folder' }));
    sw().checked = false;
    sw().dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(sw().checked).toBe(true);
    expect(sw().disabled).toBe(false);
    const said = root.querySelector('[data-mhome-said]');
    expect(said?.textContent).toContain('no folder named Music');
    expect(said?.classList.contains('is-err')).toBe(true);
  });

  it('draws nothing for someone who may not use the server, and the spots load it on demand', async () => {
    const root = mount('<div data-mmine></div>');
    more.fill(root, { ...SAM, may_use: false }, {});
    expect(root.querySelector('[data-mmine]')?.innerHTML).toBe('');
    expect(await own.fillMore(root, { ...SAM, on: false }, {})).toBe(false);
    expect(await own.fillMore(mount('<p></p>'), SAM, {})).toBe(false);
    expect(await own.fillMore(root, SAM, {})).toBe(true);
    expect(root.textContent).toContain('Music keys');
  });
});
