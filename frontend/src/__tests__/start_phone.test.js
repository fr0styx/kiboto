// The phone's All apps tab (the Start menu on a phone): the Apps tab is All apps for everyone, with
// the entries Start shows that person,
// Pinned on top, A–Z by letter (per language, Chinese by pinyin) or in groups, a search field, a ⋯
// menu beside every row and a long press for the same menu, a letter picker, compact mode for guests,
// children and administrators; a tablet held upright gets the desktop panel as a bottom sheet; axe finds nothing.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import axe from 'axe-core';

const replies = {};
vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async (url) => {
      const r = replies[url];
      if (r instanceof Error) throw r;
      return typeof r === 'function' ? r() : r;
    }),
    post: vi.fn(async () => ({ ok: true })),
    put: vi.fn(async () => ({})),
  };
  return { api, default: api, apiFetch: vi.fn(), setSessionUserProvider: vi.fn() };
});
const menus = [];
vi.mock('../components/app-menu.js', () => ({
  openAppMenu: vi.fn((anchor, opts) => menus.push({ anchor, ...opts })),
  closeAppMenu: vi.fn(),
  desktopMenus: () => false,
}));
const undo = [];
vi.mock('../toast.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  showActionToast: vi.fn((msg, action, fn) => undo.push({ msg, action, fn })),
}));
// the phone shell's status box (loaded when the shell starts): nothing left loading after a test
vi.mock('../components/management/overview.js', () => ({ statusHtml: () => '', statusSentence: () => '' }));
const vmManager = { initVmManager: vi.fn(), openVmConsole: vi.fn() };
vi.mock('../components/vm-manager.js', () => vmManager);

const { APPS, APP_GROUPS } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');
const { setLanguage } = await import('../i18n.js');
const { api } = await import('../api.js');
const phone = await import('../components/start/start-phone.js');
const src = await import('../components/start/start-sources.js');
const { PINS_STORE, VIEW_STORE, HIDDEN_STORE } = await import('../components/start/start-model.js');
const shell = await import('../components/phone-shell.js');
const panel = await import('../components/start/start-panel.js');

// an adult with every right: every administrator role, guests and children get the compact view
const OWNER = { id: 'u1', role_id: 'share_user', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };
const MEMBER = {
  id: 'u3',
  role_id: 'share_user',
  display_name: 'Sam',
  scopes: ['shares:read', 'shares:user_write', 'system:view'],
  ai: { chat: false },
};
const GUEST = { id: 'u2', role_id: 'guest', username: 'visitor', scopes: ['shares:read'], ai: { chat: false } };
const app = (name, over = {}) => ({
  name,
  stack: '',
  logo: `/api/apps/${name}/logo?v=1`,
  category: 'Media',
  tags: ['films'],
  state: 'running',
  url: 'http://[HOST]:8096',
  public_url: '',
  level: 'open',
  can: ['open'],
  in_start: true,
  ask: [],
  ...over,
});

let user = OWNER;
let opened = [];
let toasts = [];
const ctx = () => ({
  button: null,
  apps: APPS,
  groups: APP_GROUPS,
  user: () => user,
  canOpen,
  hasScope,
  advancedOn: () => true,
  hasLcd: () => false,
  open: (id) => opened.push(id),
  pinDock: vi.fn(),
  isDockPinned: () => false,
  canPinDock: () => false,
  addToDesktop: vi.fn(),
  toast: (msg, kind) => toasts.push([msg, kind]),
});
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const row = (k, root = '.phone-all-home') => $(`${root} .phone-all-open[data-key="${k}"]`);
const more = (k, root = '.phone-all-home') => $(`${root} .phone-all-more[data-more="${k}"]`);
const settle = () => new Promise((r) => setTimeout(r, 0));
const type = (text) => {
  const input = $('#phone-all-q');
  input.value = text;
  input.dispatchEvent(new Event('input', { bubbles: true }));
};
const lastMenu = () => menus[menus.length - 1];
const item = (label) => lastMenu().items.find((i) => i.label === label);
async function show() {
  expect(phone.showPhoneApps($('#phone-launcher'), ctx())).toBe(true);
  await vi.waitFor(() => expect(api.get).toHaveBeenCalled());
  await settle();
  await settle();
}
const pointer = (el, type, init = {}) => {
  const e = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: 10, clientY: 10, ...init });
  Object.defineProperty(e, 'pointerType', { value: init.pointerType || 'touch' });
  el.dispatchEvent(e);
};

