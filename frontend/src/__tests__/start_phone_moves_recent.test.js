// The phone's All apps (Start stage 6a, behind its switch): a row in Pinned gets Move up, Move down
// and Move to top in its ⋯ menu (focus stays on the row's ⋯ button, the status line says the new
// place); Recent sits under Pinned only after the person ticks "Show recently opened apps" at the end
// of the list, with Clear; unticking clears it and stops recording; axe finds nothing.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import axe from 'axe-core';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api };
});
const menus = [];
vi.mock('../components/app-menu.js', () => ({
  openAppMenu: vi.fn((anchor, opts) => menus.push({ anchor, ...opts })),
  closeAppMenu: vi.fn(),
  desktopMenus: () => false,
}));

const { APPS, APP_GROUPS } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');
const phone = await import('../components/start/start-phone.js');
const model = await import('../components/start/start-model.js');

// an adult with every right: every administrator role, guests and children get the compact view
const OWNER = { id: 'u1', role_id: 'share_user', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };
const GUEST = { id: 'u2', role_id: 'guest', username: 'visitor', scopes: ['shares:read'], ai: { chat: false } };
let user = OWNER;
let opened = [];
const noted = [];
const ctx = () => ({
  apps: APPS,
  groups: APP_GROUPS,
  user: () => user,
  canOpen,
  hasScope,
  advancedOn: () => true,
  hasLcd: () => false,
  open: (id) => opened.push(id),
  noteRecent: (k) => noted.push(k),
});
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const pinned = () => $$('[data-nav="pinned"] .phone-all-open').map((b) => b.dataset.key);
const recent = () => $$('[data-nav="recent"] .phone-all-open').map((b) => b.dataset.key);
const more = (k, nav = 'pinned') => $(`[data-nav="${nav}"] .phone-all-more[data-more="${k}"]`);
const lastMenu = () => menus[menus.length - 1];
const labels = () => lastMenu().items.map((i) => i.label);
const item = (label) => lastMenu().items.find((i) => i.label === label);
const nameOf = (k) => APPS.find((a) => a.id === k).title();
const show = () => expect(phone.showPhoneApps($('#phone-launcher'), ctx())).toBe(true);

beforeEach(() => {
  phone.resetPhoneApps();
  localStorage.clear();
  document.body.innerHTML = '<div id="phone-launcher"></div>';
  user = OWNER;
  opened = [];
  noted.length = 0;
  menus.length = 0;
});

describe('moving a pin', () => {
  it('Move up, Move down, Move to top: only those that apply; focus stays on the row; the place is said', () => {
    show();
    $('[data-phone-apps-filter="pinned"]').click();
    const keys = pinned();
    expect(keys.length).toBeGreaterThan(2);
    more(keys[0]).click();
    expect(labels()).toContain('Move down');
    expect(labels()).not.toContain('Move up');
    expect(labels()).not.toContain('Move to top');
    item('Move down').onClick();
    expect(pinned().slice(0, 2)).toEqual([keys[1], keys[0]]);
    expect(document.activeElement).toBe(more(keys[0]));
    expect($('.phone-all-status').textContent).toBe(`${nameOf(keys[0])}, position 2 of ${keys.length}`);
    const last = keys[keys.length - 1];
    more(last).click();
    expect(labels()).not.toContain('Move down');
    item('Move to top').onClick();
    expect(pinned()[0]).toBe(last);
    more(last).click();
    expect(labels()).not.toContain('Move up');
    more(keys[1]).click();
    item('Move up').onClick();
    expect(pinned()[0]).toBe(keys[1]);
    expect(JSON.parse(localStorage.getItem(model.PINS_STORE))[0]).toBe(keys[1]);
  });

  it('the same app further down the list has no Move items', () => {
    show();
    $('[data-phone-apps-filter="pinned"]').click();
    const k = pinned()[1];
    $('[data-phone-apps-filter="all"]').click();
    $(`.phone-all-more[data-more="${k}"]`).click(); // its row under its letter
    expect(labels().some((l) => l.startsWith('Move'))).toBe(false);
  });
});

describe('Recent', () => {
  it('off by default: no list; the switch is unticked; nothing is recorded', () => {
    show();
    expect($('[data-nav="recent"]')).toBeNull();
    const box = $('.phone-all-recent-on');
    expect(box.checked).toBe(false);
    expect(box.closest('label').textContent).toContain('Show recently opened apps');
    $('.phone-all-open[data-key="photos"]').click();
    expect(opened).toEqual(['photos']);
    expect(noted).toEqual(['photos']); // handed to the first load's recorder, which records only while on
    expect(localStorage.getItem(model.RECENT_STORE)).toBeNull();
  });

  it('ticked: the list under Pinned, newest first; Clear empties it; unticked clears it', () => {
    show();
    const box = $('.phone-all-recent-on');
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    expect(model.readRecent()).toEqual({ on: true, apps: [] });
    expect($('[data-nav="recent"]')).toBeNull(); // empty
    localStorage.setItem(model.RECENT_STORE, JSON.stringify({ on: true, apps: ['videos', 'photos', 'nope'] }));
    KibotoEventBus.emit('desktop-prefs:applied', { keys: [model.RECENT_STORE] });
    expect(recent()).toEqual(['videos', 'photos']);
    expect($('#phone-all-recent-h').textContent).toBe('Recent');
    expect($('.phone-all-recent-on').checked).toBe(true);
    more('videos', 'recent').click();
    expect(labels().some((l) => l.startsWith('Move'))).toBe(false);
    $('.phone-all-rclear').click();
    expect(model.readRecent()).toEqual({ on: true, apps: [] });
    expect(recent()).toEqual([]);
    expect(document.activeElement).toBe($('.phone-all-recent-on'));
    localStorage.setItem(model.RECENT_STORE, JSON.stringify({ on: true, apps: ['videos'] }));
    KibotoEventBus.emit('desktop-prefs:applied', { keys: [model.RECENT_STORE] });
    const again = $('.phone-all-recent-on');
    again.focus();
    again.checked = false;
    again.dispatchEvent(new Event('change', { bubbles: true }));
    expect(localStorage.getItem(model.RECENT_STORE)).toBeNull();
    expect($('[data-nav="recent"]')).toBeNull();
    expect(document.activeElement).toBe($('.phone-all-recent-on'));
  });

  it('a person with few apps gets one list: no Recent and no switch', () => {
    user = GUEST;
    localStorage.setItem(model.RECENT_STORE, JSON.stringify({ on: true, apps: ['photos'] }));
    show();
    expect($('[data-nav="recent"]')).toBeNull();
    expect($('.phone-all-recent-on')).toBeNull();
  });

  it('axe finds nothing with Recent shown', async () => {
    localStorage.setItem(model.RECENT_STORE, JSON.stringify({ on: true, apps: ['photos'] }));
    show();
    expect(recent()).toEqual(['photos']);
    const res = await axe.run($('.phone-all'), { rules: { 'color-contrast': { enabled: false } } });
    expect(res.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.html).join(' | ')}`)).toEqual([]);
  });
});
