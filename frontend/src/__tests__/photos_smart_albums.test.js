/** Photos' smart albums (mkt-d): the rules in words in every language, the cards among the albums
 *  people made, the form that makes and changes them, opening one and deleting it. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const calls = [];
let answers = {};
const answer = async (method, url, body) => {
  calls.push([method, url, body]);
  const path = url.split('?')[0];
  const found = answers[`${method} ${path}`] ?? answers[path];
  if (found instanceof Error) throw found;
  return typeof found === 'function' ? found(url, body) : found;
};
vi.mock('../api.js', () => ({
  api: {
    get: (url) => answer('GET', url),
    put: (url, body) => answer('PUT', url, body),
    post: (url, body) => answer('POST', url, body),
    delete: (url) => answer('DELETE', url),
  },
}));
const toasts = [];
vi.mock('../toast.js', () => ({
  showToast: (msg, type) => toasts.push([msg, type]),
  showConfirmToast: vi.fn((title, msg, ok) => ok()),
  showDangerConfirm: vi.fn((title, msg, ok) => ok()),
}));
vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../components/file-preview-modal.js', () => ({ openFilePreviewModal: vi.fn() }));
vi.mock('../components/photos-app/viewer.js', () => ({ openViewer: vi.fn() }));

const i18n = await import('../i18n.js');
const smart = await import('../components/photos-app/smart-albums.js');
const albums = await import('../components/photos-app/albums.js');
const app = await import('../components/photos-app/photos-app.js');
const toast = await import('../toast.js');

const flush = async () => {
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
};
const ctxOf = (main, extra = {}) => ({
  main,
  overview: { is_admin: false, can_link: true, can_name: true, me: 'ann' },
  showList: vi.fn(),
  pick: vi.fn(),
  pickFrom: vi.fn(),
  setView: vi.fn((v, then) => then?.()),
  ...extra,
});
const SAM = {
  id: 's1',
  smart: true,
  title: 'Sam in 2025',
  owner: 'ann',
  users: ['ben'],
  groups: [],
  count: 38,
  added_at: 10,
  can_manage: true,
  match: 'all',
  covers: [{ file_id: 7, edge: 512 }],
  rules: [
    { kind: 'person', id: 3, label: 'Sam' },
    { kind: 'date', from: '2025-01-01', to: '2025-12-31' },
    { kind: 'favourite' },
  ],
};
const CHOICES = {
  people: [{ id: 3, name: 'Sam', count: 9 }],
  places: [{ key: 'Porto, Portugal', name: 'Porto', count: 4 }],
  things: [{ key: 'dog', count: 3 }],
  cameras: [{ key: 'Canon EOS R6', count: 2 }],
  folders: [{ key: '/mnt/user/Photos/Trips', name: 'Trips', count: 5 }],
};

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  answers = {};
  document.body.innerHTML = '';
});
afterEach(async () => {
  await i18n.setLanguage('en', { remember: false });
});

describe('the rules in words', () => {
  it('reads as the board says, people and things together, a whole year as the year', () => {
    expect(smart.summaryText(SAM)).toBe('People: Sam · 2025 · Favourites');
    const any = {
      match: 'any',
      rules: [
        { kind: 'thing', key: 'dog' },
        { kind: 'person', id: 4, label: '' },
        { kind: 'thing', key: 'cat' },
        { kind: 'format', key: 'raw' },
        { kind: 'words', q: 'red car' },
        { kind: 'folder', label: 'Trips' },
        { kind: 'folder', label: '' },
        { kind: 'camera', key: 'Canon EOS R6' },
        { kind: 'place', key: 'Porto, Portugal', label: 'Porto' },
        { kind: 'format', key: 'plain' },
      ],
    };
    expect(smart.summaryText(any)).toBe(
      'Any of: Things: dog, cat · People: someone · With RAW · “red car” · Folder: Trips · A folder you can’t open · Canon EOS R6 · Porto · Without RAW'
    );
    expect(smart.summaryText({ match: 'any', rules: [{ kind: 'favourite' }] })).toBe('Favourites'); // one rule: no "any of"
    expect(smart.summaryText(null)).toBe('');
    expect(smart.datesText({ from: '2025-03-01', to: '2025-03-31' })).toBe('Mar 1, 2025 – Mar 31, 2025');
    expect(smart.datesText({ from: '2024-06-02', to: '' })).toBe('From Jun 2, 2024');
    expect(smart.datesText({ from: '', to: '2023-01-31' })).toBe('Until Jan 31, 2023');
    expect(smart.ruleText({ kind: 'nope' })).toBe('');
    expect(smart.kindLabel('nope')).toBe('nope');
  });

  it.each([
    ['de', 'Personen: Sam · 2025 · Favoriten', 'Eine davon: Motive: dog · Mit RAW'],
    ['es', 'Personas: Sam · 2025 · Favoritos', 'Alguna de: Cosas: dog · Con RAW'],
    ['fr', 'Personnes : Sam · 2025 · Favoris', 'Au moins une : Objets : dog · Avec RAW'],
    ['zh', '人物：Sam · 2025 · 收藏', '任一：事物：dog · 含 RAW'],
  ])('in %s', async (lang, board, any) => {
    await i18n.loadTexts('photos');
    await i18n.setLanguage(lang, { remember: false });
    expect(smart.summaryText(SAM)).toBe(board);
    const two = {
      match: 'any',
      rules: [
        { kind: 'thing', key: 'dog' },
        { kind: 'format', key: 'raw' },
      ],
    };
    expect(smart.summaryText(two)).toBe(any);
    expect(smart.kindLabel('person')).not.toBe('Person in it');
  });
});

describe('Albums', () => {
  it('shows a smart album among the albums people made, with its mark and rules, and opens it', async () => {
    answers['/api/photos/shared-albums'] = {
      albums: [{ id: 'a1', title: 'Summer', owner: 'ann', count: 2, added_at: 1, users: [] }],
    };
    answers['/api/photos/smart-albums'] = { albums: [SAM] };
    answers['/api/photos/invitees'] = { users: [{ username: 'ben', name: 'Ben' }], groups: [] };
    answers['/api/photos/smart-albums/s1'] = { days: [], total: 0 };
    const main = document.createElement('div');
    document.body.appendChild(main);
    const ctx = ctxOf(main);
    expect(await albums.renderAlbums(ctx)).toHaveLength(2);
    expect(main.querySelector('.pa-al-sum').textContent).toBe('2 albums');
    const card = main.querySelector('[data-album="s1"]');
    expect(card.closest('li').className).toContain('is-smart');
    expect(card.querySelector('.pa-al-smart').textContent).toBe('Smart');
    expect(card.querySelector('.pa-al-rules').textContent).toBe('People: Sam · 2025 · Favourites');
    expect(card.textContent).toContain('38 photos · Made by you');
    expect(main.querySelector('[data-album="a1"] .pa-al-smart')).toBeNull();
    card.click();
    const [title, load, opts] = ctx.showList.mock.calls[0];
    expect(title).toBe('Sam in 2025');
    expect(opts).toMatchObject({ back: 'albums', note: 'People: Sam · 2025 · Favourites' });
    expect(opts.empty).toMatch(/No photos match these rules yet/);
    await load(300);
    expect(calls.at(-1)).toEqual(['GET', '/api/photos/smart-albums/s1?offset=300&limit=300', undefined]);
    answers['/api/photos/smart-albums/choices'] = CHOICES;
    opts.tool.run(); // Change rules and people: back to Albums with the album's form open
    await flush();
    expect(ctx.setView).toHaveBeenCalledWith('albums', expect.any(Function));
    const form = main.querySelector('[data-sm-form]');
    expect(form.querySelector('[name="title"]').value).toBe('Sam in 2025');
    expect(form.querySelectorAll('[data-sm-rule]')).toHaveLength(3);
    expect(form.querySelector('[data-sa-user="ben"]').checked).toBe(true);
    main.remove();
  });

  it('the ⋯ menu changes or deletes a smart album for its maker; nothing for the others', async () => {
    const theirs = { ...SAM, id: 's2', owner: 'ben', can_manage: false };
    answers['/api/photos/shared-albums'] = { albums: [] };
    answers['/api/photos/smart-albums'] = { albums: [SAM, theirs] };
    answers['/api/photos/invitees'] = { users: [], groups: [] };
    answers['/api/photos/smart-albums/choices'] = CHOICES;
    answers['DELETE /api/photos/smart-albums/s1'] = { deleted: 's1' };
    const main = document.createElement('div');
    document.body.appendChild(main);
    const ctx = ctxOf(main);
    await albums.renderAlbums(ctx, { only: 'shared' }); // both are shared with someone
    expect(main.querySelector('[data-al-menu="s2"]')).toBeNull();
    expect(albums.menuHtml(theirs, ctx.overview)).toBe('');
    main.querySelector('[data-al-menu="s1"]').click();
    const acts = [...main.querySelectorAll('[data-al-act]')].map((b) => b.dataset.alAct);
    expect(acts).toEqual(['smart-edit', 'smart-delete']);
    main.querySelector('[data-al-act="smart-edit"]').click();
    await flush();
    expect(main.querySelector('[data-sm-form]')).not.toBeNull();
    main.querySelector('[data-al-menu="s1"]').click();
    main.querySelector('[data-al-act="smart-delete"]').click();
    expect(toast.showDangerConfirm).toHaveBeenCalledWith(
      'Delete this album?',
      'The smart album and its rules go. No photo is moved or deleted.',
      expect.any(Function)
    );
    await flush();
    expect(calls.some((c) => c[0] === 'DELETE' && c[1] === '/api/photos/smart-albums/s1')).toBe(true);
    expect(calls.some((c) => c[0] === 'DELETE' && c[1].includes('shared-albums'))).toBe(false);
    main.remove();
  });

  it('makes a new smart album: every kind of rule, added and taken out, and says a bad rule', async () => {
    answers['/api/photos/shared-albums'] = { albums: [] };
    answers['/api/photos/smart-albums'] = new Error('down'); // the others still show
    answers['/api/photos/invitees'] = { users: [], groups: ['family'] };
    answers['/api/photos/smart-albums/choices'] = CHOICES;
    const main = document.createElement('div');
    document.body.appendChild(main);
    const ctx = ctxOf(main);
    await albums.renderAlbums(ctx);
    expect(main.querySelector('.pa-al-grid')).not.toBeNull();
    main.querySelector('[data-sm-new]').click();
    await flush();
    const form = main.querySelector('[data-sm-form]');
    expect(form.querySelector('[type="submit"]').textContent.trim()).toBe('Make the smart album');
    form.querySelector('[name="title"]').value = 'Trips';
    form.querySelector('input[value="any"]').checked = true;
    form.querySelector('[data-sa-group="family"]').checked = true;
    const set = (row, kind) => {
      const sel = row.querySelector('[data-sm-kind]');
      sel.value = kind;
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    };
    const rows = () => [...form.querySelectorAll('[data-sm-rule]')];
    for (const kind of ['person', 'place', 'thing', 'camera', 'folder', 'format', 'words', 'date']) {
      form.querySelector('[data-sm-add]').click();
      set(rows().at(-1), kind);
    }
    expect(rows()).toHaveLength(9); // a favourite to start with, and the eight
    rows()[7].querySelector('[data-sm-v]').value = 'red car';
    rows()[8].querySelector('[data-sm-from]').value = '2025-01-01';
    rows()[6].querySelector('[data-sm-v]').value = 'plain';
    rows()[3].querySelector('[data-sm-x]').click(); // the thing goes
    expect(rows()).toHaveLength(8);
    answers['POST /api/photos/smart-albums'] = { ...SAM, id: 's9', title: 'Trips' };
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(calls.find((c) => c[0] === 'POST')[2]).toEqual({
      title: 'Trips',
      users: [],
      groups: ['family'],
      match: 'any',
      rules: [
        { kind: 'favourite' },
        { kind: 'person', id: 3 },
        { kind: 'place', key: 'Porto, Portugal' },
        { kind: 'camera', key: 'Canon EOS R6' },
        { kind: 'folder', path: '/mnt/user/Photos/Trips' },
        { kind: 'format', key: 'plain' },
        { kind: 'words', q: 'red car' },
        { kind: 'date', from: '2025-01-01', to: '' },
      ],
    });
    expect(ctx.showList).toHaveBeenCalledWith('Trips', expect.any(Function), expect.any(Object));

    answers['POST /api/photos/smart-albums'] = Object.assign(new Error('bad'), { body: { error: 'smart_bad_rule' } });
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(toasts.at(-1)).toEqual(['Every rule needs a value Photos can search by.', 'error']);
    answers['POST /api/photos/smart-albums'] = new Error('Something broke');
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(toasts.at(-1)).toEqual(['Something broke', 'error']);
    const last = rows();
    for (const r of last.slice(1)) r.querySelector('[data-sm-x]').click();
    rows()[0].querySelector('[data-sm-x]').click(); // the last rule stays
    expect(rows()).toHaveLength(1);
    form.querySelector('[data-sa-cancel]').click();
    expect(main.querySelector('[data-sm-form]')).toBeNull();
    main.remove();
  });

  it('a rule whose value left the library keeps it; an empty list says so', () => {
    const box = document.createElement('div');
    box.innerHTML = String(smart.valueHtml('person', CHOICES, { id: 8, label: 'Alex' }));
    const opts = [...box.querySelectorAll('option')].map((o) => [o.value, o.textContent, o.selected]);
    expect(opts).toEqual([
      ['8', 'Alex', true],
      ['3', 'Sam', false],
    ]);
    box.innerHTML = String(smart.valueHtml('folder', CHOICES, {}));
    expect(box.querySelector('option').getAttribute('title')).toBe('/mnt/user/Photos/Trips');
    box.innerHTML = String(smart.valueHtml('person', {}, {}));
    expect(box.textContent).toBe('None in your photos yet');
    box.innerHTML = String(smart.valueHtml('favourite', CHOICES, {}));
    expect(box.textContent).toBe('Each person’s own favourites');
    box.innerHTML = String(smart.ruleHtml({ kind: 'odd' }, CHOICES));
    expect(box.querySelector('[data-sm-kind]').value).toBe('date');
  });
});

describe('a list of photos with a note and a button', () => {
  it('draws the rules under the title and runs the button', async () => {
    document.body.innerHTML = '<div id="photos-window"><div data-pa-view></div></div>';
    const run = vi.fn();
    await app.showList('Sam in 2025', async () => ({ days: [], total: 0, next_offset: null }), {
      note: 'People: Sam',
      tool: { label: 'Change rules and people', run },
      empty: 'Nothing yet',
    });
    const view = document.querySelector('[data-pa-view]');
    expect(view.querySelector('.pa-list-note').textContent).toBe('People: Sam');
    expect(view.textContent).toContain('Nothing yet');
    view.querySelector('[data-pa-tool]').click();
    expect(run).toHaveBeenCalled();
  });
});