let media = () => false;
window.matchMedia = (q) => ({ matches: media(q), media: q, addEventListener() {}, removeEventListener() {} });
src.setWaitForTests(async () => {});

beforeEach(() => {
  phone.resetPhoneApps();
  src.resetSources();
  localStorage.clear();
  for (const k of Object.keys(replies)) delete replies[k];
  replies['/api/apps/mine'] = { apps: [] };
  replies['/api/vms?launcher=1'] = [];
  api.get.mockClear();
  api.put.mockClear();
  vmManager.openVmConsole.mockClear();
  document.documentElement.className = '';
  document.body.className = 'phone-shell';
  document.body.innerHTML = '<div id="phone-launcher" class="phone-launcher" data-view="all"></div>';
  user = OWNER;
  opened = [];
  toasts = [];
  menus.length = 0;
  undo.length = 0;
  media = () => false;
});
afterEach(async () => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  await setLanguage('en');
});

describe('letters per language', () => {
  it('files a name under its first letter without accents, digits and other scripts under #', () => {
    expect(phone.letterOf('Äpfel', 'de')).toBe('A');
    expect(phone.letterOf('écran', 'fr')).toBe('E');
    expect(phone.letterOf('ownCloud', 'en')).toBe('O');
    expect(phone.letterOf('Øresund', 'en')).toBe('O');
    expect(phone.letterOf('ßtore', 'de')).toBe('S');
    expect(phone.letterOf('1Backup', 'en')).toBe('#');
    expect(phone.letterOf('  (beta) Plex', 'en')).toBe('B');
    expect(phone.letterOf('Ωmega', 'en')).toBe('#');
    expect(phone.letterOf('', 'en')).toBe('#');
    expect(phone.letters('en')).toEqual(['#', ...'ABCDEFGHIJKLMNOPQRSTUVWXYZ']);
  });

  it('a language with letters of its own: Spanish Ñ after N, Swedish Å Ä Ö after Z', () => {
    expect(phone.letterOf('Ñandú', 'es')).toBe('Ñ');
    expect(phone.letterOf('Nube', 'es')).toBe('N');
    expect(phone.letters('es').slice(14, 17)).toEqual(['N', 'Ñ', 'O']);
    expect(phone.letterOf('Ñandú', 'en')).toBe('N');
    expect(phone.letterOf('Äpple', 'sv')).toBe('Ä');
    expect(phone.letters('sv').slice(-3)).toEqual(['Å', 'Ä', 'Ö']);
  });

  it('Chinese by the pinyin initial, beside Latin names of the same letter', () => {
    const want = {
      设置: 'S',
      文件: 'W',
      照片: 'Z',
      备份: 'B',
      音乐: 'Y',
      终端: 'Z',
      存储: 'C',
      下载: 'X',
      日志: 'R',
      网络: 'W',
      阿里: 'A',
    };
    for (const [name, letter] of Object.entries(want)) expect(phone.letterOf(name, 'zh'), name).toBe(letter);
    expect(phone.letterOf('设置', 'en')).toBe('#'); // no readings outside Chinese
    const groups = phone.byLetter(
      ['Docker', '打印', '设置', 'Samba', '文件', '1Panel'].map((name) => ({ name })),
      'zh'
    );
    expect(groups.map(([l, list]) => [l, list.map((i) => i.name)])).toEqual([
      ['#', ['1Panel']],
      ['D', ['打印', 'Docker']],
      ['S', ['设置', 'Samba']],
      ['W', ['文件']],
    ]);
  });
});

