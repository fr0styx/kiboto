// Files › Shared by me (filescv-d, the board FilesShared): the page in the window's main pane with the
// folders opened to people at home and every link, the chips, Mine / Everyone's, the side panel of a
// chosen link (Copy, QR, its end and password changed by its maker), "…" and Stop sharing, which asks.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), delete: vi.fn(), post: vi.fn(), patch: vi.fn() } }));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
}));
vi.mock('../utils.js', async (orig) => ({ ...(await orig()), copyTextToClipboard: vi.fn() }));
vi.mock('../components/fm-share-dialog.js', () => ({
  endWords: (at) => (at ? `ends ${at}` : 'No end'),
  openShareLinkModal: vi.fn(),
  readLinkRules: vi.fn(async () => ({ allow_no_end: true, always_password: false, away: false })),
}));
vi.mock('../components/fm-helpers.js', () => ({ openShareLinksSettings: vi.fn() }));
vi.mock('../components/fm-share-sheet.js', () => ({
  drawQr: vi.fn(async (box) => box.append(document.createElement('svg'))),
  linkToken: (l) => String(l.token),
  linkUrl: (l) => l.public_url || `http://nas.test${l.url}`,
}));
const fmOpen = vi.hoisted(() => vi.fn());
vi.mock('../components/file-manager.js', () => ({ openFileManager: fmOpen }));

const { api } = await import('../api.js');
const { showToast, showDangerConfirm } = await import('../toast.js');
const { copyTextToClipboard } = await import('../utils.js');
const { openShareLinkModal } = await import('../components/fm-share-dialog.js');
const { openShareLinksSettings } = await import('../components/fm-helpers.js');
const page = await import('../components/fm-shared-page.js');
const { openSharedLinks, linkState, makerLine, linkKind } = await import('../components/shared-links.js');

const NOW = 1_797_000_000; // a Wednesday in December 2026, frozen
const ADMIN = { username: 'sam', role_id: 'superadmin', scopes: ['*'] };
const PERSON = { username: 'sam', role_id: 'share_user', scopes: ['files:read', 'shares:user_write'] };

const LINKS = [
  {
    token: 'hol',
    label: 'Holidays',
    path: '/mnt/user/homes/sam/Holidays',
    is_dir: true,
    url: '/api/fs/shared/hol',
    public_url: null,
    created_by: 'sam',
    created_at: NOW - 5 * 86400,
    expires_at: NOW + 2 * 86400,
    has_password: false,
    download_count: 12,
    is_active: true,
    state: 'valid',
  },
  {
    token: 'trip',
    filename: 'School trip photos',
    path: '/mnt/user/homes/sam/School trip photos',
    is_dir: true,
    kind: 'upload',
    url: '/api/fs/shared/trip',
    public_url: 'https://nas.example/s/trip',
    created_by: 'sam',
    created_at: NOW - 3 * 86400,
    expires_at: null,
    has_password: true,
    received_count: 23,
    is_active: true,
    state: 'valid',
  },
  {
    token: 'tix',
    filename: 'Tickets.pdf',
    path: '/mnt/user/homes/sam/Tickets.pdf',
    url: '/api/fs/shared/tix',
    created_by: 'sam',
    created_at: NOW - 20 * 86400,
    expires_at: NOW - 86400,
    max_downloads: 5,
    download_count: 3,
    is_expired: true,
    is_active: false,
    state: 'expired',
  },
  {
    token: 'old',
    filename: 'Old flat photos',
    path: '/mnt/user/Media/Old flat photos',
    is_dir: true,
    url: '/api/fs/shared/old',
    created_by: 'sam',
    created_at: NOW - 30 * 86400,
    expires_at: NOW + 86400,
    download_count: 7,
    is_active: true,
    state: 'broken',
    target_gone: true,
  },
  {
    token: 'sealed:abc',
    label: 'Diary',
    path: '',
    url: null,
    sealed: true,
    created_by: 'alex',
    created_at: NOW - 86400,
    expires_at: NOW + 86400,
    download_count: 1,
    is_active: true,
    state: 'valid',
  },
];
const FOLDERS = {
  can_change: true,
  folders: [
    {
      name: 'Photos',
      path: '/mnt/user/Photos',
      people: [
        { kind: 'person', id: 'alex', name: 'Alex', level: 'write' },
        { kind: 'person', id: 'den', name: 'Den', level: 'read' },
      ],
    },
    {
      name: 'Music',
      path: '/mnt/user/Music',
      people: [{ kind: 'group', id: 'band', name: 'band', level: 'write', members: 3 }],
    },
  ],
};

