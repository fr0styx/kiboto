// Recent in Start (stage 6a): off until each person turns it on in the footer's
// options; nothing is recorded or shown before. On, the apps the person opens from any launcher (Start,
// the dock, Spotlight, the desktop) are listed newest first, at most six, never files; an app they can
// no longer open or hid is left out; Clear empties it; off clears it and stops recording. The list is
// a desktop setting kept with the account. Add to desktop knows what is on the desktop already.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import axe from 'axe-core';

const searchFiles = vi.hoisted(() => vi.fn());
vi.mock('../components/file-manager.js', () => ({ searchFiles })); // Start's files row loads it when used
vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return {
    api,
    default: api,
    apiFetch: vi.fn(),
    setSessionUserProvider: vi.fn(),
    auth: { getToken: () => 't', getUser: () => null },
  };
});

const { DockManager } = await import('../components/dock.js');
const { KNOWN_APPS } = await import('../components/dock/apps.js');
const { KibotoEventBus } = await import('../event-bus.js');
const start = await import('../components/start/start-button.js');
const panel = await import('../components/start/start-panel.js');
const model = await import('../components/start/start-model.js');
const { DESKTOP_KEYS } = await import('../account-desktop-prefs.js');
const { SHORTCUTS_STORAGE_KEY } = await import('../components/desktop-shortcuts.js');

// an adult with every right: every administrator role, guests and children get the compact view
const OWNER = { id: 'u1', role_id: 'share_user', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };
const MEMBER = {
  id: 'u3',
  role_id: 'share_user',
  display_name: 'Sam',
  scopes: ['shares:read', 'shares:user_write', 'system:view'],
  ai: { chat: false },
};
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const stored = () => JSON.parse(localStorage.getItem(model.RECENT_STORE) || 'null');
const recentKeys = () => $$('[data-nav="recent"] .kb-start-tile').map((b) => b.dataset.key);
const open = async () => {
  await start.toggleStart({ search: true });
  await vi.waitFor(() => expect(panel.isOpen()).toBe(true));
};
const opts = () => {
  $('.kb-start-opts').click();
  return $('.cw-menu [role="menuitemcheckbox"]');
};

window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
window.openFileManager = vi.fn();

beforeEach(() => {
  panel.close();
  localStorage.clear();
  document.body.innerHTML =
    '<div id="os-dock-container" class="os-dock-container dock-pos-bottom"><div id="os-dock" class="os-dock"></div></div>';
  document.getElementById('kb-start')?.remove();
  DockManager.windows = {};
  KibotoEventBus.emit('session:user', OWNER);
});
afterEach(() => panel.close());

describe('off (the default)', () => {
  it('records nothing and shows nothing; the store stays empty', async () => {
    KibotoEventBus.emit('app:open', { id: 'photos' });
    KibotoEventBus.emit('app:launched', { id: 'fm' });
    expect(localStorage.getItem(model.RECENT_STORE)).toBeNull();
    await open();
    expect($('[data-nav="recent"]')).toBeNull();
    expect($('#kb-start-recent-h')).toBeNull();
    expect(opts().getAttribute('aria-checked')).toBe('false');
  });

  it('the list is a desktop setting kept with the account', () => {
    expect(DESKTOP_KEYS).toContain(model.RECENT_STORE);
    expect(start.RECENT_STORE).toBe(model.RECENT_STORE); // the first-load recorder writes the same name
  });
});

