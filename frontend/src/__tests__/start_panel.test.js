// The Start panel (stage 2, behind its switch): it opens only for a known person and never over the
// lock screen or a modal dialog; search is a combobox with ranked results; Pinned and All apps have
// one tab stop each and move with the arrow keys; an app's menu pins it; Escape clears, then closes
// and gives focus back; locking or signing out closes it; the footer follows the person's rights;
// axe finds nothing in jsdom.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import axe from 'axe-core';

const searchFiles = vi.hoisted(() => vi.fn());
vi.mock('../components/file-manager.js', () => ({ searchFiles })); // Start's files row loads it when used
vi.mock('../components/auth.js', () => ({ lockDesktop: vi.fn(), switchUser: vi.fn(), logout: vi.fn() }));
vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, apiFetch: vi.fn(), setSessionUserProvider: vi.fn() }; // session.js: the avatar
});

const { APPS, APP_GROUPS } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');
const auth = await import('../components/auth.js');
const panel = await import('../components/start/start-panel.js');
const { PINS_STORE, VIEW_STORE } = await import('../components/start/start-model.js');

// an adult with every right: every administrator role, guests and children get the compact view
const OWNER = { id: 'u1', role_id: 'share_user', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };
const GUEST = { id: 'u2', role_id: 'guest', username: 'visitor', scopes: ['shares:read'], ai: { chat: false } };

let user = OWNER;
let opened = [];
let button;
function ctx(over = {}) {
  return {
    button,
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
    canPinDock: (id) => id !== 'netmap',
    addToDesktop: vi.fn(),
    ...over,
  };
}
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const key = (el, k, extra = {}) =>
  el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra }));
const type = (text) => {
  const input = $('#kb-start-search');
  input.value = text;
  input.dispatchEvent(new Event('input', { bubbles: true }));
};

// a desktop: a wide window and a mouse, so the app menu is a menu, not a bottom sheet
window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });

beforeEach(() => {
  panel.close();
  localStorage.clear();
  document.documentElement.className = '';
  document.body.innerHTML =
    '<div id="os-dock-container" class="os-dock-container dock-pos-bottom dock-autohide"><div id="os-dock"><button id="kb-start-btn" class="dock-item">Start</button></div></div><button id="elsewhere">x</button>';
  document.getElementById('kb-start')?.remove();
  button = $('#kb-start-btn');
  user = OWNER;
  opened = [];
});
afterEach(() => panel.close());

