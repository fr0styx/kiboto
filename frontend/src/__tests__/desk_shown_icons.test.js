/** Desktop icons a person can't open take no place: the ones they can open close up, nobody's chosen
 * spots move, and a hidden icon's saved spot is kept for when it shows again. The phone launcher has
 * Photos and Videos tiles for the roles that may open them. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';
import { stampGrid } from '../components/dock/icon-grid.js';

const STORE = 'kiboto_desktop_icon_positions_v3';
const IDS = [
  'management-desktop-icon',
  'containers-desktop-icon',
  'vm-desktop-icon',
  'fm-desktop-icon',
  'rb-desktop-icon',
  'photos-desktop-icon',
  'videos-desktop-icon',
  'dh-desktop-icon',
  'chassis-desktop-icon',
];
// what a family account does not see: Advanced is off for it and it has no VMs
const HIDDEN = ['containers-desktop-icon', 'vm-desktop-icon', 'dh-desktop-icon', 'chassis-desktop-icon'];
const pos = (id) => [document.getElementById(id).style.left, document.getElementById(id).style.top].join(',');
const saved = () => JSON.parse(localStorage.getItem(STORE) || '{}');

function desktop(hidden = HIDDEN) {
  document.body.innerHTML = `<div id="desktop-icons-container">${IDS.map(
    (id) =>
      `<div class="chassis-hero-box" id="${id}"${hidden.includes(id) ? ' hidden' : ''}><span class="icon-text">${id}</span></div>`
  ).join('')}</div>`;
}

beforeEach(() => {
  localStorage.removeItem(STORE);
  Object.defineProperty(window, 'innerHeight', { value: 1000, configurable: true });
  Object.defineProperty(window, 'innerWidth', { value: 1600, configurable: true });
});
afterEach(() => vi.restoreAllMocks());

describe('desktop icons a person cannot open', () => {
  it('leave no gaps: the icons they can open close up in their columns', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    desktop();
    initDraggableDesktopIcons();
    expect(pos('management-desktop-icon')).toBe('24px,77px');
    expect(pos('fm-desktop-icon')).toBe('24px,189px');
    expect(pos('rb-desktop-icon')).toBe('24px,301px');
    expect(pos('photos-desktop-icon')).toBe('180px,77px');
    expect(pos('videos-desktop-icon')).toBe('180px,189px');
    // their saved spots are the defaults: they close up again with whatever the person sees
    expect(saved()['fm-desktop-icon']).toEqual({ left: 24, top: 413 });
    expect(saved()['vm-desktop-icon']).toBeUndefined();
  });

  it('close up on a desktop drawn before the account was known, without rewriting its spots', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    // what the page saved before: every icon at its default, the hidden ones too
    const before = {
      'management-desktop-icon': { left: 24, top: 77 },
      'containers-desktop-icon': { left: 24, top: 189 },
      'vm-desktop-icon': { left: 24, top: 301 },
      'fm-desktop-icon': { left: 24, top: 413 },
      'rb-desktop-icon': { left: 24, top: 525 },
      'dh-desktop-icon': { left: 24, top: 637 },
    };
    localStorage.setItem(STORE, JSON.stringify(before));
    desktop();
    initDraggableDesktopIcons();
    expect(pos('fm-desktop-icon')).toBe('24px,189px');
    expect(pos('rb-desktop-icon')).toBe('24px,301px');
    for (const [id, spot] of Object.entries(before)) expect(saved()[id]).toEqual(spot); // nothing rewritten
  });

  it("keep a spot the person chose, and the hidden icons' own spots", async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    const chosen = {
      'fm-desktop-icon': { left: 444, top: 301 },
      'vm-desktop-icon': { left: 584, top: 413 }, // hidden now: kept for when it shows again
    };
    localStorage.setItem(STORE, JSON.stringify(stampGrid({ ...chosen })));
    desktop();
    initDraggableDesktopIcons();
    expect(pos('fm-desktop-icon')).toBe('444px,301px');
    // the icons the person sees keep their order in the column: File Explorer still counts there
    expect(pos('rb-desktop-icon')).toBe('24px,301px');
    expect(saved()['fm-desktop-icon']).toEqual(chosen['fm-desktop-icon']);
    expect(saved()['vm-desktop-icon']).toEqual(chosen['vm-desktop-icon']);
  });

  it('close up when the account hides icons after the first layout, and make room when they show again', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    desktop([]); // the account is not known yet: every icon shows
    initDraggableDesktopIcons();
    expect(pos('fm-desktop-icon')).toBe('24px,413px');
    for (const id of HIDDEN) document.getElementById(id).hidden = true;
    await vi.waitFor(() => expect(pos('fm-desktop-icon')).toBe('24px,189px'));
    expect(pos('rb-desktop-icon')).toBe('24px,301px');
    for (const id of HIDDEN) document.getElementById(id).hidden = false;
    await vi.waitFor(() => expect(pos('fm-desktop-icon')).toBe('24px,413px'));
    expect(pos('vm-desktop-icon')).toBe('24px,301px');
    expect(document.getElementById('vm-desktop-icon')._draggableBound).toBe(true); // it can be dragged once shown
  });

  it('are not held in the free spots the first layout gave them before the account was known', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    Object.defineProperty(window, 'innerHeight', { value: 768, configurable: true });
    desktop([]);
    initDraggableDesktopIcons();
    // on a low screen Drive Health and the display icon do not fit under the others and take the
    // second column's first rows, so Photos and Videos are drawn lower
    expect(pos('photos-desktop-icon')).not.toBe('180px,77px');
    for (const id of HIDDEN) document.getElementById(id).hidden = true;
    await vi.waitFor(() => expect(pos('photos-desktop-icon')).toBe('180px,77px'));
    expect(pos('videos-desktop-icon')).toBe('180px,189px');
    expect(saved()['photos-desktop-icon']).toEqual({ left: 180, top: 77 }); // its default, not where it was drawn
  });

  it('never push an icon the person placed off its spot with their own default slot', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    // File Explorer was put where App Center's default slot is; App Center has no spot saved yet
    const placed = { left: 24, top: 189 };
    localStorage.setItem(STORE, JSON.stringify(stampGrid({ 'fm-desktop-icon': { ...placed } })));
    desktop([]);
    initDraggableDesktopIcons();
    const first = IDS.map(pos);
    expect(pos('fm-desktop-icon')).toBe('24px,189px');
    expect(pos('containers-desktop-icon')).not.toBe('24px,189px'); // it went to a free slot
    const savedFirst = saved();
    /** @type {any} */ (window).refreshDesktopIconPositions(); // the next layout
    expect(IDS.map(pos)).toEqual(first);
    /** @type {any} */ (window).refreshDesktopIconPositions();
    expect(IDS.map(pos)).toEqual(first);
    desktop([]); // a reload: drawn again from what was saved
    initDraggableDesktopIcons();
    expect(IDS.map(pos)).toEqual(first);
    expect(saved()).toEqual(savedFirst);
    expect(saved()['fm-desktop-icon']).toEqual(placed);
  });

  it('are left out when someone aligns the icons to the grid, and keep their spots', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    localStorage.setItem(STORE, JSON.stringify(stampGrid({ 'vm-desktop-icon': { left: 584, top: 413 } })));
    desktop();
    initDraggableDesktopIcons();
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function () {
      const left = parseInt(this.style.left, 10) || 0;
      const top = parseInt(this.style.top, 10) || 0;
      return /** @type {DOMRect} */ ({ left, top, width: 90, height: 90, right: left + 90, bottom: top + 90 });
    });
    /** @type {any} */ (window).alignDesktopGrid();
    expect(saved()['vm-desktop-icon']).toEqual({ left: 584, top: 413 });
    expect(saved()['containers-desktop-icon']).toBeUndefined();
    expect(saved()['fm-desktop-icon']).toEqual({ left: 24, top: 189 });
  });
});