describe('turned on', () => {
  it('from the footer’s options: the apps opened from any launcher, newest first, at most six', async () => {
    await open();
    const box = opts();
    expect(box.textContent).toContain('Show recently opened apps');
    box.click();
    expect(stored()).toEqual({ on: true, apps: [] });
    expect(document.activeElement).toBe($('.kb-start-opts'));
    expect($('.kb-start-status').textContent).toContain('from now on');
    expect($('[data-nav="recent"]')).toBeNull(); // empty: no section
    // Start, Spotlight and desktop shortcuts (app:open), the dock (app:launched), the desktop's own icons
    KibotoEventBus.emit('app:open', { id: 'photos' });
    KibotoEventBus.emit('app:launched', { id: 'videos' });
    document.body.insertAdjacentHTML('beforeend', '<div id="fm-desktop-icon" role="button">Files</div>');
    $('#fm-desktop-icon').click();
    KibotoEventBus.emit('app:open', { id: 'smart' }); // an older id of Drive Health
    KibotoEventBus.emit('app:open', { id: 'no-such-app' });
    expect(stored().apps).toEqual(['drive-health', 'fm', 'videos', 'photos']);
    KibotoEventBus.emit('app:open', { id: 'photos' }); // again: to the front, once
    for (const id of ['calendar', 'recycle', 'backup']) KibotoEventBus.emit('app:open', { id });
    expect(stored().apps).toEqual(['backup', 'recycle', 'calendar', 'photos', 'drive-health', 'fm']);
    panel.close();
    await open();
    expect($('#kb-start-recent-h').textContent).toBe('Recent');
    expect(recentKeys()).toEqual(['backup', 'recycle', 'calendar', 'photos', 'drive-health', 'fm']);
    const navs = $$('.kb-start-home [data-nav]').map((l) => l.dataset.nav);
    expect(navs.indexOf('recent')).toBe(navs.indexOf('pinned') + 1);
    expect($$('[data-nav="recent"] .kb-start-tile[tabindex="0"]')).toHaveLength(1);
  });

  it('opening an app from Start records it; search rows (files) never are', async () => {
    model.setRecentOn(true);
    await open();
    $('[data-nav="all"] .kb-start-tile[data-key="calendar"]').click();
    expect(stored().apps).toEqual(['calendar']);
    await open();
    const input = $('#kb-start-search');
    input.value = 'holiday';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    $$('.kb-start-opt')
      .find((o) => o.textContent.includes('Search files'))
      .click();
    expect(stored().apps).toEqual(['calendar']);
  });

  it('an app the person may no longer open is left out', async () => {
    localStorage.setItem(model.RECENT_STORE, JSON.stringify({ on: true, apps: ['kib', 'photos', 'gone-app'] }));
    KibotoEventBus.emit('session:user', { ...OWNER, ai: { chat: false } }); // the household turned Kib off
    await open();
    expect(recentKeys()).toEqual(['photos']);
  });

  it('the compact grid has no Recent and no options to turn it on', async () => {
    localStorage.setItem(model.RECENT_STORE, JSON.stringify({ on: true, apps: ['photos'] }));
    localStorage.setItem(model.LAYOUT_STORE, 'compact');
    KibotoEventBus.emit('session:user', { ...OWNER, role_id: 'superadmin' });
    await open();
    expect($('#kb-start').classList.contains('kb-start-compact')).toBe(true);
    expect($('[data-nav="recent"]')).toBeNull();
    expect($('.kb-start-opts')).toBeNull();
  });

  it('an adult with few apps still gets Recent and the options to turn it off', async () => {
    localStorage.setItem(model.RECENT_STORE, JSON.stringify({ on: true, apps: ['photos'] }));
    KibotoEventBus.emit('session:user', MEMBER);
    await open();
    expect($('#kb-start').classList.contains('kb-start-compact')).toBe(false);
    expect(recentKeys()).toEqual(['photos']);
    expect($('.kb-start-opts')).not.toBeNull();
  });

  it('Clear empties it and Recent stays on; focus goes to the search box', async () => {
    model.setRecentOn(true);
    KibotoEventBus.emit('app:open', { id: 'photos' });
    await open();
    expect(recentKeys()).toEqual(['photos']);
    $('.kb-start-rclear').click();
    expect(stored()).toEqual({ on: true, apps: [] });
    expect($('[data-nav="recent"]')).toBeNull();
    expect(document.activeElement.id).toBe('kb-start-search');
    expect($('.kb-start-status').textContent).toBe('Recently opened apps cleared.');
    KibotoEventBus.emit('app:open', { id: 'videos' });
    expect(stored().apps).toEqual(['videos']);
  });

  it('turning it off clears it (here and in the account) and stops recording', async () => {
    model.setRecentOn(true);
    KibotoEventBus.emit('app:open', { id: 'photos' });
    const changed = vi.fn();
    const off = KibotoEventBus.on('desktop-prefs:changed', changed);
    await open();
    const box = opts();
    expect(box.getAttribute('aria-checked')).toBe('true');
    box.click();
    expect(localStorage.getItem(model.RECENT_STORE)).toBeNull();
    expect(changed).toHaveBeenCalled();
    expect($('[data-nav="recent"]')).toBeNull();
    expect($('.kb-start-status').textContent).toContain('no longer records');
    KibotoEventBus.emit('app:open', { id: 'videos' });
    expect(localStorage.getItem(model.RECENT_STORE)).toBeNull();
    off?.();
  });

  it('the list from the account is drawn while Start is open', async () => {
    await open();
    localStorage.setItem(model.RECENT_STORE, JSON.stringify({ on: true, apps: ['videos'] }));
    KibotoEventBus.emit('desktop-prefs:applied', { keys: [model.RECENT_STORE] });
    expect(recentKeys()).toEqual(['videos']);
  });

  it('the dock records an app it opens from closed', () => {
    model.setRecentOn(true);
    const photos = vi.fn();
    const launch = vi.spyOn(KNOWN_APPS.photos, 'launch').mockImplementation(photos);
    DockManager.pinApp('photos');
    DockManager.pinApp('fm');
    DockManager.render();
    const dockItem = (id) => document.querySelector(`#os-dock .dock-item[data-window-id="${id}"]`);
    dockItem('photos').click();
    expect(photos).toHaveBeenCalled();
    expect(stored().apps).toEqual(['photos']);
    dockItem('fm').click(); // File Explorer has its own dock button
    expect(window.openFileManager).toHaveBeenCalled();
    expect(stored().apps).toEqual(['fm', 'photos']);
    launch.mockRestore();
  });

  it('a stored list in a bad shape reads as off', () => {
    localStorage.setItem(model.RECENT_STORE, '{"on":"yes"}');
    expect(model.readRecent()).toEqual({ on: false, apps: [] });
    localStorage.setItem(model.RECENT_STORE, 'not json');
    expect(model.readRecent()).toEqual({ on: false, apps: [] });
    KibotoEventBus.emit('app:open', { id: 'photos' });
    expect(localStorage.getItem(model.RECENT_STORE)).toBe('not json');
    model.clearRecent(); // off: nothing to clear, nothing written
    expect(localStorage.getItem(model.RECENT_STORE)).toBe('not json');
  });

  it('axe finds nothing with Recent shown and its options menu open', async () => {
    model.setRecentOn(true);
    KibotoEventBus.emit('app:open', { id: 'photos' });
    await open();
    const rules = { rules: { 'color-contrast': { enabled: false } } };
    expect((await axe.run($('#kb-start'), rules)).violations.map((v) => v.id)).toEqual([]);
    opts();
    expect((await axe.run($('.cw-menu'), rules)).violations.map((v) => v.id)).toEqual([]);
  });
});

