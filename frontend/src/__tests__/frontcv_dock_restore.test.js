// Minimize a window, click its Dock icon: it comes back, in front (frontcv-c). DockManager.restore
// set the window's display and then took it off again, so an app whose own sheet hides its window
// until it is opened (Front panel, Activity, Jobs, My apps, Notification settings) stayed hidden.
import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
});

const { DockManager, KNOWN_APPS } = await import('../components/dock.js');
const { KibotoEventBus } = await import('../event-bus.js');

const OWNER = { id: 'u1', role_id: 'superadmin', display_name: 'Sam', scopes: ['*'], ai: { chat: true } };
const dockItem = (id) =>
  document.querySelector(`#os-dock .dock-item[data-window-id="${id}"]`) ||
  // File Explorer's windows share one dock icon
  (id.startsWith('fm') ? document.querySelector('#os-dock .dock-item[data-window-id="fm"]') : null);
const shown = (el) => getComputedStyle(el).display !== 'none' && !el.classList.contains('window-minimized');

/** A window as the apps draw theirs: an .os-window their sheet hides until it is opened. */
function appWindow(id) {
  const win = document.createElement('div');
  win.id = `${id}-test-window`;
  win.className = `os-window ${id === 'fm' ? 'file-manager-window' : ''}`;
  win.innerHTML = '<div class="os-window-header"><button class="win-btn min-btn" type="button">-</button></div>';
  document.body.appendChild(win);
  win.style.display = 'flex';
  return win;
}

/** The app's own minimize button: hides the window as every app's hide() does, then the dock. */
function minimizeOwn(win, id) {
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  DockManager.minimize(id);
}

beforeEach(() => {
  document.head.innerHTML = '<style>.os-window, .mgmt-app-window { display: none; }</style>';
  document.body.innerHTML =
    '<div id="os-dock-container" class="os-dock-container dock-pos-bottom"><div id="os-dock" class="os-dock"></div></div>';
  DockManager.windows = {};
  DockManager.activeId = null;
  KibotoEventBus.emit('session:user', OWNER);
});

// every app the Dock can show (dock/apps.js KNOWN_APPS), and the Notification settings window
const APPS = [...Object.keys(KNOWN_APPS), 'notif-settings'];

describe('minimize, then the Dock icon brings the window back', () => {
  it.each(APPS)('%s', (id) => {
    const win = appWindow(id);
    DockManager.register(id, win, '#i-screen', id);
    expect(shown(win)).toBe(true);
    minimizeOwn(win, id);
    expect(shown(win)).toBe(false);
    const item = dockItem(id);
    expect(item, `a dock icon for ${id}`).toBeTruthy();
    /** @type {HTMLElement} */ (item).click();
    expect(DockManager.windows[id].minimized).toBe(false);
    expect(shown(win)).toBe(true);
    expect(win.classList.contains('open')).toBe(true);
    expect(DockManager.activeId).toBe(id); // in front: the dock marks it as the active window
  });

  it('a window inside an overlay (Settings) shows by its own sheet again', () => {
    const overlay = document.createElement('div');
    overlay.id = 'management-modal-overlay';
    overlay.className = 'smart-modal-backdrop';
    overlay.innerHTML = '<div id="management-window" class="mgmt-app-window" style="display:flex"></div>';
    document.body.appendChild(overlay);
    document.head.insertAdjacentHTML('beforeend', '<style>#management-window { display: flex; }</style>');
    const inner = /** @type {HTMLElement} */ (document.getElementById('management-window'));
    DockManager.register('management', overlay, '#i-settings', 'Settings');
    DockManager.minimize('management');
    expect(shown(inner)).toBe(false);
    /** @type {HTMLElement} */ (dockItem('management')).click();
    expect(shown(overlay)).toBe(true);
    expect(inner.style.display).toBe(''); // the inline "none" the minimize set is gone
    expect(shown(inner)).toBe(true);
  });

  it('Home brings back every minimized window the same way', () => {
    const a = appWindow('activity');
    const j = appWindow('jobs');
    DockManager.register('activity', a, '#i-shield', 'Activity');
    DockManager.register('jobs', j, '#i-jobs', 'Jobs');
    DockManager.toggleDesktop();
    expect([shown(a), shown(j)]).toEqual([false, false]);
    DockManager.toggleDesktop();
    expect([shown(a), shown(j)]).toEqual([true, true]);
  });
});