describe('before the account is known', () => {
  it('openPhoneApps draws nothing', async () => {
    const { openPhoneApps } = await import('../components/start/start-button.js');
    KibotoEventBus.emit('session:user', null);
    expect(await openPhoneApps(/** @type {any} */ ($('#phone-launcher')))).toBe(false);
    expect($('.phone-all')).toBeNull();
  });
});

describe('the All apps search', () => {
  it('promises apps only, since it searches the app list (not settings or files)', async () => {
    await show();
    expect($('#phone-all-q').placeholder).toBe('Search apps');
    expect($('label[for="phone-all-q"]').textContent).toBe('Search apps');
  });
});

describe('the tab bar', () => {
  it('German fits: Settings is "System" on its tab, the registry gives the short name', async () => {
    await setLanguage('de');
    document.body.innerHTML = shell.tabsHtml();
    expect($('[data-phone-tab="settings"]').textContent.trim()).toBe('System');
    expect(APPS.find((a) => a.id === 'management')?.shortTitle?.()).toBe('System');
    expect(APPS.find((a) => a.id === 'management')?.title()).toBe('Einstellungen');
  });

  it('All apps replaces the Apps tab and is shown to a guest', () => {
    document.body.innerHTML = '';
    shell.enablePhoneShell(true);
    try {
      expect($$('[data-phone-tab]').map((b) => b.dataset.phoneTab)).toEqual([
        'home',
        'files',
        'all',
        'kib',
        'settings',
      ]);
      expect($('[data-phone-tab="all"]').textContent.trim()).toBe('Apps');
      KibotoEventBus.emit('session:user', GUEST);
      expect($('[data-phone-tab="all"]').hidden).toBe(false);
      expect(shell.tabForPage(Object.assign(document.createElement('div'), { id: 'containers-manager-window' }))).toBe(
        'all'
      );
    } finally {
      shell.enablePhoneShell(false);
      KibotoEventBus.emit('session:user', null);
    }
  });

  it('keeps Settings open while a phone tab change awaits discard confirmation', async () => {
    document.body.innerHTML = '<div id="management-window"><button id="management-close"></button></div>';
    const guard = await import('../components/management/dirty-guard.js');
    const pending = vi.spyOn(guard, 'guardDirtyNavigation').mockReturnValue(false);
    const close = vi.fn();
    $('#management-close').addEventListener('click', close);
    shell.enablePhoneShell(true);
    try {
      $('[data-phone-tab="home"]').click();
      expect(close).not.toHaveBeenCalled();
      expect($('#management-window').style.display).not.toBe('none');
      pending.mock.calls[0][0]();
      expect(close).toHaveBeenCalledOnce();
    } finally {
      pending.mockRestore();
      shell.enablePhoneShell(false);
    }
  });

  it('tapping All apps shows the list in the launcher and marks the tab', async () => {
    document.body.innerHTML = '';
    KibotoEventBus.emit('session:user', MEMBER);
    user = MEMBER;
    shell.enablePhoneShell(true);
    try {
      const tab = $('[data-phone-tab="all"]');
      tab.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
      tab.click();
      await vi.waitFor(() => expect($('#phone-launcher').dataset.view).toBe('all'), { timeout: 4000 });
      expect($('#phone-launcher .phone-all')).not.toBeNull();
      await vi.waitFor(() => expect(tab.classList.contains('is-current')).toBe(true));
      $('[data-phone-tab="home"]').click();
      expect($('#phone-launcher').dataset.view).toBe('home');
    } finally {
      shell.enablePhoneShell(false);
      KibotoEventBus.emit('session:user', null);
    }
  });
});