describe('opening and closing', () => {
  it('opens beside the button with the search box focused, and Escape gives focus back', () => {
    button.focus();
    expect(panel.toggleStart(ctx(), { opener: button })).toBe(true);
    const p = $('#kb-start');
    expect(p.getAttribute('role')).toBe('dialog');
    expect(p.getAttribute('aria-label')).toBe('Start');
    expect(p.hidden).toBe(false);
    expect(document.activeElement.id).toBe('kb-start-search');
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect($('#os-dock-container').classList.contains('kb-start-open')).toBe(true); // auto-hide stays out
    expect(p.style.bottom).not.toBe(''); // a bottom dock: the panel sits above it
    key(document.activeElement, 'Escape');
    expect(panel.isOpen()).toBe(false);
    expect(document.activeElement).toBe(button);
    expect(button.getAttribute('aria-expanded')).toBe('false');
    expect($('#os-dock-container').classList.contains('kb-start-open')).toBe(false);
  });

  it('its Escape is its own: the window-focus handler sees it as used', () => {
    panel.toggleStart(ctx(), { opener: button });
    const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    $('#kb-start-search').dispatchEvent(esc);
    expect(esc.defaultPrevented).toBe(true);
  });

  it('an Escape elsewhere on the page closes it too', () => {
    panel.toggleStart(ctx(), { opener: button });
    key($('#elsewhere'), 'Escape');
    expect(panel.isOpen()).toBe(false);
  });

  it('toggles: a second press closes it', () => {
    panel.toggleStart(ctx(), { opener: button });
    expect(panel.toggleStart(ctx(), { opener: button })).toBe(false);
    expect(panel.isOpen()).toBe(false);
  });

  it('a top or left dock puts it below or beside the button', () => {
    $('#os-dock-container').className = 'os-dock-container dock-pos-left';
    panel.toggleStart(ctx(), { opener: button });
    expect($('#kb-start').style.top).not.toBe('');
    expect($('#kb-start').style.bottom).toBe('');
    panel.close();
    $('#os-dock-container').className = 'os-dock-container dock-pos-top';
    panel.toggleStart(ctx(), { opener: button });
    expect($('#kb-start').style.top).not.toBe('');
  });

  it('never opens before the account is known, while locked, signed out or under a modal dialog', () => {
    user = null;
    expect(panel.toggleStart(ctx())).toBe(false);
    user = OWNER;
    document.documentElement.classList.add('is-desktop-locked');
    expect(panel.toggleStart(ctx())).toBe(false);
    document.documentElement.className = 'auth-required';
    expect(panel.toggleStart(ctx())).toBe(false);
    document.documentElement.className = '';
    document.body.insertAdjacentHTML('beforeend', '<div id="lock-overlay">locked</div>');
    expect(panel.mayOpen()).toBe(false);
    $('#lock-overlay').style.display = 'none';
    expect(panel.mayOpen()).toBe(true);
    document.body.insertAdjacentHTML('beforeend', '<div role="dialog" aria-modal="true" id="m">x</div>');
    expect(panel.toggleStart(ctx())).toBe(false);
    $('#m').hidden = true;
    expect(panel.toggleStart(ctx())).toBe(true);
  });

  it('opens while the Settings window is open: an ordinary window despite its old modal marking', () => {
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div id="management-modal-overlay" class="smart-modal-backdrop" role="dialog" aria-modal="true">' +
        '<div class="smart-modal-window management-window" id="management-window">Settings</div></div>'
    );
    expect(panel.mayOpen()).toBe(true);
    expect(panel.toggleStart(ctx())).toBe(true);
    expect(panel.isOpen()).toBe(true);
    // a real modal dialog over Settings still keeps Start shut
    panel.toggleStart(ctx());
    document.body.insertAdjacentHTML('beforeend', '<div role="dialog" aria-modal="true" id="m2">x</div>');
    expect(panel.toggleStart(ctx())).toBe(false);
  });

  it('never opens while a native <dialog> is modal; one opened with show() does not stop it', () => {
    document.body.insertAdjacentHTML('beforeend', '<dialog id="dlg" open><button>ok</button></dialog>');
    const dlg = $('#dlg');
    expect(panel.mayOpen()).toBe(true); // open, not modal (show())
    const matches = dlg.matches.bind(dlg);
    // opened with showModal(), as a browser reports it (jsdom has no showModal)
    dlg.matches = (sel) => sel === ':modal' || matches(sel);
    expect(panel.mayOpen()).toBe(false);
    expect(panel.toggleStart(ctx())).toBe(false);
    dlg.removeAttribute('open');
    expect(panel.toggleStart(ctx())).toBe(true);
  });

  it('closes when the screen locks, the person signs out or another person signs in', () => {
    for (const ev of ['auth:locked', 'auth:logout', 'auth:required', 'auth:session-locked']) {
      panel.toggleStart(ctx(), { opener: button });
      KibotoEventBus.emit(ev);
      expect(panel.isOpen(), ev).toBe(false);
    }
    panel.toggleStart(ctx(), { opener: button });
    KibotoEventBus.emit('session:user', OWNER); // the same person: stays open
    expect(panel.isOpen()).toBe(true);
    KibotoEventBus.emit('session:user', GUEST);
    expect(panel.isOpen()).toBe(false);
  });

  it('a press outside closes it; a press in the app menu does not', () => {
    panel.toggleStart(ctx(), { opener: button });
    document.body.insertAdjacentHTML('beforeend', '<div class="cw-menu"><button id="mi">x</button></div>');
    $('#mi').dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
    expect(panel.isOpen()).toBe(true);
    $('#elsewhere').dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
    expect(panel.isOpen()).toBe(false);
  });

  it('focus leaving the panel closes it', () => {
    panel.toggleStart(ctx(), { opener: button });
    $('#kb-start-search').dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: $('#elsewhere') }));
    expect(panel.isOpen()).toBe(false);
  });
});