describe('Add to desktop (the first load’s check)', () => {
  const menu = (k) => {
    $(`[data-nav="all"] .kb-start-tile[data-key="${k}"]`).dispatchEvent(
      new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    );
    return $$('.cw-menu [role="menuitem"]').map((b) => b.textContent);
  };

  it('not for an app whose desktop icon shows; then once, and not again after it was added', async () => {
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div id="desktop-icons-container"><div id="fm-desktop-icon" class="chassis-hero-box">Files</div><div id="photos-desktop-icon" hidden>Photos</div></div>'
    );
    await open();
    expect(menu('fm')).not.toContain('Add to desktop');
    document.body.click();
    expect(menu('photos')).toContain('Add to desktop'); // its own icon is hidden: a shortcut instead
    $$('.cw-menu [role="menuitem"]')
      .find((b) => b.textContent === 'Add to desktop')
      .click();
    expect($('#start-photos-desktop-icon')).not.toBeNull();
    expect(menu('photos')).not.toContain('Add to desktop');
  });

  it('not when a shortcut to the app or to the same Settings place is on the desktop', async () => {
    localStorage.setItem(
      SHORTCUTS_STORAGE_KEY,
      JSON.stringify([
        { id: 'storage-desktop-icon', type: 'system', name: 'Storage' },
        { id: 'x1', name: 'Cal', app: 'calendar' },
      ])
    );
    await open();
    expect(menu('storage')).not.toContain('Add to desktop');
    document.body.click();
    expect(menu('calendar')).not.toContain('Add to desktop');
    document.body.click();
    expect(menu('recycle')).toContain('Add to desktop');
  });
});
