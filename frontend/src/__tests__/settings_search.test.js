/** SET-20: the "Search settings" field: a combobox whose listbox fills as you type, its keys, the
 *  empty state, and where it lives (the Settings window, the phone's Settings list). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';

vi.mock('../components/start/start-button.js', () => ({ openStart: vi.fn() }));
const { openStart } = await import('../components/start/start-button.js');
const { attachSettingsSearch, mountWindowSearch, mountPhoneSearch, valueOf, iconOf } =
  await import('../components/settings-search/settings-search.js');

beforeEach(() => {
  KibotoEventBus.emit('session:user', { username: 'ana', scopes: ['*'] });
});

describe('the field', () => {
  let input;
  let host;
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.innerHTML = `<input id="q"><div id="h"></div>`;
    input = /** @type {HTMLInputElement} */ (document.getElementById('q'));
    host = document.getElementById('h');
    window.openManagementWindow = vi.fn();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });
  const type = (text) => {
    input.value = text;
    input.dispatchEvent(new Event('input'));
    vi.advanceTimersByTime(120);
  };
  const key = (k, extra = {}) =>
    input.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra }));

  it('is a combobox whose listbox fills as you type, and Escape clears it', () => {
    const shown = vi.fn();
    attachSettingsSearch(input, host, { onShow: shown });
    expect(input.getAttribute('role')).toBe('combobox');
    type('dock');
    const list = host.querySelector('[role="listbox"]');
    expect(input.getAttribute('aria-controls')).toBe(list.id);
    expect(input.getAttribute('aria-expanded')).toBe('true');
    expect(list.querySelectorAll('[role="option"]').length).toBeGreaterThan(2);
    expect(host.querySelector('.sset-status').textContent).toMatch(/Results: \d+/);
    expect(shown).toHaveBeenLastCalledWith(true);
    const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    const outer = vi.fn();
    document.body.addEventListener('keydown', outer);
    input.dispatchEvent(esc);
    expect(input.value).toBe('');
    expect(outer).not.toHaveBeenCalled(); // the window does not close on the same key
    expect(shown).toHaveBeenLastCalledWith(false);
    key('Escape'); // empty now: Escape is the window's again
    expect(outer).toHaveBeenCalled();
  });

  it('keeps the search and page until leaving a draft is confirmed', async () => {
    const guard = await import('../components/management/dirty-guard.js');
    const pending = vi.spyOn(guard, 'guardDirtyNavigation').mockReturnValue(false);
    attachSettingsSearch(input, host);
    type('dock');
    key('ArrowDown');
    key('Enter');
    expect(window.openManagementWindow).not.toHaveBeenCalled();
    expect(input.value).toBe('dock');
    pending.mock.calls[0][0]();
    expect(window.openManagementWindow).toHaveBeenCalledOnce();
    expect(input.value).toBe('');
  });

  it('moves with the arrow keys and opens the chosen one with Enter', () => {
    const ss = attachSettingsSearch(input, host);
    type('dock');
    const opts = () => [...host.querySelectorAll('[role="option"]')];
    expect(opts()[0].getAttribute('aria-selected')).toBe('true');
    expect(input.getAttribute('aria-activedescendant')).toBe(opts()[0].id);
    key('ArrowDown');
    expect(opts()[1].getAttribute('aria-selected')).toBe('true');
    key('ArrowUp');
    key('ArrowUp'); // round to the last
    expect(opts().at(-1).getAttribute('aria-selected')).toBe('true');
    key('Home', { ctrlKey: true });
    expect(opts()[0].getAttribute('aria-selected')).toBe('true');
    key('End', { ctrlKey: true });
    expect(opts().at(-1).getAttribute('aria-selected')).toBe('true');
    key('Home', { ctrlKey: true });
    key('ArrowDown');
    const second = ss.results()[1];
    key('Enter');
    expect(window.openManagementWindow).toHaveBeenCalledWith(second.section, second.pane);
    expect(input.value).toBe('');
  });

  it('opens a clicked result; no result offers the Start menu search', () => {
    const ss = attachSettingsSearch(input, host);
    type('firewall');
    /** @type {HTMLElement} */ (host.querySelector('[role="option"]')).click();
    // the Firewall has its own entry in the sidebar (setcv-b): Settings opens its page
    expect(window.openManagementWindow).toHaveBeenCalledWith('mgmt-sec-system-group', 'sec-firewall');
    type('zzqqxx');
    expect(ss.results()).toEqual([]);
    expect(host.querySelector('.sset-empty').hidden).toBe(false);
    expect(host.querySelector('.sset-empty-text').textContent).toContain('zzqqxx');
    key('Enter'); // nothing to open
    /** @type {HTMLElement} */ (host.querySelector('.sset-start')).click();
    expect(openStart).toHaveBeenCalledWith({ query: 'zzqqxx', opener: input });
  });
});