describe('search', () => {
  it('is a combobox over a listbox of ranked results; Enter opens the first', () => {
    panel.toggleStart(ctx(), { opener: button });
    const input = $('#kb-start-search');
    expect(input.getAttribute('role')).toBe('combobox');
    expect(input.getAttribute('aria-expanded')).toBe('false');
    type('phot');
    expect(input.getAttribute('aria-expanded')).toBe('true');
    const opts = $$('#kb-start-results [role="option"]');
    expect(opts[0].textContent).toContain('Photos');
    expect(opts.at(-1).textContent).toContain('Search files for “phot”');
    expect(input.getAttribute('aria-activedescendant')).toBe('kb-start-opt-0');
    expect(opts[0].getAttribute('aria-selected')).toBe('true');
    expect($('.kb-start-home').hidden).toBe(true);
    key(input, 'Enter');
    expect(opened).toEqual(['photos']);
    expect(panel.isOpen()).toBe(false);
  });

  it('arrow keys move the active result; the last one searches the files for the words', async () => {
    searchFiles.mockClear();
    panel.toggleStart(ctx(), { opener: button });
    const input = $('#kb-start-search');
    type('photos');
    key(input, 'ArrowDown');
    expect(input.getAttribute('aria-activedescendant')).toBe('kb-start-opt-1');
    key(input, 'PageDown');
    key(input, 'ArrowUp');
    key(input, 'PageUp');
    expect(input.getAttribute('aria-activedescendant')).toBe('kb-start-opt-0');
    key(input, 'PageDown');
    key(input, 'Enter');
    await vi.waitFor(() => expect(searchFiles).toHaveBeenCalledWith('photos'));
  });

  it('a click on a result opens it', () => {
    panel.toggleStart(ctx(), { opener: button });
    type('calendar');
    $('#kb-start-results [role="option"]').click();
    expect(opened).toEqual(['calendar']);
  });

  it('the first Escape clears the words, the second closes', () => {
    panel.toggleStart(ctx(), { opener: button });
    const input = $('#kb-start-search');
    type('vid');
    key(input, 'Escape');
    expect(input.value).toBe('');
    expect($('#kb-start-results').hidden).toBe(true);
    expect(panel.isOpen()).toBe(true);
    key(input, 'Escape');
    expect(panel.isOpen()).toBe(false);
  });

  it('waits for a Chinese word to be finished, and its confirming Enter opens nothing', () => {
    panel.toggleStart(ctx(), { opener: button });
    const input = $('#kb-start-search');
    input.dispatchEvent(new CompositionEvent('compositionstart'));
    input.value = 'pho';
    input.dispatchEvent(new InputEvent('input', { bubbles: true, isComposing: true }));
    expect($('#kb-start-results').hidden).toBe(true);
    key(input, 'Enter', { keyCode: 229 });
    expect(opened).toEqual([]);
    input.dispatchEvent(new CompositionEvent('compositionend'));
    expect($('#kb-start-results').hidden).toBe(false);
  });

  it('says how many results match, and when none do', async () => {
    panel.toggleStart(ctx(), { opener: button });
    type('calendar');
    await vi.waitFor(() => expect($('.kb-start-status').textContent).toBe('1 result'));
    type('qqqqzz');
    await vi.waitFor(() => expect($('.kb-start-status').textContent).toContain('Nothing matches'));
  });

  it('Shift+F10 in the box opens the active result’s menu', async () => {
    panel.toggleStart(ctx(), { opener: button });
    type('photos');
    key($('#kb-start-search'), 'F10', { shiftKey: true });
    expect($('.cw-menu')?.getAttribute('aria-label')).toBe('Photos');
    key(document.activeElement, 'Escape');
  });

  it('the result’s menu keeps focus until it closes: its arrows move, Escape closes it and returns to the box', () => {
    panel.toggleStart(ctx(), { opener: button });
    const input = $('#kb-start-search');
    type('photos');
    key(input, 'F10', { shiftKey: true });
    const items = $$('.cw-menu [role="menuitem"]');
    expect(document.activeElement).toBe(items[0]);
    key(document.activeElement, 'ArrowDown');
    expect(document.activeElement).toBe(items[1]);
    expect(input.getAttribute('aria-activedescendant')).toBe('kb-start-opt-0'); // the result did not move
    key(document.activeElement, 'Escape');
    expect($('.cw-menu')).toBeNull();
    expect(document.activeElement).toBe(input);
    expect(input.value).toBe('photos'); // the Escape closed only the menu
    expect(panel.isOpen()).toBe(true);
  });

  it('a right-clicked result’s menu item gives focus back to the box, not the page', () => {
    panel.toggleStart(ctx(), { opener: button });
    type('backup');
    $('#kb-start-opt-0').dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    expect(document.activeElement.closest('.cw-menu')).not.toBeNull();
    $$('.cw-menu [role="menuitem"]')
      .find((b) => b.textContent === 'Pin to Start')
      .click();
    expect(JSON.parse(localStorage.getItem(PINS_STORE))).toContain('backup');
    expect(document.activeElement).toBe($('#kb-start-search'));
    expect(panel.isOpen()).toBe(true);
  });

  it('Down from an empty box goes to the first pinned app', () => {
    panel.toggleStart(ctx(), { opener: button });
    key($('#kb-start-search'), 'ArrowDown');
    expect(document.activeElement.classList.contains('kb-start-tile')).toBe(true);
    expect(document.activeElement.closest('[data-nav]').dataset.nav).toBe('pinned');
  });
});

