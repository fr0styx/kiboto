/** SET-20: the "Search settings" field: a combobox whose listbox fills as you type, its keys, the
 *  empty state, and where it lives (the Settings window, the phone's Settings list). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';
import { setServerAdvanced } from '../advanced.js';

vi.mock('../components/start/start-button.js', () => ({ openStart: vi.fn() }));
const { openStart } = await import('../components/start/start-button.js');
const { attachSettingsSearch, mountWindowSearch, mountPhoneSearch } =
  await import('../components/settings-search/settings-search.js');

beforeEach(() => {
  KibotoEventBus.emit('session:user', { username: 'ana', scopes: ['*'] });
  setServerAdvanced(true);
});

describe('the field', () => {
  let input;
  let host;
  beforeEach(() => {
    document.body.innerHTML = `<input id="q"><div id="h"></div>`;
    input = /** @type {HTMLInputElement} */ (document.getElementById('q'));
    host = document.getElementById('h');
    window.openManagementWindow = vi.fn();
  });
  afterEach(() => vi.restoreAllMocks());
  const type = (text) => {
    input.value = text;
    input.dispatchEvent(new Event('input'));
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
    expect(window.openManagementWindow).toHaveBeenCalledWith('mgmt-sec-system-group', 'mgmt-pane-security');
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
  it('in the Settings window the results take the content pane, and the page comes back', () => {
    document.body.innerHTML = `<div class="mgmt-sidebar-search"><input id="mgmt-search-input"></div>
      <section id="mgmt-content-pane"><div id="management-hub-view"></div><div id="management-detail-container" style="display: block;"></div></section>`;
    const input = /** @type {HTMLInputElement} */ (document.getElementById('mgmt-search-input'));
    expect(mountWindowSearch(input)).not.toBeNull();
    expect(mountWindowSearch(input)).toBeNull(); // once
    input.value = 'tint';
    input.dispatchEvent(new Event('input'));
    const view = document.getElementById('mgmt-search-view');
    expect(view.hidden).toBe(false);
    expect(document.getElementById('management-detail-container').style.display).toBe('none');
    expect(document.querySelector('.mgmt-sidebar-search').classList.contains('has-query')).toBe(true);
    expect(view.querySelector('.sset-query').textContent).toBe('“tint”'); // shown where the field is a magnifier
    input.value = '';
    input.dispatchEvent(new Event('input'));
    expect(view.hidden).toBe(true);
    expect(document.getElementById('management-detail-container').style.display).toBe('block');
  });

  it('on the phone the results take the tiles’ place', () => {
    document.body.innerHTML = `<input id="p"><div id="r" hidden></div><nav class="tiles"></nav>`;
    const input = /** @type {HTMLInputElement} */ (document.getElementById('p'));
    const tiles = document.querySelector('nav');
    mountPhoneSearch(input, document.getElementById('r'), tiles);
    expect(mountPhoneSearch(input, document.getElementById('r'), tiles)).toBeNull();
    input.value = 'wallpaper';
    input.dispatchEvent(new Event('input'));
    expect(document.getElementById('r').hidden).toBe(false);
    expect(tiles.style.display).toBe('none');
  });
});
