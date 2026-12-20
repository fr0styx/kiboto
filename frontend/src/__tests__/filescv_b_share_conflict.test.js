// filescv-b (the board FilesShare): the share sheet's people at home — a field with suggestions, a
// "Can change / Can only look" menu and Remove per person, administrators fixed — on the same share
// access list as Settings; the link made before shown as the sheet's own with how often it was opened
// and the day it stops; the folder's items and size; and the "already there" dialog with two tick
// cards that map onto Skip / Replace / Keep both.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
vi.mock('../utils.js', async (orig) => ({ ...(await orig()), copyTextToClipboard: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { openShareLinkModal, linkOnWords, endsOptions, endWords, folderFacts } =
  await import('../components/fm-share-dialog.js');
const { peopleModel, accessWith, matching, roleWord, fillPeopleEditor } =
  await import('../components/fm-share-people.js');
const conflict = await import('../components/fm-conflict-dialog.js');
const { askConflicts, titleOf, doingText, keptName, tickAnswer, sidePicture, folderName } = conflict;
const { setPlaces } = await import('../components/fm-places.js');
const { resetFolderSizes, wantFolderSizes } = await import('../components/fm-folder-sizes.js');
const { forgetWho } = await import('../components/fm-who.js');

const q = (s) => /** @type {any} */ (document.querySelector(s));
const NOW = Date.UTC(2026, 11, 13, 12, 0, 0); // 13 Dec 2026, 12:00 UTC
const ADMIN = { username: 'alex', role_id: 'superadmin', scopes: ['*'], preferences: {} };

const ACCESS = {
  default_level: 'none',
  role_defaults: {},
  shares: [
    { name: 'Family', path: '/mnt/user/Family', users: { sam: 'write', den: 'read' }, groups: { kids: 'read' } },
    { name: 'Media', path: '/mnt/user/Media', users: { sam: 'read' } },
  ],
};
const WHO = {
  host: '',
  shares: [
    {
      name: 'Family',
      people: [
        { username: 'alex', name: 'Alex', role: 'superadmin', admin: true, level: 'write' },
        { username: 'sam', name: 'Sam', role: 'share_user', admin: false, level: 'write' },
        { username: 'den', name: 'Den', role: 'kid', admin: false, level: 'read' },
        { username: 'ana', name: 'Ana', role: 'guest', admin: false, level: 'none' },
      ],
    },
  ],
};
const GROUPS = {
  groups: [
    { name: 'kids', members: ['den'] },
    { name: 'grown-ups', members: ['sam', 'alex'] },
  ],
};

/** @type {any[]} */
let links = [];
function server() {
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/storage/share-access') return ACCESS;
    if (url === '/api/storage/share-access/who') return WHO;
    if (url === '/api/groups') return GROUPS;
    if (url === '/api/fs/share-links') return links;
    if (url === '/api/fs/settings') return { links: { default_days: 7, allow_no_end: true }, links_away: false };
    return {};
  });
  return vi.spyOn(api, 'put').mockResolvedValue({});
}

function fakeWindow(fileList = []) {
  const windowEl = document.createElement('div');
  document.body.append(windowEl);
  windowEl.getBoundingClientRect = () =>
    /** @type {any} */ ({ left: 0, top: 0, right: 1280, bottom: 820, width: 1280, height: 820 });
  return { windowEl, fileList };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
  links = [];
  resetFolderSizes();
  forgetWho();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.mocked(showToast).mockClear();
  document.body.innerHTML = '';
  delete (/** @type {any} */ (window).getActiveFmInstance);
  delete (/** @type {any} */ (globalThis).kibotoUser);
  setPlaces(null);
});