let fm;
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const $$ = (sel) => [...document.querySelectorAll(sel)];
const names = () => $$('.fmsb-row:not(.fmsb-folder) .fmsb-title').map((n) => n.textContent);

function serve(links = LINKS, folders = FOLDERS) {
  /** @type {any} */ (api.get).mockImplementation(async (url) => {
    if (url === '/api/fs/share-links') {
      if (links instanceof Error) throw links;
      return structuredClone(links);
    }
    if (url === '/api/fs/shared-by-me') return structuredClone(folders);
    throw new Error(`unexpected ${url}`);
  });
}

function makeFm() {
  document.body.innerHTML = `<div id="win"><div class="fm-main-pane"><div class="fm-viewport"></div></div>
    <input class="fm-search" /></div>`;
  return {
    windowEl: $('#win'),
    viewport: $('.fm-viewport'),
    searchInput: $('.fm-search'),
    titleFolderSpan: document.createElement('span'),
    pane: { visit: vi.fn(), resetSelection: vi.fn() },
    sidebarTree: { updateActive: vi.fn() },
    loadPath: vi.fn(),
    showInFolder: vi.fn(),
    updateSelectionToolbar: vi.fn(),
    updateNavButtons: vi.fn(),
  };
}

async function open(user = ADMIN) {
  /** @type {any} */ (globalThis).kibotoUser = user;
  fm = makeFm();
  await page.showShared(fm);
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW * 1000);
  vi.clearAllMocks();
  serve();
});
afterEach(() => {
  vi.useRealTimers();
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('Files › Shared by me (filescv-d)', () => {
  it('is a page of its own in the window, in its history, with the folders and the links', async () => {
    await open();
    expect(fm._atShared).toBe(true);
    expect(fm.currentPath).toBe('kiboto:shared');
    expect(fm.pane.visit).toHaveBeenCalledWith('kiboto:shared');
    expect(fm.windowEl.classList.contains('fm-shared-win')).toBe(true);
    expect($('.fm-main-pane').classList.contains('fm-at-shared')).toBe(true);
    expect(fm.searchInput.placeholder).toBe('Search what you shared');
    expect($('.fmsb-h1').textContent).toBe('Shared by me');
    // the folders opened to people at home, with who can do what, and Change for the share sheet
    const folders = $$('.fmsb-folder');
    expect(folders.map((r) => r.querySelector('.fmsb-title').textContent)).toEqual(['Photos', 'Music']);
    expect(folders[0].querySelector('.fmsb-who').textContent).toBe('Alex can change · Den can only look');
    expect(folders[1].querySelector('.fmsb-who').textContent).toBe('Group band (3) can change');
    folders[0].querySelector('[data-sb-change]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(openShareLinkModal).toHaveBeenCalledWith('/mnt/user/Photos', 'Photos', null, { isDir: true });
    // the person's own links, newest first, with how they work, their state and their use
    expect(names()).toEqual(['School trip photos', 'Holidays', 'Tickets.pdf', 'Old flat photos']);
    const row = (token) => $(`[data-sb-row="${token}"]`);
    expect(row('hol').querySelector('.fmsb-sub').textContent).toBe('Folder · view and download');
    expect(row('hol').querySelector('.fmsb-count').textContent).toBe('Opened: 12');
    expect(row('trip').querySelector('.fmsb-sub').textContent).toBe('Send me files · into School trip photos');
    expect(row('trip').querySelector('.fmsb-count').textContent).toBe('23 files received');
    expect(row('trip').querySelector('.fmsb-state').textContent).toBe('Never ends');
    expect(row('tix').querySelector('.fmsb-sub').textContent).toBe('File · Download limit: 5');
    expect(row('tix').querySelector('.fmsb-state').textContent).toMatch(/^Ended /);
    expect(row('old').querySelector('.fmsb-sub').textContent).toBe('What it shares is no longer there');
    expect(row('old').querySelector('.fmsb-state').textContent).toBe('Not working');
    // an ended link's Copy is off and says why
    const copy = /** @type {HTMLButtonElement} */ (row('tix').querySelector('[data-sb-copy]'));
    expect(copy.disabled).toBe(true);
    expect(copy.title).toBe('This link no longer works');
  });

  it('counts the folders as working in the chips, which show one kind of link', async () => {
    await open();
    const chip = (v) => $(`[data-sb-filter="${v}"]`);
    expect(chip('all').textContent).toBe('All6');
    expect(chip('valid').textContent).toBe('Working4');
    expect(chip('expired').textContent).toBe('Ended1');
    expect(chip('broken').textContent).toBe('Not working1');
    chip('expired').click();
    expect(names()).toEqual(['Tickets.pdf']);
    expect($$('.fmsb-folder')).toHaveLength(0);
    expect($('[data-sb-filter="expired"]').getAttribute('aria-pressed')).toBe('true');
    $('[data-sb-filter="valid"]').click();
    expect(names()).toEqual(['School trip photos', 'Holidays']);
    expect($$('.fmsb-folder')).toHaveLength(2);
    $('[data-sb-filter="all"]').click();
    const sort = /** @type {HTMLSelectElement} */ ($('[data-sb-sort]'));
    sort.value = 'old';
    sort.dispatchEvent(new Event('change', { bubbles: true }));
    expect(names()).toEqual(['Old flat photos', 'Tickets.pdf', 'Holidays', 'School trip photos']);
    page.sharedSearch(fm, 'hol');
    expect(names()).toEqual(['Holidays']);
    page.sharedSearch(fm, 'zzz');
    expect($('.fmbin-none').textContent).toBe('Nothing matches these filters.');
  });

  it("gives an administrator everyone's links in a tab, with who made each", async () => {
    await open();
    expect($$('[role="tab"]').map((b) => b.textContent)).toEqual(['Mine', 'Everyone’s']);
    expect(names()).not.toContain('Diary');
    $('[data-sb-tab="all"]').click();
    expect(names()).toContain('Diary');
    expect($$('.fmsb-folder')).toHaveLength(0); // the folders are the household's: on Mine
    const sealed = $('[data-sb-row="sealed:abc"]');
    expect(sealed.querySelector('.fmsb-sub').textContent).toContain('Made by alex');
    expect(/** @type {HTMLButtonElement} */ (sealed.querySelector('[data-sb-copy]')).disabled).toBe(true);
    // its panel: no address, nothing to change, but Stop sharing
    /** @type {HTMLElement} */ (sealed.querySelector('[data-sb-open]')).click();
    expect($('.fmsb-url')).toBeNull();
    expect($('[data-sb-ends]')).toBeNull();
    const pw = /** @type {HTMLButtonElement} */ ($('[data-sb-pw]'));
    expect(pw.disabled).toBe(true);
    expect(pw.title).toBe('Only the person who made a working link changes it');
    expect($('.fmsb-status').textContent).toContain("In another person's private folder");
    expect($('[data-sb-act="stop"]')).not.toBeNull();
  });

  it('opens at the tab another place asked for (Settings: everyone’s links)', async () => {
    page.wantTab('all');
    await open();
    expect($('[data-sb-tab="all"]').getAttribute('aria-selected')).toBe('true');
    await page.showShared(fm, true);
    expect($('[data-sb-tab="all"]').getAttribute('aria-selected')).toBe('true'); // asked once
  });

  it('shows a person only their own links, without tabs or folders', async () => {
    serve(LINKS.slice(0, 4));
    await open(PERSON);
    expect($$('[role="tab"]')).toHaveLength(0);
    expect($$('.fmsb-folder')).toHaveLength(0);
    expect(api.get).not.toHaveBeenCalledWith('/api/fs/shared-by-me');
    expect(names()).toHaveLength(4);
  });

  it('opens a link in the side panel: address with Copy and QR, its numbers, where it works', async () => {
    await open();
    $('[data-sb-open="hol"]').click();
    expect($('[data-sb-row="hol"]').classList.contains('is-chosen')).toBe(true);
    expect($('.fmsb-side-title').textContent).toBe('Holidays');
    expect($('.fmsb-status').textContent).toContain('Working');
    expect($('.fmsb-status').textContent).toContain('2 days left');
    expect($('.fmsb-url').textContent).toBe('nas.test/api/fs/shared/hol');
    expect($$('.fmsb-stat dd').map((d) => d.textContent)).toEqual(['12', expect.any(String), 'No']);
    expect($('.fmsb-reach').textContent).toContain('Not from away');
    $('.fmsb-side [data-sb-copy]').click();
    expect(copyTextToClipboard).toHaveBeenCalledWith('http://nas.test/api/fs/shared/hol');
    $('[data-sb-act="qr"]').click();
    expect(/** @type {HTMLElement} */ ($('[data-sb-qr]')).hidden).toBe(false);
    $('[data-sb-act="away"]').click(); // the household's links work at home only: an administrator turns that on
    expect(openShareLinksSettings).toHaveBeenCalled();
    $('[data-sb-act="more"]').click();
    expect(openShareLinkModal).toHaveBeenCalledWith('/mnt/user/homes/sam/Holidays', 'Holidays', null, { isDir: true });
    $('[data-sb-act="show"]').click();
    expect(fm.showInFolder).toHaveBeenCalledWith({ path: '/mnt/user/homes/sam/Holidays' });
    expect($('.fmsb-stop .fmsb-note').textContent).toBe(
      'The link stops working at once. The folder stays where it is.'
    );
    $('[data-sb-act="close"]').click();
    expect($('.fmsb-side')).toBeNull();
    expect(document.activeElement).toBe($('[data-sb-open="hol"]'));
  });

  it('changes when the link stops and its password, as the server answers', async () => {
    await open();
    $('[data-sb-open="hol"]').click();
    /** @type {any} */ (api.patch).mockResolvedValueOnce({ expires_at: NOW + 30 * 86400, has_password: false });
    const ends = /** @type {HTMLSelectElement} */ ($('[data-sb-ends]'));
    ends.value = '720';
    ends.dispatchEvent(new Event('change', { bubbles: true }));
    expect(api.patch).toHaveBeenCalledWith('/api/fs/share-links/hol', { expires_hours: 720 });
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('The link is changed.', 'success'));
    // no end needs a password: said before anything is sent
    const again = /** @type {HTMLSelectElement} */ ($('[data-sb-ends]'));
    again.value = '0';
    again.dispatchEvent(new Event('change', { bubbles: true }));
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(showToast).toHaveBeenCalledWith('A link that never ends needs a password.', 'error');
    // the switch opens the field; Save sends the password
    $('[data-sb-pw]').click();
    expect(/** @type {HTMLElement} */ ($('[data-sb-pw-row]')).hidden).toBe(false);
    $('[data-sb-act="pw-save"]').click();
    expect(showToast).toHaveBeenCalledWith('Type the password, or turn the password off.', 'error');
    /** @type {HTMLInputElement} */ ($('[data-sb-pw-input]')).value = ' Tulip-77 ';
    /** @type {any} */ (api.patch).mockResolvedValueOnce({ expires_at: NOW + 30 * 86400, has_password: true });
    $('[data-sb-pw-input]').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(api.patch).toHaveBeenLastCalledWith('/api/fs/share-links/hol', { password: 'Tulip-77' });
    await vi.waitFor(() => expect($('[data-sb-pw]').getAttribute('aria-checked')).toBe('true'));
    // off again: the server decides (a link without end keeps its password)
    /** @type {any} */ (api.patch).mockRejectedValueOnce(new Error('A link that never ends needs a password.'));
    $('[data-sb-pw]').click();
    expect(api.patch).toHaveBeenLastCalledWith('/api/fs/share-links/hol', { password_off: true });
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenLastCalledWith('A link that never ends needs a password.', 'error')
    );
  });

  it('lets only a working link of the person change: an ended one shows its state', async () => {
    await open();
    $('[data-sb-open="tix"]').click();
    expect($('[data-sb-ends]')).toBeNull();
    expect($('.fmsb-status').getAttribute('data-state')).toBe('expired');
    expect(/** @type {HTMLButtonElement} */ ($('.fmsb-side [data-sb-copy]')).disabled).toBe(true);
    expect($('.fmsb-stop .fmsb-note').textContent).toBe('The link stops working at once. The file stays where it is.');
  });

  it('"…" offers Show in Files and Stop sharing; stopping asks first, then reads the links again', async () => {
    await open();
    const more = $('[data-sb-more="hol"]');
    more.click();
    expect(more.getAttribute('aria-expanded')).toBe('true');
    expect($$('.fmsb-menu [role="menuitem"]').map((b) => b.textContent)).toEqual(['Show in Files', 'Stop sharing']);
    expect(document.activeElement).toBe($('.fmsb-menu [role="menuitem"]'));
    $('.fmsb-menu').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect($('.fmsb-menu')).toBeNull();
    expect(document.activeElement).toBe(more);
    more.click();
    $('[data-sb-menu="stop"]').click();
    expect(showDangerConfirm).toHaveBeenCalledTimes(1);
    const [, question, yes] = /** @type {any} */ (showDangerConfirm).mock.calls[0];
    expect(question).toContain('Holidays');
    expect(api.delete).not.toHaveBeenCalled();
    serve(LINKS.filter((l) => l.token !== 'hol'));
    await yes();
    expect(api.delete).toHaveBeenCalledWith('/api/fs/share-links/hol');
    expect(showToast).toHaveBeenCalledWith('The link no longer works.', 'success');
    expect(names()).not.toContain('Holidays');
    /** @type {any} */ (api.delete).mockRejectedValueOnce(new Error('Share link not found'));
    await page.askStop(fm, LINKS[1]);
    await /** @type {any} */ (showDangerConfirm).mock.calls[1][2]();
    expect(showToast).toHaveBeenCalledWith('Share link not found', 'error');
  });

  it('has an empty state, and an error state with a way to try again', async () => {
    serve([], { folders: [], can_change: true });
    await open();
    expect($('.empty-state-title').textContent).toBe('No shared links yet.');
    serve(new Error('Server away'));
    await page.showShared(fm, true);
    expect($('.empty-state-title').textContent).toBe('The links could not be loaded.');
    expect($('.empty-state-body').textContent).toBe('Server away');
    serve();
    $('#fmsb-retry').click();
    await vi.waitFor(() => expect(names()).toHaveLength(4));
  });

  it('opens from other places (Start, Settings, the share sheet) as Files at this page', async () => {
    await openSharedLinks({ everyone: true });
    expect(fmOpen).toHaveBeenCalledWith('kiboto:shared');
    await open();
    expect($('[data-sb-tab="all"]').getAttribute('aria-selected')).toBe('true');
  });

  it('keeps the words of a link that other parts of Files use', () => {
    expect(linkState({ is_expired: true })).toBe('Ended');
    expect(linkState({ limit_reached: true })).toBe('All downloads used');
    expect(linkState({ expires_at: null })).toBe('Never ends');
    expect(linkKind({ is_expired: true })).toBe('expired');
    expect(linkKind({ is_active: false })).toBe('broken');
    expect(linkKind({ is_active: true })).toBe('valid');
    expect(makerLine({ created_by: 'den', maker_deleted: true }, 'sam')).toContain('whose account was deleted');
    expect(makerLine({ created_by: 'sam' }, 'sam')).toBe('');
  });
});