describe('entries per person', () => {
  it('an adult with every right: Pinned on top, App Center as one entry, A–Z by letter, a ⋯ beside every row', async () => {
    await show();
    const page = $('.phone-all');
    expect(page.getAttribute('aria-labelledby')).toBe('phone-all-h');
    expect($('#phone-all-h').textContent).toBe('All apps');
    expect(document.activeElement?.id).not.toBe('phone-all-q'); // the keyboard does not cover the list
    expect($('[data-phone-apps-filter="pinned"]')).not.toBeNull();
    expect($('.phone-all-home [data-nav="pinned"]')).toBeNull(); // Home already shows Pinned; Apps defaults to A–Z
    $('[data-phone-apps-filter="pinned"]').click();
    expect($('.phone-all-home .phone-all-h3').textContent.trim()).toBe('Pinned');
    const pinned = $$('.phone-all-home ul')[0];
    expect(Array.from(pinned.querySelectorAll('.phone-all-open'), (b) => b.dataset.key)).toEqual([
      'fm',
      'photos',
      'notes',
      'docs',
      'papers',
      'calendar',
      'contacts',
      'sync',
      'videos',
      'management',
    ]);
    $('[data-phone-apps-filter="all"]').click();
    expect($('[data-phone-apps-seg="discover"]')).not.toBeNull();
    expect(row('containers')).toBeNull();
    const letters = $$('.phone-all-lbtn').map((b) => b.dataset.letter);
    expect(letters).toEqual([...letters].sort());
    expect(letters).toContain('A');
    for (const r of $$('.phone-all-row')) {
      const btns = r.querySelectorAll(':scope > button');
      expect(btns.length).toBe(2); // the ⋯ is beside the row, not inside it
      expect(btns[1].getAttribute('aria-label')).toMatch(/^More for /);
    }
    expect($('.phone-all-view').getAttribute('aria-pressed')).toBe('false');
  });

  it('a family member sees no App Center; a guest gets one short list without sections', async () => {
    user = MEMBER;
    await show();
    expect(row('containers')).toBeNull();
    expect(row('fm')).not.toBeNull();
    phone.resetPhoneApps();
    document.body.innerHTML = '<div id="phone-launcher" class="phone-launcher" data-view="all"></div>';
    user = GUEST;
    await show();
    expect($('.phone-all').classList.contains('phone-all-compact')).toBe(true);
    expect($('.phone-all-view')).toBeNull();
    expect($('.phone-all-lbtn')).toBeNull();
    expect($$('.phone-all-home .phone-all-h3').length).toBe(0);
    const names = $$('.phone-all-home .phone-all-open').map((b) => b.textContent.trim());
    expect(names.length).toBeLessThanOrEqual(12);
    expect(names).toEqual([...names].sort((a, b) => a.localeCompare(b)));
    expect(row('containers')).toBeNull();
  });

  it('household apps with their state as a shape and a word, and machines that open their console', async () => {
    replies['/api/apps/mine'] = {
      apps: [app('jellyfin'), app('paperless', { state: 'exited', can: ['open', 'restart'] })],
    };
    replies['/api/vms?launcher=1'] = [{ id: 'vm1', name: 'Den PC', state: 'running', console: true }];
    await show();
    const jf = row('docker:jellyfin');
    expect(jf.querySelector('.kb-start-state[data-shape="run"]').textContent).toContain('Running');
    expect(jf.getAttribute('aria-label')).toContain('opens in a new tab');
    expect(row('docker:paperless').querySelector('[data-shape="stop"]')).not.toBeNull();
    const win = vi.spyOn(window, 'open').mockReturnValue(null);
    jf.click();
    expect(win).toHaveBeenCalledWith(expect.stringContaining(':8096'), '_blank', 'noopener,noreferrer');
    more('docker:paperless').click();
    expect(lastMenu().items[0].label).toBe('Start and open');
    expect(row('vm:vm1').querySelector('.kb-start-chip').textContent).toBe('VM');
    row('vm:vm1').click();
    await vi.waitFor(() => expect(vmManager.openVmConsole).toHaveBeenCalledWith('vm1', 'Den PC', 'gui'));
  });

  it('keeps the LXC type next to a pinned name and finds containers by type on a phone', async () => {
    localStorage.setItem(PINS_STORE, JSON.stringify(['lxc:builder']));
    replies['/api/containers'] = { here: true, on: true, containers: [{ name: 'builder', state: 'running' }] };
    await show();
    const entries = $$('.phone-all-home .phone-all-open[data-key="lxc:builder"]');
    expect(entries.length).toBe(1);
    $('[data-phone-apps-filter="pinned"]').click();
    expect($$('.phone-all-home .phone-all-open[data-key="lxc:builder"]').length).toBe(1);
    $('[data-phone-apps-filter="all"]').click();
    for (const entry of entries) {
      expect(entry.querySelector('.kb-start-name + .kb-start-chip').textContent).toBe('Light machine');
      expect(entry.getAttribute('aria-label')).toBe('builder, Linux container (LXC), Running');
    }
    type('lxc');
    await vi.waitFor(() =>
      expect(
        $$('.phone-all-open')
          .find((b) => b.dataset.key === 'lxc:builder' && !b.closest('.phone-all-home'))
          ?.querySelector('.kb-start-chip')?.textContent
      ).toBe('Light machine')
    );
  });

  it('a household app has the Docker app chip after its name in Pinned, A–Z and search; Kiboto’s own apps none', async () => {
    const key = 'docker:a-very-long-media-server-name';
    localStorage.setItem(PINS_STORE, JSON.stringify(['fm', key, 'management']));
    replies['/api/apps/mine'] = { apps: [app('a-very-long-media-server-name')] };
    await show();
    const rows = $$(`.phone-all-home .phone-all-open[data-key="${key}"]`);
    expect(rows.length).toBe(1); // A–Z list (Pinned is under the Pinned filter chip)
    for (const r of rows) {
      const nl = r.querySelector('.phone-all-text > .kb-start-nl');
      expect(nl.children[0].className).toBe('kb-start-name');
      expect(nl.children[1].className).toBe('kb-start-chip');
      expect(nl.children[1].textContent).toBe('Docker app');
      expect(r.getAttribute('aria-label')).toBe(
        'a-very-long-media-server-name, Docker app, Running, opens in a new tab'
      );
      // the ⋯ button stays beside the row, not inside it
      expect(r.nextElementSibling.classList.contains('phone-all-more')).toBe(true);
      expect(r.querySelector('.phone-all-more')).toBeNull();
    }
    expect(row('fm').querySelector('.kb-start-chip')).toBeNull();
    expect(row('management').querySelector('.kb-start-chip')).toBeNull();
    type('media');
    const found = () => $$('.phone-all-open').find((b) => b.dataset.key === key && !b.closest('.phone-all-home'));
    await vi.waitFor(() => expect(found()).toBeTruthy());
    expect(found().querySelector('.kb-start-chip').textContent).toBe('Docker app');
  });

  it("opens a Kiboto app through Start's own way in", async () => {
    await show();
    row('fm').click();
    expect(opened).toEqual(['fm']);
  });
});