describe('people at home (fm-share-people)', () => {
  it('rows for those who can open it, the reader first and administrators fixed; the rest are suggestions', () => {
    const { rows, suggestions } = peopleModel(ACCESS.shares[0], WHO.shares[0].people, GROUPS.groups, 'alex');
    expect(rows.map((r) => [r.name, r.level, r.fixed])).toEqual([
      ['You (Alex)', 'write', true],
      ['Sam', 'write', false],
      ['Den', 'read', false],
      ['Group kids', 'read', false],
    ]);
    expect(rows[2].note).toBe('Kid');
    expect(rows[3].note).toBe('People in it: 1');
    expect(suggestions.map((s) => s.name)).toEqual(['Ana', 'Group grown-ups']);
    expect(suggestions[0].guest).toBe(true);
    expect(matching(suggestions, 'gro').map((s) => s.id)).toEqual(['grown-ups']);
    expect(matching(suggestions, 'ANA').map((s) => s.id)).toEqual(['ana']);
    expect(matching(suggestions, '')).toHaveLength(2);
    expect(roleWord('share_user')).toBe('Family member');
    expect(roleWord('nobody')).toBe('');
  });

  it('does not offer writing to a read-only role or suggest someone who cannot open files', async () => {
    globalThis.kibotoUser = ADMIN;
    server();
    const slot = document.createElement('div');
    document.body.append(slot);
    const people = [
      { username: 'alex', role: 'auditor', level: 'read', cap: 'read' },
      { username: 'blocked', cap: 'none' },
    ];
    expect(peopleModel({}, people, []).suggestions).toHaveLength(0);
    const base = WHO.shares[0];
    const who = { ...WHO, shares: [{ ...base, people }] };
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.endsWith('/who') ? who : url.endsWith('/groups') ? { groups: [] } : ACCESS
    );
    await fillPeopleEditor(slot, '/mnt/user/Family');
    expect(Array.from(slot.querySelectorAll('.fm-sp-level option'), (o) => o.value)).toEqual(['read', 'none']);
  });

  it('sends every share whole, with one level changed; a group taken off is left out', () => {
    const sam = accessWith(ACCESS, 'Family', { kind: 'person', id: 'Sam' }, 'read');
    expect(sam.shares.Family).toEqual({ users: { sam: 'read', den: 'read' }, groups: { kids: 'read' } });
    expect(sam.shares.Media).toEqual({ users: { sam: 'read' } }); // the others are kept as they are
    const gone = accessWith(ACCESS, 'Family', { kind: 'person', id: 'den' }, null);
    expect(gone.shares.Family.users.den).toBe('none'); // removed: not left to a default
    const kids = accessWith(ACCESS, 'Family', { kind: 'group', id: 'kids' }, null);
    expect(kids.shares.Family.groups).toBeUndefined();
    const grown = accessWith(ACCESS, 'Media', { kind: 'group', id: 'grown-ups' }, 'write');
    expect(grown.shares.Media.groups).toEqual({ 'grown-ups': 'write' });
  });

  it('the editor: a menu per person, Remove, and a field that adds someone who can only look', async () => {
    globalThis.kibotoUser = ADMIN;
    const put = server();
    const slot = document.createElement('div');
    document.body.append(slot);
    expect(await fillPeopleEditor(slot, '/mnt/user/Family/Holidays')).toBe(true);
    const names = [...slot.querySelectorAll('.fm-sp-name')].map((n) => n.textContent);
    expect(names).toEqual(['You (Alex)', 'Sam', 'Den', 'Group kids']);
    expect(slot.querySelectorAll('.fm-sp-fixed')).toHaveLength(1); // the administrator always can
    const menus = /** @type {HTMLSelectElement[]} */ ([...slot.querySelectorAll('.fm-sp-level')]);
    expect([...menus[0].options].map((o) => o.textContent)).toEqual(['Can change', 'Can only look', 'Remove']);
    expect(menus[0].getAttribute('aria-label')).toBe('What Sam can do');
    menus[0].value = 'read';
    menus[0].dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0][1].shares.Family.users.sam).toBe('read');
    await vi.waitFor(() => expect(slot.querySelector('#fm-share-add-input')).not.toBeNull());

    const input = /** @type {HTMLInputElement} */ (slot.querySelector('#fm-share-add-input'));
    input.dispatchEvent(new Event('focus'));
    const list = /** @type {HTMLElement} */ (slot.querySelector('#fm-share-suggest'));
    expect(list.hidden).toBe(false);
    expect(input.getAttribute('aria-expanded')).toBe('true');
    expect([...list.querySelectorAll('[role=option]')].map((o) => o.querySelector('.fm-sp-name')?.textContent)).toEqual(
      ['Ana', 'Group grown-ups']
    );
    const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true });
    const outer = vi.fn();
    document.body.addEventListener('keydown', outer);
    input.dispatchEvent(esc);
    expect(list.hidden).toBe(true);
    expect(outer).not.toHaveBeenCalled(); // the list closes, not the sheet
    input.value = 'an';
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown' }));
    expect(input.getAttribute('aria-activedescendant')).toBe('fm-share-sug-0');
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    await vi.waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    expect(put.mock.calls[1][1].shares.Family.users.ana).toBe('read'); // added: can only look, to start
    document.body.removeEventListener('keydown', outer);
  });

  it('checks the revision before editing a single folder and reports conflicting changes', async () => {
    globalThis.kibotoUser = ADMIN;
    const put = server().mockRejectedValueOnce({ status: 412 });
    const revision = '"first"';
    const access = { ...ACCESS, revision };
    const slot = document.createElement('div');
    document.body.append(slot);
    vi.mocked(api.get).mockResolvedValueOnce(access).mockResolvedValueOnce(WHO).mockResolvedValueOnce(GROUPS);
    await fillPeopleEditor(slot, '/mnt/user/Family');
    expect(slot.textContent).toContain('Permissions changed');
    expect(slot.querySelector('select')).toBeNull();
    vi.mocked(api.get)
      .mockResolvedValueOnce(access)
      .mockResolvedValueOnce({ ...WHO, revision })
      .mockResolvedValueOnce(GROUPS);
    await fillPeopleEditor(slot, '/mnt/user/Family');
    const menu = /** @type {HTMLSelectElement} */ (slot.querySelector('.fm-sp-level'));
    menu.value = 'read';
    menu.dispatchEvent(new Event('change'));
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith(expect.stringContaining('Permissions changed'), 'error')
    );
    expect(put).toHaveBeenCalledExactlyOnceWith(
      '/api/storage/share-access',
      { shares: { Family: expect.any(Object) } },
      { headers: { 'If-Match': revision } }
    );
  });

  it('a guest only ever looks; a group is taken off with Remove; a failed save is said', async () => {
    globalThis.kibotoUser = ADMIN;
    const put = server();
    const who = structuredClone(WHO);
    who.shares[0].people[3].level = 'read';
    vi.mocked(api.get).mockImplementation(async (url) =>
      url === '/api/storage/share-access/who' ? who : url === '/api/storage/share-access' ? ACCESS : GROUPS
    );
    const slot = document.createElement('div');
    document.body.append(slot);
    await fillPeopleEditor(slot, '/mnt/user/Family');
    const row = [...slot.querySelectorAll('.fm-sp-row')].find((r) => r.textContent.includes('Ana'));
    const menu = /** @type {HTMLSelectElement} */ (row?.querySelector('select'));
    expect([...menu.options].map((o) => o.value)).toEqual(['read', 'none']);
    put.mockRejectedValueOnce(new Error('No way'));
    const group = /** @type {HTMLSelectElement} */ ([...slot.querySelectorAll('.fm-sp-row.is-group select')][0]);
    group.value = 'none';
    group.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('No way', 'error'));
    expect(put.mock.calls[0][1].shares.Family.groups).toBeUndefined();
  });

  it('outside a shared folder, or when the lists cannot be read, the editor leaves the place to the details part', async () => {
    server();
    const slot = document.createElement('div');
    document.body.append(slot);
    expect(await fillPeopleEditor(slot, '/mnt/disks/usb/a')).toBe(false);
    vi.mocked(api.get).mockRejectedValue(new Error('403'));
    expect(await fillPeopleEditor(slot, '/mnt/user/Family')).toBe(false);
    expect(slot.innerHTML).toBe('');
  });
});

