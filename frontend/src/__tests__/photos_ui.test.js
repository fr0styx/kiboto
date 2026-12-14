/** The Photos app's look (photos-ui): the shared title bar, no selected search text on opening, one
 *  asleep notice, People's single way to delete the face model and its wording per role, and the
 *  Photos and Videos desktop icons. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const src = (rel) => readFileSync(resolve(__dirname, '..', rel), 'utf8');

let answers = {};
const calls = [];
const answer = async (method, url, body) => {
  calls.push([method, url, body]);
  const found = answers[`${method} ${url.split('?')[0]}`] ?? answers[url.split('?')[0]];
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
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn((title, msg, ok) => ok()),
  showDangerConfirm: vi.fn((title, msg, ok) => ok()),
}));
vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));

const grid = await import('../components/photos-app/grid.js');
const people = await import('../components/photos-app/people.js');
const app = await import('../components/photos-app/photos-app.js');
const { focusWindow } = await import('../window-focus.js');
const toast = await import('../toast.js');

const flush = () => new Promise((r) => setTimeout(r, 0));
const photo = (n, extra = {}) => ({ path: `/p/${n}.jpg`, name: `${n}.jpg`, file_id: n, thumb: true, ...extra });
const page = (items) => ({ total: items.length, next_offset: null, days: [{ date: '2024-06-01', items }] });

beforeEach(() => {
  answers = {};
  calls.length = 0;
  document.body.innerHTML = '';
});
afterEach(() => {
  delete window.DockManager;
});

describe('the title bar', () => {
  it('is the shared window chrome: the same header, title and dots markup as every app', () => {
    const box = document.createElement('div');
    box.innerHTML = app.windowHtml();
    const win = box.firstElementChild;
    expect(win.classList.contains('os-window')).toBe(true);
    const header = win.firstElementChild;
    expect(header.className).toBe('os-window-header');
    expect(header.querySelector(':scope > .os-window-title #pa-title')).not.toBeNull();
    expect([...header.querySelectorAll('.os-window-controls > .win-btn')].map((b) => b.className)).toEqual([
      'win-btn min-btn',
      'win-btn max-btn',
      'win-btn close-btn',
    ]);
  });

  it('keeps its 40 px however tall the photos below grow, and Photos changes none of it', () => {
    const shared = src('styles/25-mobile-ergonomics.css');
    const rule = shared.match(/\n\.os-window-header \{[^}]*\}/)[0];
    expect(rule).toContain('height: 40px');
    expect(rule).toContain('flex-shrink: 0'); // a flex item shrank to ~20 px under a long timeline
    const own = src('styles/photos-app-lazy.css');
    expect(own).not.toMatch(/os-window-(header|title|controls)|win-btn/);
    // shown and hidden by inline display only: a display: none rule hid the window the dock restored
    expect(own.match(/\.pa-window \{[^}]*\}/)[0]).not.toMatch(/display:/);
    // the window's glass is the one every window has (no solid ID background with !important)
    expect(own).not.toMatch(/#photos-window/);
    expect(own).not.toContain('!important');
  });
});

describe('opening the window', () => {
  it('puts focus on the view shown, never in the search box, so no text is selected', async () => {
    answers['/api/photos/overview'] = { index: true, photos: 1, is_admin: false };
    answers['/api/photos/timeline'] = page([photo(1)]);
    answers['/api/photos/faces'] = { enabled: false };
    const restore = vi.fn();
    window.DockManager = { windows: {}, register: vi.fn(), restore };
    const win = await app.openPhotos();
    const input = win.querySelector('.pa-input');
    input.value = 'beach'; // text left from an earlier search
    focusWindow(win);
    expect(document.activeElement).toBe(win.querySelector('[data-view="timeline"]'));
    expect(document.activeElement).not.toBe(input);
    expect(input.selectionEnd - input.selectionStart).toBe(0);
    // the view picked moves the first stop with it
    await app.setView('people');
    expect(win.querySelectorAll('[data-focus-first]').length).toBe(1);
    expect(win.querySelector('[data-focus-first]').dataset.view).toBe('people');
  });

  it('lists the Library, then the Collections under their heading; each icon is named', () => {
    const box = document.createElement('div');
    box.innerHTML = app.windowHtml();
    const items = [...box.querySelectorAll('.pa-nav-item[data-view]')];
    expect(items.map((b) => b.dataset.view)).toEqual(app.VIEWS);
    expect(items.map((b) => b.querySelector('.pa-nav-label').textContent)).toEqual([
      'Library',
      'Memories',
      'People',
      'Places',
      'Things',
      'Map',
      'Albums',
      'Shared albums',
      'Look-alikes',
      'Folders',
      'Favourites',
    ]);
    expect(box.querySelector('.pa-nav-h').textContent).toBe('Collections');
    expect(box.querySelector('.pa-nav-coll [data-view="timeline"]')).toBeNull(); // the Library is above them
    expect(box.querySelectorAll('.pa-nav-item[data-view] svg.pa-nav-ic').length).toBe(app.VIEWS.length);
    for (const b of items) expect(b.getAttribute('title')).toBe(b.querySelector('.pa-nav-label').textContent);
    expect(box.textContent).not.toContain('Pick a folder');
  });
});

describe('photos on a sleeping drive', () => {
  const draw = async (items) => {
    document.body.innerHTML = app.windowHtml();
    await app.showList('Timeline', async () => page(items));
    return document.querySelector('[data-pa-view]');
  };

  it('says it once over the view when every photo sleeps, with no badge or mark on the tiles', async () => {
    const view = await draw([photo(1, { asleep: true }), photo(2, { asleep: true }), photo(3, { asleep: true })]);
    expect(view.querySelectorAll('.pa-asleep-note').length).toBe(1);
    expect(view.querySelector('.pa-asleep-note').textContent).toMatch(/opening a photo wakes the drive/);
    expect(view.querySelectorAll('.pa-tile').length).toBe(3);
    expect(view.querySelectorAll('.pa-tile-mark').length).toBe(0);
    expect(view.textContent).not.toMatch(/\bAsleep\b/);
    // the small copies are shown as they are: a picture each
    expect(view.querySelectorAll('.pa-tile img').length).toBe(3);
  });

  it('marks only the sleeping ones when some sleep and others do not', async () => {
    const view = await draw([photo(1, { asleep: true }), photo(2), photo(3)]);
    expect(view.querySelector('.pa-asleep-note').textContent).toMatch(
      /Some photos here are on a drive that is asleep; each has a moon/
    );
    const marked = [...view.querySelectorAll('.pa-tile')].filter((t) => t.querySelector('.pa-tile-mark'));
    expect(marked.map((t) => t.dataset.i)).toEqual(['0']);
  });

  it('says nothing when no drive sleeps; a photo with no small copy gets the plain placeholder', async () => {
    const view = await draw([photo(1), photo(2, { asleep: true, thumb: false, file_id: null })]);
    expect(view.querySelector('.pa-asleep-note')).not.toBeNull(); // one of two sleeps
    const view2 = await draw([photo(1), photo(2)]);
    expect(view2.querySelector('.pa-asleep-note')).toBeNull();
    const plain = String(grid.tileHtml(photo(5, { asleep: true, thumb: false, file_id: null }), 0));
    expect(plain).toContain('is-plain');
    expect(plain).toContain('pa-tile-ph');
    expect(plain).not.toContain('<img');
  });

  it('gives an empty list the empty state other lists have', async () => {
    const view = await draw([]);
    expect(view.querySelector('.empty-state .empty-state-body').textContent).toMatch(/No photos here/);
  });
});

describe('People', () => {
  const fetch = { state: 'ready', download_bytes: 1, sources: [] };
  const render = async (admin, st) => {
    answers['/api/photos/faces'] = st;
    answers['/api/photos/people'] = { people: [] };
    answers['POST /api/photos/faces/forget'] = {};
    const main = document.createElement('div');
    await people.renderPeople({ main, overview: { is_admin: admin, can_name: true }, showList: vi.fn() });
    return main;
  };

  it('tells an administrator to use the switch below, and others to ask an administrator', async () => {
    const off = { enabled: false, model: '', fetch };
    expect(people.stateText(off, true)).not.toMatch(/administrator/i);
    expect(people.stateText(off, false)).toMatch(/An administrator can turn it on/);
    const noModel = { enabled: true, model: '', fetch };
    expect(people.stateText(noModel, true)).not.toMatch(/administrator/i);
    expect(people.stateText(noModel, false)).toMatch(/administrator/);
    const admin = await render(true, off);
    expect(admin.querySelector('[role="status"]').textContent).toMatch(/You can turn it on below/);
    const sw = admin.querySelector('[data-faces-on]');
    expect(sw.getAttribute('role')).toBe('switch');
    expect(sw.closest('label').classList.contains('kb-toggle')).toBe(true);
    const member = await render(false, off);
    expect(member.textContent).toMatch(/An administrator can turn it on/);
    expect(member.querySelector('details')).toBeNull();
  });

  it('has one way to delete the face model; Forget keeps it, and both ask first', async () => {
    const main = await render(true, { enabled: true, model: 'm', fetch });
    expect(main.querySelectorAll('[data-fm-delete]').length).toBe(1);
    expect(main.querySelector('[data-fm-forget-model]')).toBeNull();
    expect(main.querySelector('[data-faces-forget]').classList.contains('is-danger')).toBe(true);
    expect(main.querySelector('[data-fm-delete]').classList.contains('is-danger')).toBe(true);
    toast.showDangerConfirm.mockClear();
    main.querySelector('[data-faces-forget]').click();
    await flush();
    expect(toast.showDangerConfirm).toHaveBeenCalledTimes(1);
    expect(toast.showDangerConfirm.mock.calls[0][1]).toMatch(/face model/);
    expect(calls.find((c) => c[1] === '/api/photos/faces/forget')[2]).toEqual({ delete_model: false });
    main.querySelector('[data-fm-delete]').click();
    await flush();
    expect(toast.showDangerConfirm).toHaveBeenCalledTimes(2);
    expect(calls.some((c) => c[0] === 'DELETE' && c[1] === '/api/photos/faces/model')).toBe(true);
  });
});

describe('the Photos and Videos desktop icons', () => {
  const markup = src('../index.html');
  const iconOf = (id) => markup.match(new RegExp(`<div[^>]*id="${id}"[^>]*>`))?.[0] || '';

  it('are on the desktop with their apps’ own icons, opening the app', async () => {
    expect(iconOf('photos-desktop-icon')).toContain('data-action="open-app"');
    expect(iconOf('photos-desktop-icon')).toContain('data-app="photos"');
    expect(iconOf('videos-desktop-icon')).toContain('data-app="videos"');
    const block = (id) => markup.slice(markup.indexOf(`id="${id}"`), markup.indexOf(`id="${id}"`) + 600);
    expect(block('photos-desktop-icon')).toContain('<use href="#i-camera"/>');
    expect(block('videos-desktop-icon')).toContain('<use href="#i-video"/>');
    const { KNOWN_APPS } = await import('../components/dock/apps.js');
    const launch = vi.spyOn(KNOWN_APPS.photos, 'launch').mockImplementation(() => {});
    const { installDomActions } = await import('../dom-actions.js');
    installDomActions();
    document.body.innerHTML = '<div id="photos-desktop-icon" data-action="open-app" data-app="photos"></div>';
    document.getElementById('photos-desktop-icon').click();
    expect(launch).toHaveBeenCalledTimes(1);
    launch.mockRestore();
  });

  it('show for the roles that may open the apps, as the servers allow', async () => {
    const { canOpen, hideUnusable } = await import('../route-access.js');
    expect(iconOf('photos-desktop-icon')).toContain('data-route="photos"');
    expect(iconOf('videos-desktop-icon')).toContain('data-route="videos"');
    for (const scopes of [
      ['*'],
      ['shares:read'],
      ['shares:read', 'shares:user_write'],
      ['system:view'],
      ['storage:read'],
    ]) {
      expect(canOpen('photos', { scopes })).toBe(true);
      expect(canOpen('videos', { scopes })).toBe(true);
    }
    expect(canOpen('photos', { scopes: ['containers:read'] })).toBe(false);
    document.body.innerHTML = `<div id="desktop-icons-container">
      <div id="photos-desktop-icon" data-route="photos"></div><div id="videos-desktop-icon" data-route="videos"></div></div>`;
    hideUnusable(document, { scopes: ['containers:read'] });
    expect(document.getElementById('photos-desktop-icon').hidden).toBe(true);
    hideUnusable(document, { scopes: ['shares:read'] });
    expect(document.getElementById('photos-desktop-icon').hidden).toBe(false);
    expect(document.getElementById('videos-desktop-icon').hidden).toBe(false);
  });

  it('join a desktop someone already arranged in free spots, moving none of their icons', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    const old = ['management-desktop-icon', 'vm-desktop-icon', 'fm-desktop-icon', 'rb-desktop-icon'];
    const ids = [...old, 'photos-desktop-icon', 'videos-desktop-icon'];
    document.body.innerHTML = `<div id="desktop-icons-container">${ids.map((id) => `<div class="chassis-hero-box" id="${id}"><span class="icon-text">${id}</span></div>`).join('')}</div>`;
    // this person put Settings where the new icons would start
    const saved = {
      'management-desktop-icon': { left: 164, top: 77 },
      'vm-desktop-icon': { left: 24, top: 413 },
      'fm-desktop-icon': { left: 304, top: 189 },
      'rb-desktop-icon': { left: 164, top: 189 },
    };
    const { stampGrid } = await import('../components/dock/icon-grid.js');
    localStorage.setItem('kiboto_desktop_icon_positions_v3', JSON.stringify(stampGrid({ ...saved })));
    Object.defineProperty(window, 'innerHeight', { value: 1000, configurable: true });
    Object.defineProperty(window, 'innerWidth', { value: 1600, configurable: true });
    initDraggableDesktopIcons();
    const pos = (id) => [document.getElementById(id).style.left, document.getElementById(id).style.top].join(',');
    for (const id of old) expect(pos(id)).toBe(`${saved[id].left}px,${saved[id].top}px`);
    expect(new Set(ids.map(pos)).size).toBe(ids.length);
    const kept = JSON.parse(localStorage.getItem('kiboto_desktop_icon_positions_v3'));
    expect(kept['photos-desktop-icon']).toBeTruthy(); // their spots are kept with the layout
    expect(kept['videos-desktop-icon']).toBeTruthy();
    for (const id of old) expect(kept[id]).toEqual(saved[id]);
  });

  it('start a second column on a desktop nobody arranged yet', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    const ids = ['management-desktop-icon', 'fm-desktop-icon', 'photos-desktop-icon', 'videos-desktop-icon'];
    document.body.innerHTML = `<div id="desktop-icons-container">${ids.map((id) => `<div class="chassis-hero-box" id="${id}"></div>`).join('')}</div>`;
    localStorage.removeItem('kiboto_desktop_icon_positions_v3');
    Object.defineProperty(window, 'innerHeight', { value: 1000, configurable: true });
    Object.defineProperty(window, 'innerWidth', { value: 1600, configurable: true });
    initDraggableDesktopIcons();
    const pos = (id) => [document.getElementById(id).style.left, document.getElementById(id).style.top].join(',');
    expect(pos('photos-desktop-icon')).toBe('180px,77px');
    expect(pos('videos-desktop-icon')).toBe('180px,189px');
  });
});

describe('the phone tabs', () => {
  it('never change size with the view shown, are 44 px or taller, and the view scrolls by itself', () => {
    const css = src('styles/photos-app-lazy.css');
    const active = css.match(/\.pa-nav-item\.is-active \{[^}]*\}/)[0];
    expect(active).not.toMatch(/font-weight|padding|border-width|font-size/); // same width and height as the others
    const tab = css.match(/\n\.pa-tab \{[^}]*\}/)[0];
    expect(Number(tab.match(/min-height: (\d+)px/)[1])).toBeGreaterThanOrEqual(44);
    expect(css.match(/\.pa-tab\.is-active \{[^}]*\}/)[0]).not.toMatch(/font-weight|padding|border|font-size|height/);
    expect(css.match(/\n\.pa-tabs \{[^}]*\}/)[0]).toContain('env(safe-area-inset-bottom'); // clear of the home bar
    const phone = css.slice(css.indexOf('@media (max-width: 768px)'));
    expect(phone.match(/\.pa-nav-item, \.pa-input, \.pa-sel-act, \.pa-sel-btn \{ min-height: 44px; \}/)).not.toBeNull();
    expect(css.match(/\.pa-main \{[^}]*\}/)[0]).toContain('min-height: 0'); // the view scrolls, not the window
    expect(css.match(/\.pa-view \{[^}]*\}/)[0]).toMatch(/overflow-y: auto;.*overscroll-behavior: contain/);
  });

  it('the Library as the PhotosPhone board: a big title, the grid edge to edge, Years · Months · Days floating above the tabs', () => {
    const css = src('styles/photos-app-lazy.css');
    expect(css).toMatch(/\.pa-tools-title, \.pa-tools-gear \{ display: none; \}/); // a wide window keeps its sidebar's names
    expect(css.match(/\.pa-is-tabs \.pa-tools-title \{[^}]*\}/)[0]).toContain('font-size: var(--kb-fs-display)');
    expect(css).toMatch(/body\.phone-shell \.pa-is-tabs \.pa-tools-gear \{ display: inline-flex; \}/);
    const pill = css.match(/\.pa-is-tabs \.pa-zoom \{[^}]*\}/)[0];
    expect(pill).toMatch(/position: absolute;.*bottom: 12px;.*border-radius: 999px;/);
    expect(css.match(/\.pa-is-tabs \.pa-zoom-btn \{[^}]*\}/)[0]).toContain('min-height: 44px');
    expect(css).toMatch(/\.pa-is-tabs \.pa-main:has\(\.pa-selbar:not\(\[hidden\]\)\) \.pa-zoom \{ display: none; \}/);
    expect(css).toMatch(/\.pa-is-tabs \.pa-view:has\(> \.pa-vt\) \{ padding-left: 0; padding-right: 0; \}/);
    expect(css).not.toContain('!important');
  });

  it('a new view starts at its own top without scrolling the window or the page', async () => {
    answers['/api/photos/overview'] = { index: true, photos: 1 };
    answers['/api/photos/timeline'] = page([photo(1)]);
    answers['/api/photos/albums'] = { places: [], things: [] };
    answers['/api/photos/faces'] = { enabled: false };
    window.DockManager = { windows: {}, register: vi.fn(), restore: vi.fn() };
    const win = await app.openPhotos();
    const view = win.querySelector('[data-pa-view]');
    view.scrollTop = 300;
    if (!Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = () => {};
    const into = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {});
    await app.setView('places');
    expect(view.scrollTop).toBe(0);
    expect(win.scrollTop).toBe(0);
    expect(into).not.toHaveBeenCalled();
    into.mockRestore();
  });
});