describe('the ⋯ menu', () => {
  it('Open and Pin for a Kiboto app; an unpin can be undone', async () => {
    await show();
    more('backup').click();
    expect(lastMenu().title).toBe(row('backup').textContent.trim());
    expect(lastMenu().items.map((i) => i.label)).toEqual(['Open', 'Pin to Start']);
    item('Pin to Start').onClick();
    expect(JSON.parse(localStorage.getItem(PINS_STORE))).toContain('backup');
    $('[data-phone-apps-filter="pinned"]').click();
    expect(row('backup', '.phone-all-home [data-nav="pinned"]')).not.toBeNull();
    $('[data-phone-apps-filter="all"]').click();
    more('backup').click();
    item('Unpin from Start').onClick();
    expect(JSON.parse(localStorage.getItem(PINS_STORE))).not.toContain('backup');
    expect(undo[0].action).toBe('Undo');
    undo[0].fn();
    expect(JSON.parse(localStorage.getItem(PINS_STORE))).toContain('backup');
    more('fm').click();
    item('Open').onClick();
    expect(opened).toEqual(['fm']);
  });

  it("a household app: Hide from my Start; an administrator also shows it in everyone's Start", async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin'), app('immich', { in_start: false })] };
    await show();
    $('[data-phone-apps-filter="pinned"]').click();
    more('docker:jellyfin').click();
    expect(lastMenu().items.map((i) => i.label)).toEqual([
      'Open',
      'Unpin from Start', // an app shared with the person fills Pinned's first row
      'Hide from my Start',
      'Hide from everyone’s Start',
      'Move to group…',
      'Move up', // its row in Pinned (stage 6a)
      'Move down',
      'Move to top',
    ]);
    item('Hide from my Start').onClick();
    expect(JSON.parse(localStorage.getItem(HIDDEN_STORE))).toEqual(['docker:jellyfin']);
    expect(row('docker:jellyfin')).toBeNull(); // not listed; search still finds it
    expect($('.phone-all-home').textContent).toContain('hidden from Start');
    type('immich');
    more('docker:immich', '.phone-all-results').click();
    item('Show in everyone’s Start').onClick();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/docker/apps/immich/start', { show: true }));
  });

  it("a family member gets no everyone's-Start item", async () => {
    user = MEMBER;
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    await show();
    more('docker:jellyfin').click();
    expect(lastMenu().items.map((i) => i.label)).not.toContain('Hide from everyone’s Start');
  });

  it('a long press opens the same menu and the tap that ends it opens nothing; a move cancels it', async () => {
    await show();
    vi.useFakeTimers();
    const r = row('photos');
    pointer(r, 'pointerdown');
    vi.advanceTimersByTime(520);
    expect(menus.length).toBe(1);
    expect(lastMenu().anchor).toBe(more('photos'));
    pointer(r, 'pointerup');
    r.click();
    expect(opened).toEqual([]);
    pointer(r, 'pointerdown');
    pointer(r, 'pointermove', { clientX: 40, clientY: 10 });
    vi.advanceTimersByTime(600);
    expect(menus.length).toBe(1);
    pointer(r, 'pointerdown', { pointerType: 'mouse' });
    vi.advanceTimersByTime(600);
    expect(menus.length).toBe(1); // a mouse has its right click
    r.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    expect(menus.length).toBe(2);
    r.click();
    expect(opened).toEqual(['photos']); // a right click leaves the next click alone
  });

  it('a scroll event from a scroll that already ended keeps the press; scrolling the list cancels it', async () => {
    await show();
    vi.useFakeTimers();
    const r = row('photos');
    const list = /** @type {HTMLElement} */ (r.closest('.phone-all').parentElement);
    pointer(r, 'pointerdown');
    list.dispatchEvent(new Event('scroll')); // a letter jump's event, a frame late: nothing moved
    vi.advanceTimersByTime(520);
    expect(menus.length).toBe(1);
    pointer(r, 'pointerup');
    pointer(r, 'pointerdown', { pointerType: 'mouse' }); // a new touch, so the next press counts
    pointer(r, 'pointerdown');
    list.scrollTop = 120;
    list.dispatchEvent(new Event('scroll'));
    vi.advanceTimersByTime(600);
    expect(menus.length).toBe(1);
  });

  it("Android's own long press (contextmenu) comes first: one menu, and the lift opens nothing", async () => {
    await show();
    vi.useFakeTimers();
    const r = row('videos');
    pointer(r, 'pointerdown');
    r.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    vi.advanceTimersByTime(600);
    expect(menus.length).toBe(1);
    r.click();
    expect(opened).toEqual([]);
    pointer(r, 'pointerdown', { pointerType: 'mouse' }); // the next touch is a new one
    r.click();
    expect(opened).toEqual(['videos']);
  });
});