describe('the link in words', () => {
  it('made today by you, times opened: 2; by someone else; once; files received', () => {
    globalThis.kibotoUser = ADMIN;
    const now = NOW / 1000;
    expect(linkOnWords({ created_at: now - 3 * 3600, created_by: 'alex', download_count: 2 }, now)).toBe(
      'On · made today by you · times opened: 2'
    );
    expect(linkOnWords({ created_at: now - 30, download_count: 0 }, now)).toBe('On · made just now by you');
    expect(linkOnWords({ created_at: now - 3 * 86400, created_by: 'sam', download_count: 1 }, now)).toMatch(
      /^On · made (10 Dec|Dec 10) by sam · opened once$/
    );
    expect(linkOnWords({ created_at: now - 3600, created_by: 'sam' }, now)).toBe('On · made today by sam');
    expect(linkOnWords({ created_at: now - 3 * 86400, created_by: 'alex' }, now)).toMatch(
      /^On · made (10 Dec|Dec 10) by you$/
    );
    expect(linkOnWords({ created_at: now - 3600, kind: 'upload', received_count: 3 }, now)).toBe(
      'On · made today by you · 3 files received'
    );
  });

  it('the ends carry their day; a made link says when it stops', () => {
    const now = NOW / 1000;
    const box = document.createElement('select');
    box.innerHTML = String(endsOptions(now));
    const day = (s) => s.replace(/(Dec|Jan) (\d+)/, '$2 $1'); // the page's language orders day and month
    expect([...box.options].map((o) => day(o.textContent))).toEqual([
      'In 1 day · 14 Dec',
      'In 7 days · 20 Dec',
      'In 30 days · 12 Jan',
      'No end',
    ]);
    expect(day(endWords(now + 7 * 86400 - 60, now))).toBe('In 7 days · 20 Dec');
    expect(endWords(0, now)).toBe('No end');
    expect(day(endWords(now + 3 * 86400, now))).toMatch(/^16 Dec/);
  });
});