describe('Pinned and All apps', () => {
  it('shows the role’s pins first, then All apps A–Z, each list one tab stop', () => {
    panel.toggleStart(ctx(), { opener: button });
    const pinned = $$('[data-nav="pinned"] .kb-start-tile').map((b) => b.dataset.key);
    expect(pinned).toEqual([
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
    const all = $$('[data-nav="all"] .kb-start-tile').map((b) => b.textContent.trim());
    expect(all).toEqual([...all].sort((a, b) => a.localeCompare(b, 'en', { sensitivity: 'base' })));
    for (const nav of ['pinned', 'all'])
      expect($$(`[data-nav="${nav}"] .kb-start-tile`).filter((b) => b.tabIndex === 0)).toHaveLength(1);
  });

  it('arrow keys move the tab stop (roving tabindex) and step from one group to the next', () => {
    localStorage.setItem(VIEW_STORE, 'groups');
    panel.toggleStart(ctx(), { opener: button });
    const tiles = $$('[data-nav="all"] .kb-start-tile');
    tiles[0].focus();
    key(tiles[0], 'ArrowDown');
    expect(document.activeElement).toBe(tiles[1]);
    expect(tiles[1].tabIndex).toBe(0);
    expect(tiles[0].tabIndex).toBe(-1);
    key(tiles[1], 'ArrowUp');
    expect(document.activeElement).toBe(tiles[0]);
    const lists = $$('ul[data-nav="all"]');
    const firstOfSecond = lists[1].querySelector('.kb-start-tile');
    key(tiles[0], 'PageDown');
    expect(document.activeElement).toBe(firstOfSecond);
    key(firstOfSecond, 'ArrowUp'); // leaves its group: the last of the group before
    expect(document.activeElement).toBe(Array.from(lists[0].querySelectorAll('.kb-start-tile')).at(-1));
    key(document.activeElement, 'End', { ctrlKey: true });
    expect(document.activeElement).toBe(tiles.at(-1));
    key(document.activeElement, 'Home', { ctrlKey: true });
    expect(document.activeElement).toBe(tiles[0]);
    key(tiles[0], 'PageUp');
    expect(document.activeElement).toBe(tiles[0]);
  });

  it('Space on a tile opens it, as Enter does', () => {
    panel.toggleStart(ctx(), { opener: button });
    const tile = $('[data-nav="pinned"] .kb-start-tile[data-key="videos"]');
    tile.focus();
    key(tile, ' ');
    expect(document.activeElement).toBe(tile);
    if (document.activeElement === tile) tile.click(); // the browser's own activation, on keyup, of the focused button
    expect(opened).toEqual(['videos']);
    expect($('#kb-start-search').value).toBe('');
  });

  it('typing on a tile goes to the search box', () => {
    panel.toggleStart(ctx(), { opener: button });
    const tile = $('[data-nav="pinned"] .kb-start-tile');
    tile.focus();
    key(tile, 'v');
    expect(document.activeElement.id).toBe('kb-start-search');
  });

  it('a click on a tile opens the app', () => {
    panel.toggleStart(ctx(), { opener: button });
    $('[data-nav="pinned"] .kb-start-tile[data-key="videos"]').click();
    expect(opened).toEqual(['videos']);
    expect(panel.isOpen()).toBe(false);
  });

  it('Groups: the owner’s groups in order, full width, empty ones left out; the choice is kept', () => {
    panel.toggleStart(ctx(), { opener: button });
    const toggle = $('.kb-start-view');
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    toggle.click();
    expect(localStorage.getItem(VIEW_STORE)).toBe('groups');
    expect($('.kb-start-view').getAttribute('aria-pressed')).toBe('true');
    const heads = $$('.kb-start-grp').map((h) => h.textContent);
    expect(heads).toEqual(['Files & media', 'Installed apps', 'Machines', 'Tools', 'Storage & backup', 'System']);
    expect(document.activeElement).toBe($('.kb-start-view'));
  });

  it('a guest gets one compact grid with no sections', () => {
    user = GUEST;
    panel.toggleStart(ctx(), { opener: button });
    expect($('#kb-start').classList.contains('kb-start-compact')).toBe(true);
    expect($('[data-nav="pinned"]')).toBeNull();
    expect($('.kb-start-view')).toBeNull();
    const names = $$('.kb-start-tile').map((b) => b.dataset.key);
    expect(names).toEqual(expect.arrayContaining(['fm', 'photos', 'videos']));
    expect(names).not.toContain('kib');
  });

  it('Tab goes round inside the panel', () => {
    panel.toggleStart(ctx(), { opener: button });
    const input = $('#kb-start-search');
    const shift = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true });
    input.dispatchEvent(shift);
    expect(shift.defaultPrevented).toBe(true);
    const last = document.activeElement;
    expect(last.closest('.kb-start-foot')).not.toBeNull();
    const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    last.dispatchEvent(tab);
    expect(document.activeElement).toBe(input);
  });
});

