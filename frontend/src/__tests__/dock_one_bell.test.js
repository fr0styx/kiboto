// The notification settings are the bell's own window: while they are open the dock shows one bell, marked as
// their window (and in front when they are), never a second bell beside it (lookfix-6). The settings module
// (lazy) takes the dock's tile for them out after every redraw, so the dock's first-load code stays as it is.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async () => {
      throw new Error('not here');
    }),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
});
vi.mock('../components/push-card.js', () => ({ renderPushCard: vi.fn(), deviceName: () => '' }));
vi.mock('../management-dom.js', async (orig) => ({ ...(await orig()), ensureManagementDom: vi.fn(async () => {}) }));

const { DockManager } = await import('../components/dock.js');
const { KibotoEventBus } = await import('../event-bus.js');
const settings = await import('../components/notif-center/settings.js');

const OWNER = { id: 'u1', role_id: 'superadmin', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };
const w = /** @type {any} */ (globalThis);
const bells = () =>
  Array.from(document.querySelectorAll('#os-dock .dock-item')).filter((b) => b.querySelector('use[href="#i-bell"]'));
const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  document.body.innerHTML =
    '<div id="os-dock-container" class="os-dock-container dock-pos-bottom"><div id="os-dock" class="os-dock"></div></div>';
  DockManager.windows = {};
  DockManager.activeId = null;
  w.DockManager = DockManager;
  w.kibotoUser = { username: 'sam', role_id: 'superadmin', scopes: ['*'], preferences: {} };
  KibotoEventBus.emit('session:user', OWNER);
  DockManager.render();
});
afterEach(() => {
  document.getElementById(settings.WIN_ID)?.remove();
  delete w.DockManager;
  delete w.kibotoUser;
});

describe('one bell in the dock', () => {
  it('the settings open: still one bell, the bell marked as their window and in front, the count kept', async () => {
    expect(bells()).toHaveLength(1);
    expect(bells()[0].dataset.windowId).toBeUndefined();
    await settings.openNotifSettings();
    DockManager.setActiveId('notif-settings');
    DockManager.render();
    await flush(); // the dock's redraw is seen after it
    expect(bells()).toHaveLength(1);
    const bell = bells()[0];
    expect(bell.classList.contains('dock-notif-btn')).toBe(true);
    expect(bell.dataset.windowId).toBe('notif-settings');
    expect(bell.classList.contains('active-window')).toBe(true);
    expect(document.querySelector('#dock-notif-badge')).not.toBeNull();
  });

  it('another window in front, or the settings put away or closed: the bell is not marked in front', async () => {
    await settings.openNotifSettings();
    DockManager.setActiveId('something-else');
    DockManager.render();
    await flush();
    expect(bells()).toHaveLength(1);
    expect(bells()[0].classList.contains('active-window')).toBe(false);
    DockManager.setActiveId('notif-settings'); // focus moves without a redraw: the dock marks the bell itself
    expect(bells()[0].classList.contains('active-window')).toBe(true);
    DockManager.minimize('notif-settings');
    await flush();
    expect(bells()).toHaveLength(1);
    expect(bells()[0].classList.contains('active-window')).toBe(false);
    DockManager.unregister('notif-settings');
    await flush();
    expect(bells()).toHaveLength(1);
    expect(bells()[0].dataset.windowId).toBeUndefined();
  });

  it('a keyboard user on the tile keeps focus, on the bell, and the bell is the Tab stop', () => {
    const dock = /** @type {HTMLElement} */ (document.getElementById('os-dock'));
    const tile = document.createElement('button');
    tile.className = 'dock-item';
    tile.dataset.windowId = 'notif-settings';
    tile.setAttribute('tabindex', '0');
    const bell = /** @type {HTMLElement} */ (dock.querySelector('.dock-notif-btn'));
    bell.setAttribute('tabindex', '-1');
    bell.before(tile);
    tile.focus();
    settings.oneBell(dock);
    expect(tile.isConnected).toBe(false);
    expect(document.activeElement).toBe(bell);
    expect(bell.getAttribute('tabindex')).toBe('0');
    settings.oneBell(dock); // nothing to take out: nothing changes
    expect(bells()).toHaveLength(1);
    settings.oneBell(null);
  });
});