describe('groups, search and the letter picker', () => {
  it('Groups is the same stored choice as on the desktop', async () => {
    await show();
    $('.phone-all-view').click();
    expect(localStorage.getItem(VIEW_STORE)).toBe('groups');
    expect($('.phone-all-view').getAttribute('aria-pressed')).toBe('true');
    expect(document.activeElement).toBe($('.phone-all-view'));
    const heads = $$('.phone-all-home .phone-all-h3').map((h) => h.textContent.trim());
    expect(heads).toContain('Files & media');
    expect(heads).toContain('System');
    expect($('.phone-all-lbtn')).toBeNull();
  });

  it('search lists matching entries with their ⋯, Enter opens the first, and says when none match', async () => {
    await show();
    type('file expl');
    expect($('.phone-all-home').hidden).toBe(true);
    expect(row('fm', '.phone-all-results')).not.toBeNull();
    expect(more('fm', '.phone-all-results')).not.toBeNull();
    $('#phone-all-q').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    expect(opened).toEqual(['fm']);
    type('zzzqqq');
    expect($('.phone-all-results').textContent).toContain('No apps match');
    type('');
    expect($('.phone-all-home').hidden).toBe(false);
    expect($('.phone-all-results').hidden).toBe(true);
  });

  it('a letter heading opens a grid of the letters present; one moves focus to its first app', async () => {
    await show();
    const heads = $$('.phone-all-lbtn');
    const first = heads[0];
    first.click();
    const dlg = $('.phone-all-picker');
    expect(dlg.getAttribute('role')).toBe('dialog');
    expect(dlg.getAttribute('aria-modal')).toBe('true');
    const picks = $$('.phone-all-pick').map((b) => b.dataset.go);
    expect(picks).toEqual(heads.map((h) => h.dataset.letter));
    expect(document.activeElement?.dataset.go).toBe(first.dataset.letter);
    const last = heads[heads.length - 1].dataset.letter;
    $(`.phone-all-pick[data-go="${last}"]`).click();
    expect($('.phone-all-picker')).toBeNull();
    const target = heads[heads.length - 1].closest('h3').nextElementSibling.querySelector('.phone-all-open');
    expect(document.activeElement).toBe(target);
    first.click();
    $('.phone-all-picker').dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
    );
    expect($('.phone-all-picker')).toBeNull();
    expect(document.activeElement).toBe(first);
  });

  it('a list that arrives while a finger is down waits until it lifts', async () => {
    let release;
    replies['/api/apps/mine'] = () => new Promise((r) => (release = r));
    phone.showPhoneApps($('#phone-launcher'), ctx());
    pointer(row('fm'), 'pointerdown', { pointerType: 'mouse' });
    release({ apps: [app('jellyfin')] });
    await settle();
    await settle();
    expect(row('docker:jellyfin')).toBeNull();
    pointer(row('fm'), 'pointerup', { pointerType: 'mouse' });
    expect(row('docker:jellyfin')).not.toBeNull();
  });

  it('another person signing in gets their own list', async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    await show();
    expect(row('docker:jellyfin')).not.toBeNull();
    user = MEMBER;
    replies['/api/apps/mine'] = { apps: [] };
    KibotoEventBus.emit('session:user', MEMBER);
    expect(row('docker:jellyfin')).toBeNull();
    KibotoEventBus.emit('session:user', null);
  });
});