describe('an app’s menu', () => {
  it('right-click: Open, Pin or Unpin in Start, Pin to dock, Add to desktop; pins follow the person', () => {
    const c = ctx();
    panel.toggleStart(c, { opener: button });
    const tile = $('[data-nav="all"] .kb-start-tile[data-key="backup"]');
    tile.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    const menu = $('.cw-menu');
    expect(menu.getAttribute('role')).toBe('menu');
    const labels = $$('.cw-menu [role="menuitem"]').map((b) => b.textContent);
    expect(labels).toEqual(['Open', 'Pin to Start', 'Pin to Dock', 'Add to desktop']);
    $$('.cw-menu [role="menuitem"]')[1].click();
    expect(JSON.parse(localStorage.getItem(PINS_STORE))).toContain('backup');
    expect($$('[data-nav="pinned"] .kb-start-tile').map((b) => b.dataset.key)).toContain('backup');
    // again: now Unpin
    $('[data-nav="pinned"] .kb-start-tile[data-key="backup"]').dispatchEvent(
      new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    );
    const items = $$('.cw-menu [role="menuitem"]');
    expect(items[1].textContent).toBe('Unpin from Start');
    items[1].click();
    expect(JSON.parse(localStorage.getItem(PINS_STORE))).not.toContain('backup');
  });

  it('Pin to dock and Add to desktop go to the dock and desktop; Open opens', () => {
    const c = ctx();
    panel.toggleStart(c, { opener: button });
    const menuFor = (k) => {
      $(`[data-nav="all"] .kb-start-tile[data-key="${k}"]`).dispatchEvent(
        new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
      );
      return $$('.cw-menu [role="menuitem"]');
    };
    menuFor('calendar')[2].click();
    expect(c.pinDock).toHaveBeenCalledWith('calendar');
    menuFor('calendar')[3].click();
    expect(c.addToDesktop).toHaveBeenCalledWith(expect.objectContaining({ id: 'calendar' }));
    expect(menuFor('netmap').map((b) => b.textContent)).not.toContain('Pin to Dock');
    menuFor('netmap')[0].click();
    expect(opened).toEqual(['netmap']);
  });

  it('a long press on a touch screen opens it, and the click that ends it opens nothing', async () => {
    panel.toggleStart(ctx(), { opener: button });
    const tile = $('[data-nav="pinned"] .kb-start-tile');
    vi.useFakeTimers();
    tile.dispatchEvent(Object.assign(new MouseEvent('pointerdown', { bubbles: true }), { pointerType: 'touch' }));
    vi.advanceTimersByTime(600);
    vi.useRealTimers();
    expect($('.cw-menu')).not.toBeNull();
    tile.dispatchEvent(new MouseEvent('pointerup', { bubbles: true }));
    tile.click();
    expect(opened).toEqual([]);
  });

  const touch = (el, type) =>
    el.dispatchEvent(Object.assign(new MouseEvent(type, { bubbles: true }), { pointerType: 'touch' }));
  const rightClick = (el) => el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));

  it('a long press with no click after it swallows no later tap, and Android’s contextmenu opens no second menu', () => {
    panel.toggleStart(ctx(), { opener: button });
    const held = $('[data-nav="pinned"] .kb-start-tile[data-key="photos"]');
    vi.useFakeTimers();
    touch(held, 'pointerdown');
    vi.advanceTimersByTime(600);
    const menu = $('.cw-menu');
    expect(menu).not.toBeNull();
    rightClick(held); // the browser's own long-press event, after the timer
    expect($('.cw-menu')).toBe(menu);
    touch(held, 'pointerup'); // and no click
    vi.useRealTimers();
    const next = $('[data-nav="pinned"] .kb-start-tile[data-key="videos"]');
    touch(next, 'pointerdown');
    touch(next, 'pointerup');
    next.click();
    expect(opened).toEqual(['videos']);
  });

  it('a contextmenu before the timer stops it, and swallows the click that ends the press', () => {
    panel.toggleStart(ctx(), { opener: button });
    const held = $('[data-nav="pinned"] .kb-start-tile[data-key="photos"]');
    vi.useFakeTimers();
    touch(held, 'pointerdown');
    vi.advanceTimersByTime(300);
    rightClick(held);
    const menu = $('.cw-menu');
    expect(menu).not.toBeNull();
    vi.advanceTimersByTime(600);
    vi.useRealTimers();
    expect($('.cw-menu')).toBe(menu); // the timer opened no second one
    touch(held, 'pointerup');
    held.click();
    expect(opened).toEqual([]);
  });

  it('scrolling the lists more than 10 px stops a long press; a smaller nudge does not', () => {
    panel.toggleStart(ctx(), { opener: button });
    const body = $('.kb-start-body');
    const held = $('[data-nav="pinned"] .kb-start-tile[data-key="photos"]');
    vi.useFakeTimers();
    touch(held, 'pointerdown');
    body.scrollTop = 6;
    body.dispatchEvent(new Event('scroll'));
    vi.advanceTimersByTime(600);
    expect($('.cw-menu')).not.toBeNull();
    touch(held, 'pointerup');
    held.click(); // the click that ended that press
    key(document.activeElement, 'Escape'); // closes that menu
    body.scrollTop = 0;
    touch(held, 'pointerdown');
    body.scrollTop = 30;
    body.dispatchEvent(new Event('scroll'));
    vi.advanceTimersByTime(600);
    vi.useRealTimers();
    expect($('.cw-menu')).toBeNull();
  });
});