describe('the folder’s items and size', () => {
  it('from what the list knows; asked when not known; left out for a sleeping drive', async () => {
    const post = vi.spyOn(api, 'post').mockImplementation(async (_url, body) => ({
      sizes: Object.fromEntries(
        /** @type {any} */ (body).paths.map((p) => [
          p,
          p.endsWith('asleep') ? { state: 'asleep' } : { state: 'ok', bytes: 1288490189, items: 64 },
        ])
      ),
    }));
    const changed = vi.fn();
    expect(folderFacts('/mnt/user/Family/Holidays', changed)).toBe('');
    await vi.waitFor(() => expect(changed).toHaveBeenCalled());
    expect(folderFacts('/mnt/user/Family/Holidays')).toBe('64 items · 1.2 GB');
    await wantFolderSizes(['/mnt/disks/asleep'], () => {});
    expect(folderFacts('/mnt/disks/asleep', changed)).toBe('');
    expect(post).toHaveBeenCalledTimes(2); // asked once each, never again while known
  });
});

describe('the share sheet as the board draws it', () => {
  it('an administrator in a shared folder: the people editor, the link made before as on, its own scroll', async () => {
    globalThis.kibotoUser = ADMIN;
    server();
    const now = NOW / 1000;
    links = [
      {
        token: 'q7Hk2',
        url: '/api/fs/shared/q7Hk2',
        path: '/mnt/user/Family/Holidays',
        kind: 'download',
        created_at: now - 2 * 3600,
        created_by: 'alex',
        download_count: 2,
        expires_at: now + 7 * 86400,
        is_active: true,
      },
    ];
    vi.spyOn(api, 'post').mockResolvedValue({ sizes: {} });
    const win = fakeWindow([{ path: '/mnt/user/Family/Holidays', name: 'Holidays', is_dir: true }]);
    /** @type {any} */ (window).getActiveFmInstance = () => win;
    openShareLinkModal('/mnt/user/Family/Holidays', 'Holidays');
    const pop = q('.fm-share-sheet');
    expect(pop.style.width).toBe('620px');
    expect(pop.style.left).toBe('600px'); // the board's place at the right of a wide window
    expect(pop.style.top).toBe('52px');
    await vi.waitFor(() => expect(q('#fm-share-add-input')).not.toBeNull());
    await vi.waitFor(() => expect(q('#fm-share-result-section').hidden).toBe(false));
    expect(q('#fm-share-link-state').textContent).toBe('On · made today by you · times opened: 2');
    expect(q('#fm-share-link-on').getAttribute('aria-checked')).toBe('true');
    const ends = q('#fm-share-expires');
    expect(ends.options[ends.selectedIndex].textContent).toMatch(/^In 7 days · (20 Dec|Dec 20)$/);
    expect(q('#fm-share-create-section').disabled).toBe(true); // as it was made
    expect(q('.fm-share-warn .fm-share-warn-pic')).not.toBeNull();
    expect(q('.fm-share-warn').textContent).toContain('not the people you send it to');
    expect(q('#fm-share-copy-btn .fm-share-copy-word').textContent).toBe('Copy link');
    q('#fm-share-copy-btn').click();
    expect(q('#fm-share-copy-btn .fm-share-copy-word').textContent).toBe('Copied');
    expect(q('#fm-share-copy-btn svg')).not.toBeNull(); // its picture stays
  });
});