describe('a tablet held upright', () => {
  it('opens the desktop panel as a bottom sheet: its own placing is taken away', () => {
    media = (q) => q.includes('orientation: portrait');
    document.body.className = '';
    document.body.innerHTML =
      '<div id="os-dock-container" class="dock-pos-bottom"><button id="kb-start-btn">Start</button></div>';
    expect(panel.asSheet()).toBe(true);
    panel.toggleStart({ ...ctx(), button: $('#kb-start-btn') }, { opener: $('#kb-start-btn') });
    const p = $('#kb-start');
    expect(p.style.left).toBe('');
    expect(p.style.bottom).toBe('');
    panel.close();
    media = () => false;
    expect(panel.asSheet()).toBe(false);
  });
});

describe('accessibility', () => {
  const check = async () => {
    const res = await axe.run($('#phone-launcher'), { rules: { 'color-contrast': { enabled: false } } });
    expect(res.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(' ')}`)).toEqual([]);
  };
  it('axe finds nothing: home, groups, results, picker and compact', async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin', { state: 'exited' })] };
    await show();
    await check();
    $('.phone-all-view').click();
    await check();
    type('jelly');
    await check();
    type('');
    $('.phone-all-view').click();
    $('.phone-all-lbtn').click();
    await check();
    phone.resetPhoneApps();
    document.body.innerHTML = '<div id="phone-launcher" class="phone-launcher" data-view="all"></div>';
    user = GUEST;
    await show();
    await check();
  });
});