describe('the footer', () => {
  it('the person opens My account; Switch person, Lock and Sign out; Power only with system:power', async () => {
    const panes = [];
    window.openManagementWindow = (pane) => panes.push(pane);
    panel.toggleStart(ctx(), { opener: button });
    expect($('.kb-start-person').textContent).toContain('Robin');
    expect($('[data-act="power"]')).not.toBeNull();
    $('.kb-start-person').click();
    expect(panes).toEqual(['mgmt-pane-account']);
    for (const [act, fn] of [
      ['switch', auth.switchUser],
      ['lock', auth.lockDesktop],
      ['signout', auth.logout],
    ]) {
      panel.toggleStart(ctx(), { opener: button });
      $(`[data-act="${act}"]`).click();
      await vi.waitFor(() => expect(fn).toHaveBeenCalled());
      expect(panel.isOpen()).toBe(false);
    }
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    panel.toggleStart(ctx(), { opener: button });
    $('[data-act="power"]').click();
    vi.useRealTimers();
    expect(panes).toContain('mgmt-sec-ups');
    user = GUEST;
    panel.toggleStart(ctx(), { opener: button });
    expect($('[data-act="power"]')).toBeNull();
    expect($('.kb-start-person').textContent).toContain('visitor');
    expect($('.kb-start-avatar').textContent).toBe('V');
    panel.close();
    user = { ...OWNER, avatar_url: '/api/auth/avatar/u1?v=2' }; // My account: the picture shows here too
    panel.openStart(ctx(), { opener: button });
    expect($('.kb-start-avatar img.kb-avatar-img').getAttribute('src')).toContain('/api/auth/avatar/u1?v=2');
  });
});