describe('Photos and Videos on the phone launcher', () => {
  it('have tiles beside Files, which open the apps as their desktop icons do', async () => {
    const { TILES, launcherHtml } = await import('../components/phone-shell.js');
    const routes = TILES().map(([r]) => r);
    expect(routes.slice(0, 4)).toEqual(['files', 'photos', 'videos', 'apps']);
    const { ROUTES } = await import('../router.js');
    const opened = vi.fn();
    const off = KibotoEventBus.on('app:open', opened);
    try {
      ROUTES.photos();
      ROUTES.videos();
    } finally {
      if (typeof off === 'function') off();
      else KibotoEventBus.off('app:open', opened);
    }
    expect(opened.mock.calls.map((c) => c[0])).toEqual([{ id: 'photos' }, { id: 'videos' }]);
    document.body.innerHTML = launcherHtml();
    expect(document.querySelector('[data-phone-open="photos"] use').getAttribute('href')).toBe('#i-camera');
    expect(document.querySelector('[data-phone-open="videos"] use').getAttribute('href')).toBe('#i-video');
  });

  it('show only for the roles that may open them', async () => {
    const { launcherHtml } = await import('../components/phone-shell.js');
    const { hideUnusable } = await import('../route-access.js');
    document.body.innerHTML = launcherHtml();
    hideUnusable(document, { scopes: ['containers:read'] });
    expect(document.querySelector('[data-phone-open="photos"]').hidden).toBe(true);
    expect(document.querySelector('[data-phone-open="videos"]').hidden).toBe(true);
    hideUnusable(document, { scopes: ['shares:read'] });
    expect(document.querySelector('[data-phone-open="photos"]').hidden).toBe(false);
    expect(document.querySelector('[data-phone-open="videos"]').hidden).toBe(false);
  });
});

describe('the next refresh (instant refresh, boot-hints.js)', () => {
  beforeEach(() => {
    localStorage.setItem('kiboto_desktop_owner', 'u-den');
    localStorage.removeItem('kiboto_boot_hints');
  });

  it('is told where the icons were drawn and which were hidden', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    const { readHints } = await import('../boot-hints.js');
    desktop();
    initDraggableDesktopIcons();
    const hints = readHints();
    expect(hints.at['fm-desktop-icon']).toEqual([24, 189]);
    expect(hints.at['vm-desktop-icon']).toBeUndefined();
    expect(hints.hide).toEqual([...HIDDEN].sort());
    expect([hints.w, hints.h]).toEqual([1600, 1000]);
  });

  it('keeps the icons hidden last time out of the layout until the account is known', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: 'u-den', hide: ['vm-desktop-icon'] }));
    document.head.insertAdjacentHTML('beforeend', '<style id="kiboto-icons-early-style"></style>');
    desktop([]); // nothing marked hidden yet: the rights are not read
    initDraggableDesktopIcons();
    expect(pos('fm-desktop-icon')).toBe('24px,301px'); // where it was drawn, the VM icon out of the way
    KibotoEventBus.emit('session:user', { id: 'u-den' });
    expect(document.getElementById('kiboto-icons-early-style')).toBeNull();
    expect(pos('fm-desktop-icon')).toBe('24px,413px'); // the account sees the VM icon: it takes its place
  });
});
