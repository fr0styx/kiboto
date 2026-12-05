/**
 * Where the Activity app opens from: Spotlight, Settings → Security → Activity, the #/security/activity
 * link, and a desktop shortcut or dock pin the person adds. It is on nobody's desktop or dock by default.
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn().mockResolvedValue({}), post: vi.fn().mockResolvedValue({}) },
  auth: { getToken: () => 'test-token' },
  ApiError: class ApiError extends Error {},
}));
const openActivityApp = vi.fn();
vi.mock('../components/activity-app.js', () => ({ openActivityApp }));
vi.mock('../components/dock/dock-manager.js', () => ({
  DockManager: { windows: {}, register: vi.fn(), restore: vi.fn(), pinApp: vi.fn(), togglePin: vi.fn() },
}));

const { KNOWN_APPS, showDockItemContextMenu } = await import('../components/dock/apps.js');
const { DockManager } = await import('../components/dock/dock-manager.js');
const { KibotoEventBus } = await import('../event-bus.js');
const { ROUTES } = await import('../router.js');
const { renderActivityLink } = await import('../components/activity-log.js');
const shortcuts = await import('../components/desktop-shortcuts.js');
const { initSpotlight, openSpotlight, filterSpotlightResults, loadSpotlightPages } =
  await import('../components/spotlight.js');

const SRC = path.resolve(__dirname, '..');

beforeEach(() => {
  localStorage.clear();
  openActivityApp.mockClear();
  vi.mocked(DockManager.pinApp).mockClear();
  vi.mocked(DockManager.togglePin).mockClear();
});
afterEach(() => {
  document.body.innerHTML = '';
});

describe('Activity in the app registry', () => {
  it('is a known app with its own icon and title, opening the Activity window', async () => {
    expect(KNOWN_APPS.activity.icon).toBe('#i-activity');
    expect(KNOWN_APPS.activity.getTitle()).toBe('Activity');
    await KNOWN_APPS.activity.launch({ view: 'mine' });
    expect(openActivityApp).toHaveBeenCalledWith({ view: 'mine' });
    await KNOWN_APPS.activity.launch(null);
    expect(openActivityApp).toHaveBeenLastCalledWith({});
  });

  it('opens from app:open, as a desktop icon or a link would', async () => {
    KibotoEventBus.emit('app:open', { id: 'activity' });
    await vi.waitFor(() => expect(openActivityApp).toHaveBeenCalled());
  });

  it('logs when its module cannot load', async () => {
    const err = vi.spyOn(console, 'error').mockImplementation(() => {});
    openActivityApp.mockImplementationOnce(() => {
      throw new Error('offline');
    });
    await KNOWN_APPS.activity.launch();
    expect(err).toHaveBeenCalledWith('Could not open Activity:', expect.any(Error));
    err.mockRestore();
  });

  it("is put in nobody's dock when they sign in, whatever their role", () => {
    for (const user of [
      { username: 'ann', role_id: 'admin', scopes: ['*'] },
      { username: 'otto', role_id: 'auditor', scopes: ['system:view', 'audit:read'] },
      { username: 'mira', role_id: 'member', scopes: ['shares:read', 'system:view'] },
    ])
      KibotoEventBus.emit('session:user', user);
    expect(DockManager.pinApp).not.toHaveBeenCalledWith('activity');
  });

  it('has no desktop icon of its own: not in the page, not among the default icons', () => {
    const index = fs.readFileSync(path.join(SRC, '..', 'index.html'), 'utf8');
    expect(index).toContain('<symbol id="i-activity"'); // the icon is in the sprite
    expect(index).not.toMatch(/data-app="activity"|activity-app-desktop-icon/);
    const icons = fs.readFileSync(path.join(SRC, 'components', 'dock', 'desktop-icons.js'), 'utf8');
    expect(icons).not.toContain('activity-app-desktop-icon');
    expect(shortcuts.getCustomShortcuts()).toEqual([]);
  });

  it('can be pinned to the dock from its dock item, like any app', () => {
    showDockItemContextMenu(100, 400, 'activity', 'Activity', false, true, []);
    const pin = document.getElementById('dock-ctx-pin');
    expect(pin?.textContent).toContain('Pin to Dock');
    pin.click();
    expect(DockManager.togglePin).toHaveBeenCalledWith('activity');
  });
});

describe('Activity as a desktop shortcut the person adds', () => {
  it('is offered in Add a desktop shortcut and opens the app, not a Settings page', async () => {
    const def = shortcuts.SYSTEM_SHORTCUTS.find((s) => s.id === 'activity-app-desktop-icon');
    expect(def).toMatchObject({ app: 'activity', icon: '#i-activity', name: 'Activity' });
    document.body.innerHTML = '<div id="desktop-icons-container"></div>';
    shortcuts.openAddDesktopShortcutModal();
    const btn = /** @type {HTMLElement} */ (
      document.querySelector('.shortcut-toggle-btn[data-shortcut-id="activity-app-desktop-icon"]')
    );
    btn.click();
    const stored = shortcuts.getCustomShortcuts().find((s) => s.id === 'activity-app-desktop-icon');
    expect(stored).toMatchObject({ app: 'activity', name: 'Activity' });
    const open = vi.fn();
    window.openManagementSection = open;
    document.getElementById('activity-app-desktop-icon')?.click();
    await vi.waitFor(() => expect(openActivityApp).toHaveBeenCalled());
    expect(open).not.toHaveBeenCalled();
    delete window.openManagementSection;
    shortcuts._resetShortcutsForTesting();
  });
});

describe('Activity in Spotlight and links', () => {
  it('Spotlight finds it and opens it', async () => {
    initSpotlight();
    openSpotlight();
    await loadSpotlightPages(); // the matcher Start's search shares loads on first use
    filterSpotlightResults('activity');
    const hit = [...document.querySelectorAll('#spotlight-results .spotlight-result-item')].find((el) =>
      el.textContent.includes('Your sign-ins and changes')
    );
    expect(hit).toBeTruthy();
    /** @type {HTMLElement} */ (hit).click();
    await vi.waitFor(() => expect(openActivityApp).toHaveBeenCalled());
  });

  it('#/security/activity opens the app', async () => {
    ROUTES['security/activity']();
    await vi.waitFor(() => expect(openActivityApp).toHaveBeenCalled());
  });
});

describe('Settings → Security → Activity', () => {
  it('is a card that opens the Activity app', async () => {
    document.body.innerHTML = '<div id="activity-log-mount" hidden></div>';
    const host = renderActivityLink();
    expect(host?.hidden).toBe(false);
    expect(host?.textContent).toContain('Activity');
    const open = /** @type {HTMLElement} */ (host?.querySelector('[data-actapp-open]'));
    expect(open.textContent).toContain('Open Activity');
    open.click();
    await vi.waitFor(() => expect(openActivityApp).toHaveBeenCalled());
  });

  it('draws nothing without its place', () => {
    expect(renderActivityLink(null)).toBeNull();
  });
});