describe('the "already there" dialog (fm-conflict-dialog)', () => {
  const clash = (name, here, incoming, extra = {}) => ({
    name,
    dest_info: here,
    source_info: incoming,
    ...extra,
  });

  it('says how many, what is brought and from where, and the name the new one would get', () => {
    const files = [
      clash('a.jpg', { size: 1 }, { size: 2 }),
      clash('b.jpg', { size: 1 }, { size: 2 }),
      clash('c.jpg', { size: 1 }, { size: 2 }),
    ];
    expect(titleOf(files, 'Holidays')).toBe('3 of the files are already in Holidays');
    expect(titleOf([clash('x', { is_dir: true }, { is_dir: true }), files[0]], 'Holidays')).toBe(
      '2 of the items are already in Holidays'
    );
    expect(titleOf([files[0]], 'Holidays')).toBe('“a.jpg” is already in Holidays');
    const from = Array.from({ length: 12 }, (_, i) => `/mnt/user/Phone uploads/IMG_${2040 + i}.HEIC`);
    expect(doingText('copy', from, files)).toBe('Copying 12 photos from Phone uploads.');
    expect(doingText('move', ['/mnt/user/a/x'], [clash('x', {}, { is_dir: true })])).toBe('Moving 1 folder from a.');
    expect(doingText('upload', from)).toBe('');
    expect(keptName('IMG_2042.HEIC', '/d', 'upload')).toBe('IMG_2042 (2).HEIC');
    expect(keptName('IMG_2042.HEIC', '/d', 'copy')).toBe('IMG_2042 (1).HEIC');
    expect(keptName('trip.v2', '/d', 'copy', true)).toBe('trip.v2 (1)'); // a folder keeps its dots
    document.body.innerHTML = '<div data-path="/d/a (1).txt"></div>';
    expect(keptName('a.txt', '/d', 'copy')).toBe('a (2).txt'); // a name the page shows is taken
    expect(folderName('/mnt/user/Family/Holidays')).toBe('Holidays');
    expect(tickAnswer(true, true)).toBe('keep_both');
    expect(tickAnswer(true, false)).toBe('skip');
    expect(tickAnswer(false, true)).toBe('overwrite');
  });

  it('pictures only of photos and videos, never of a folder or a file read whole', () => {
    expect(sidePicture('/a/IMG.HEIC', { isDir: false, mtime: 5 })).toContain('thumb=1');
    expect(sidePicture('/a/IMG.HEIC', { isDir: false, mtime: 5 })).toContain('v=5');
    expect(sidePicture('/a/clip.gif', { isDir: false, mtime: 5 })).toBe('');
    expect(sidePicture('/a/notes.txt', { isDir: false, mtime: 5 })).toBe('');
    expect(sidePicture('/a/Holidays', { isDir: true, mtime: 5 })).toBe('');
    expect(sidePicture('', { isDir: false, mtime: 5 })).toBe('');
  });

  it('two tick cards: both = Keep both, one = Skip or Replace; one is always kept; Replace is not red', async () => {
    const t0 = NOW / 1000;
    const answer = askConflicts({
      conflicts: [
        clash('IMG_2042.HEIC', { size: 2900000, mtime: t0 - 3 * 3600 }, { size: 3000000, mtime: t0 - 2 * 3600 }),
        clash('IMG_2043.HEIC', { size: 1, mtime: 1 }, { size: 1, mtime: 1 }),
      ],
      action: 'copy',
      destDir: '/mnt/user/Family/Holidays',
      sources: ['/mnt/user/Phone uploads/IMG_2042.HEIC', '/mnt/user/Phone uploads/IMG_2043.HEIC'],
    });
    const dlg = q('#modal-fm-collision [role=dialog]');
    expect(q('#fm-collision-title').textContent).toBe('2 of the files are already in Holidays');
    expect(q('#fm-collision-desc').textContent).toBe('Copying 2 photos from Phone uploads. File 1 of 2: IMG_2042.HEIC');
    expect(dlg.textContent).toContain('The new one is then called IMG_2042 (1).HEIC.');
    expect(q('[data-side=here] .fm-clash-side-head').textContent).toBe('Keep the one in Holidays');
    expect(q('[data-side=incoming] .fm-clash-mark').textContent).toBe('Newer · Larger');
    expect(q('[data-side=here] .fm-clash-when').textContent).toMatch(/^Changed Today, /);
    expect(q('[data-side=here] img.fm-clash-thumb').getAttribute('src')).toContain('thumb=1');
    expect(q('#fm-collision-overwrite').className).not.toContain('is-danger');
    expect(q('#fm-collision-cancel')).toBeNull();
    const main = () => [...dlg.querySelectorAll('.fm-clash-actions .is-primary')].map((b) => b.id);
    expect(main()).toEqual(['fm-collision-keep-both']);
    const here = q('#fm-collision-tick-here');
    const incoming = q('#fm-collision-tick-incoming');
    here.click(); // untick the one there: the new one replaces it
    expect(main()).toEqual(['fm-collision-overwrite']);
    expect(q('[data-side=here]').classList.contains('is-on')).toBe(false);
    incoming.click(); // untick the last one: the other is ticked, one is always kept
    expect(here.checked).toBe(true);
    expect(incoming.checked).toBe(false);
    expect(main()).toEqual(['fm-collision-skip']);
    // a picture the server refuses (a sleeping drive) leaves the icon
    const img = q('[data-side=here] img.fm-clash-thumb');
    img.dispatchEvent(new Event('error'));
    expect(q('[data-side=here] img')).toBeNull();
    expect(q('[data-side=here] .fm-clash-icon').hidden).toBe(false);
    q('#fm-collision-skip').click();
    expect(q('#fm-collision-desc').textContent).toContain('File 2 of 2: IMG_2043.HEIC');
    q('#fm-collision-close').click();
    expect(await answer).toBeNull();
  });

  it('an upload onto a folder: the one there is always kept (a file never replaces a folder)', async () => {
    const answer = askConflicts({
      conflicts: [clash('Photos', { size: 0, mtime: 1, is_dir: true }, { size: 5, mtime: 2 })],
      action: 'upload',
      destDir: '/mnt/user/Docs',
    });
    const here = q('#fm-collision-tick-here');
    expect(here.disabled).toBe(true);
    q('#fm-collision-tick-incoming').click();
    expect(here.checked).toBe(true);
    expect(q('#fm-collision-overwrite')).toBeNull();
    q('#fm-collision-keep-both').click();
    expect(await answer).toEqual({ policy: 'keep_both', policies: { Photos: 'keep_both' }, forRest: false });
  });
});