describe('accessibility', () => {
  const check = async () => {
    const res = await axe.run($('#kb-start'), { rules: { 'color-contrast': { enabled: false } } });
    expect(res.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.html).join(' | ')}`)).toEqual([]);
  };
  it('axe finds nothing: home, groups, results and compact', async () => {
    panel.toggleStart(ctx(), { opener: button });
    await check();
    $('.kb-start-view').click();
    await check();
    type('file');
    await check();
    panel.close();
    user = GUEST;
    panel.toggleStart(ctx(), { opener: button });
    await check();
  });
});

describe('drawn again while open', () => {
  it('for the person’s pins from their account and a new language', () => {
    panel.toggleStart(ctx(), { opener: button });
    localStorage.setItem(PINS_STORE, JSON.stringify(['videos']));
    KibotoEventBus.emit('desktop-prefs:applied', { keys: [PINS_STORE] });
    expect($$('[data-nav="pinned"] .kb-start-tile').map((b) => b.dataset.key)).toEqual(['videos']);
    localStorage.setItem(PINS_STORE, JSON.stringify([]));
    window.dispatchEvent(new Event('kiboto:lang-changed'));
    expect($('[data-nav="pinned"]')).toBeNull();
    expect($('.kb-start-hint').textContent).toContain('Pin apps here');
  });
});

describe('room for more sections', () => {
  it('an optional section sits between Pinned and All apps, with its own tab stop', () => {
    let on = true;
    panel.addHomeSection(({ items, listHtml }) =>
      on ? listHtml(items.slice(0, 2), 'recent', 'kb-start-grid', 'kb-start-pinned-h') : ''
    );
    panel.toggleStart(ctx(), { opener: button });
    const navs = $$('.kb-start-home [data-nav]').map((l) => l.dataset.nav);
    expect(navs.indexOf('recent')).toBeGreaterThan(navs.indexOf('pinned'));
    expect(navs.indexOf('recent')).toBeLessThan(navs.indexOf('all'));
    expect($$('[data-nav="recent"] .kb-start-tile[tabindex="0"]')).toHaveLength(1);
    on = false; // a section that is off shows nothing
    panel.close();
    panel.toggleStart(ctx(), { opener: button });
    expect($('[data-nav="recent"]')).toBeNull();
  });
});