describe('where the field lives', () => {
  it('in the Settings window the results drop under the field, and the page stays (setcv-b)', async () => {
    document.body.innerHTML = `<div id="management-window"><div class="mgmt-sidebar-search"><input id="mgmt-search-input"></div>
      <section id="mgmt-content-pane"><div id="management-hub-view"></div><div id="management-detail-container" style="display: block;"></div></section></div>`;
    const input = /** @type {HTMLInputElement} */ (document.getElementById('mgmt-search-input'));
    expect(mountWindowSearch(input)).not.toBeNull();
    expect(mountWindowSearch(input)).toBeNull(); // once
    input.value = 'tint';
    input.dispatchEvent(new Event('input'));
    const view = /** @type {HTMLElement} */ (document.getElementById('mgmt-search-view'));
    await vi.waitFor(() => expect(view.hidden).toBe(false));
    expect(view.parentElement?.id).toBe('management-window'); // over the page, not in its place
    expect(view.classList.contains('sset-drop')).toBe(true);
    expect(view.style.top).toMatch(/px$/);
    expect(document.getElementById('management-detail-container')?.style.display).toBe('block');
    expect(document.querySelector('.mgmt-sidebar-search')?.classList.contains('has-query')).toBe(true);
    expect(view.querySelector('.sset-query')?.textContent).toBe('“tint”'); // shown where the field is a magnifier
    expect(view.querySelector('.sset-hint')?.textContent).toBe('Enter opens the first');
    expect(view.querySelector('.sset-row .sset-ic use')?.getAttribute('href')).toMatch(/^#i-/);
    // a click elsewhere folds the results; the words stay, and the field shows them again
    document.getElementById('management-hub-view')?.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(view.hidden).toBe(true);
    expect(input.value).toBe('tint');
    input.dispatchEvent(new Event('focus'));
    expect(view.hidden).toBe(false);
    input.value = '';
    input.dispatchEvent(new Event('input'));
    expect(view.hidden).toBe(true);
  });

  it('closes on keyboard exit, restores the query and keeps the empty-state action reachable', () => {
    document.body.innerHTML =
      '<div id="management-window"><input id="mgmt-search-input"><button id="next"></button></div>';
    const input = /** @type {HTMLInputElement} */ (document.getElementById('mgmt-search-input'));
    const api = mountWindowSearch(input);
    const view = /** @type {HTMLElement} */ (document.getElementById('mgmt-search-view'));
    input.focus();
    input.value = 'dock';
    api?.update(input.value);
    expect(input.hasAttribute('aria-activedescendant')).toBe(true);
    document.getElementById('next')?.focus();
    expect(input.getAttribute('aria-expanded')).toBe('false');
    expect(input.hasAttribute('aria-activedescendant')).toBe(false);
    expect(view.hidden).toBe(true);
    input.focus();
    expect(view.hidden).toBe(false);
    input.value = 'zzqqxx';
    api?.update(input.value);
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', cancelable: true }));
    const start = view.querySelector('.sset-start');
    expect(document.activeElement).toBe(start);
    expect(view.hidden).toBe(false);
    start?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, cancelable: true }));
    expect(document.activeElement).toBe(input);
  });

  it('cancels a pending query when focus leaves before the list opens', () => {
    vi.useFakeTimers();
    try {
      document.body.innerHTML =
        '<div id="management-window"><input id="mgmt-search-input"><button id="next"></button></div>';
      const input = /** @type {HTMLInputElement} */ (document.getElementById('mgmt-search-input'));
      mountWindowSearch(input);
      input.focus();
      input.value = 'dock';
      input.dispatchEvent(new Event('input'));
      document.getElementById('next')?.focus();
      vi.runOnlyPendingTimers();
      expect(document.getElementById('mgmt-search-view')?.hidden).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('a page opened while words are typed clears the search (OS10-UI-13)', () => {
    document.body.innerHTML = `<div id="management-window"><div class="mgmt-sidebar-search"><input id="mgmt-search-input"></div>
      <section id="mgmt-content-pane"><div id="management-hub-view" style="display: grid;"></div></section></div>`;
    const input = /** @type {HTMLInputElement} */ (document.getElementById('mgmt-search-input'));
    mountWindowSearch(input);
    input.value = 'smb';
    input.dispatchEvent(new Event('input'));
    expect(document.getElementById('management-hub-view')?.style.display).toBe('grid');
    KibotoEventBus.emit('mgmt:page-shown');
    expect(document.getElementById('mgmt-search-view')?.hidden).toBe(true);
    expect(input.value).toBe('');
    KibotoEventBus.emit('mgmt:page-shown'); // nothing typed: nothing to do
    expect(input.value).toBe('');
  });

  it('a result says its value when its control is on screen, and the app it opens in', () => {
    document.body.innerHTML = `<input id="q"><div id="h"></div>
      <div id="mgmt-pane-dock" class="mgmt-tab-pane"><label><input type="checkbox" id="dock-autohide-toggle" checked></label></div>`;
    const item = { kind: 's', anchor: '#dock-autohide-toggle', pane: 'mgmt-pane-dock', section: 'mgmt-sec-wallpaper' };
    const box = /** @type {HTMLElement} */ (document.getElementById('dock-autohide-toggle'));
    expect(valueOf(/** @type {any} */ (item))).toBe('On');
    box.checked = false;
    expect(valueOf(/** @type {any} */ (item))).toBe('Off');
    expect(valueOf(/** @type {any} */ ({ kind: 'p', anchor: '' }))).toBe('');
    expect(iconOf(/** @type {any} */ ({ open: { app: 'photos' } }))).toBe('#i-camera');
    expect(iconOf(/** @type {any} */ ({ pane: 'nowhere', section: 'nowhere' }))).toBe('#i-management');
  });

  it('on the phone the results take the tiles’ place', async () => {
    document.body.innerHTML = `<input id="p"><div id="r" hidden></div><nav class="tiles"></nav>`;
    const input = /** @type {HTMLInputElement} */ (document.getElementById('p'));
    const tiles = document.querySelector('nav');
    mountPhoneSearch(input, document.getElementById('r'), tiles);
    expect(mountPhoneSearch(input, document.getElementById('r'), tiles)).toBeNull();
    input.value = 'wallpaper';
    input.dispatchEvent(new Event('input'));
    await vi.waitFor(() => expect(document.getElementById('r').hidden).toBe(false));
    expect(tiles.style.display).toBe('none');
  });
});
