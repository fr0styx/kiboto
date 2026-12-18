/**
 * One id per app (Start menu stage 1b): Drive Health is 'drive-health' everywhere, a pin or shortcut
 * stored as 'smart' still reads as Drive Health (the stored value stays, so an older Kiboto reads it
 * too), the diagnostics pop-up has an id of its own, the dead Personalization entry is gone, virtual
 * machines open their window from every launcher, and the dock keeps only pins that open again.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
});

const { DockManager } = await import('../components/dock/dock-manager.js');
const { KNOWN_APPS, canPin, showDockItemContextMenu } = await import('../components/dock/apps.js');
const { restoreOpenWindowsState, OPEN_WINDOWS_KEY } = await import('../components/dock/window-state.js');
const { DOCK_PINNED_KEY } = await import('../components/dock/notifications.js');
const { APP_ALIASES, canonicalAppId, appById } = await import('../app-registry.js');
const { ROUTES } = await import('../router.js');
const { KibotoEventBus } = await import('../event-bus.js');

const stored = () => JSON.parse(localStorage.getItem(DOCK_PINNED_KEY) || '[]');
const pins = (list) => localStorage.setItem(DOCK_PINNED_KEY, JSON.stringify(list));
const dockIds = () => [...document.querySelectorAll('#os-dock .dock-item')].map((b) => b.dataset.windowId);

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  document.body.innerHTML =
    '<div id="os-dock-container" class="dock-pos-bottom"><div id="os-dock" class="os-dock active"></div></div>';
  DockManager.windows = {};
});
afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe("Drive Health's one id", () => {
  it("reads a stored 'smart' as Drive Health, and leaves the stored value as it was", () => {
    expect(APP_ALIASES).toEqual({ smart: 'drive-health' });
    expect(canonicalAppId('smart')).toBe('drive-health');
    expect(canonicalAppId('fm')).toBe('fm');
    expect(appById('smart')?.id).toBe('drive-health');
    pins(['smart', 'photos']);
    expect(DockManager.getPinnedApps()).toEqual(['drive-health', 'photos']);
    expect(DockManager.isPinned('drive-health')).toBe(true);
    expect(DockManager.isPinned('smart')).toBe(true);
    expect(stored()).toEqual(['smart', 'photos']); // reading never rewrites (rollback-safe)
  });

  it('a pinned Drive Health is one dock icon, closed or running, and opens Drive Health', () => {
    pins(['smart', 'drive-health']);
    expect(DockManager.getPinnedApps()).toEqual(['drive-health']); // both stored forms: one pin
    DockManager.render();
    expect(dockIds().filter((id) => id === 'drive-health')).toHaveLength(1);
    expect(dockIds()).not.toContain('smart');
    const opened = vi.fn();
    KibotoEventBus.on('modal:smart:open', opened);
    /** @type {HTMLElement} */ (document.querySelector('[data-window-id="drive-health"]')).click();
    expect(opened).toHaveBeenCalled();
    KibotoEventBus.off('modal:smart:open', opened);
  });

  it('pinning stores the real id; unpinning takes every stored form away', () => {
    vi.spyOn(DockManager, 'render').mockImplementation(() => {});
    DockManager.pinApp('smart');
    expect(stored()).toEqual(['drive-health']);
    DockManager.pinApp('drive-health'); // already there: nothing added
    expect(stored()).toEqual(['drive-health']);
    pins(['smart', 'fm', 'drive-health']);
    DockManager.unpinApp('drive-health');
    expect(stored()).toEqual(['fm']);
    DockManager.unpinApp('nothing-pinned'); // nothing happens
    expect(stored()).toEqual(['fm']);
  });

  it("a desktop shortcut saved with 'smart' opens Drive Health", () => {
    const opened = vi.fn();
    KibotoEventBus.on('modal:smart:open', opened);
    KibotoEventBus.emit('app:open', { id: 'smart' });
    expect(opened).toHaveBeenCalled();
    KibotoEventBus.off('modal:smart:open', opened);
  });

  it("an open diagnostics pop-up saved as 'smart' never comes back as Drive Health; Drive Health itself does", async () => {
    const opened = vi.fn();
    KibotoEventBus.on('modal:smart:open', opened);
    localStorage.setItem(
      OPEN_WINDOWS_KEY,
      JSON.stringify({ windows: { smart: { open: true, devName: 'sda' }, diagnostics: { open: true } } })
    );
    await restoreOpenWindowsState();
    expect(opened).not.toHaveBeenCalled();
    localStorage.setItem(OPEN_WINDOWS_KEY, JSON.stringify({ windows: { 'drive-health': { open: true } } }));
    sessionStorage.clear();
    await restoreOpenWindowsState();
    expect(opened).toHaveBeenCalledTimes(1);
    KibotoEventBus.off('modal:smart:open', opened);
  });
});

describe('what the dock keeps', () => {
  it('the dead Personalization entry is gone (its places are under Settings, Appearance)', () => {
    expect(KNOWN_APPS).not.toHaveProperty('personalization');
    pins(['personalization', 'fm']);
    DockManager.render();
    expect(dockIds()).not.toContain('personalization');
  });

  it('a pin is offered only for what opens again from closed', () => {
    expect(canPin('drive-health')).toBe(true);
    expect(canPin('smart')).toBe(true);
    expect(canPin('jobs')).toBe(true); // it came back with nothing to open: now it reopens
    expect(canPin('container-inspector')).toBe(false); // it shows one container
    expect(canPin('app-deploy')).toBe(false);
    expect(canPin('vm-console')).toBe(false); // one machine's screen
    showDockItemContextMenu(10, 10, 'vm-console', 'Console', false, true);
    expect(document.getElementById('dock-ctx-pin')).toBeNull();
    showDockItemContextMenu(10, 10, 'vm-console', 'Console', true, true); // an old pin can still go
    expect(document.getElementById('dock-ctx-pin')).not.toBeNull();
    showDockItemContextMenu(10, 10, 'jobs', 'Jobs', false, true);
    expect(document.getElementById('dock-ctx-pin')).not.toBeNull();
  });

  it('every File Explorer window pins File Explorer', () => {
    const toggle = vi.spyOn(DockManager, 'togglePin').mockImplementation(() => {});
    showDockItemContextMenu(10, 10, 'file-manager-window', 'File Explorer', false, true, []);
    /** @type {HTMLElement} */ (document.getElementById('dock-ctx-pin')).click();
    expect(toggle).toHaveBeenCalledWith('fm');
  });

  it('a stored pin of a window that cannot reopen draws no dead icon; one that can is drawn closed', () => {
    pins(['container-inspector', 'app-deploy', 'jobs', 'cloud-remote']);
    DockManager.render();
    expect(dockIds()).not.toContain('container-inspector');
    expect(dockIds()).not.toContain('app-deploy');
    expect(dockIds()).toContain('jobs');
    expect(dockIds()).toContain('cloud-remote');
    const w = /** @type {any} */ (window);
    w.openJobsCentre = vi.fn();
    /** @type {HTMLElement} */ (document.querySelector('[data-window-id="jobs"]')).click();
    expect(w.openJobsCentre).toHaveBeenCalled();
    delete w.openJobsCentre;
  });

  it('the diagnostics pop-up closes through its own button under its own id', () => {
    document.body.insertAdjacentHTML('beforeend', '<button id="smart-modal-close"></button>');
    const click = vi.fn();
    document.getElementById('smart-modal-close')?.addEventListener('click', click);
    DockManager.closeWindow('diagnostics');
    expect(click).toHaveBeenCalled();
  });
});

describe('virtual machines: one place', () => {
  it('#/vms (the phone tile, Spotlight, links in alerts) opens the VM window, as the desktop icon does', () => {
    const w = /** @type {any} */ (window);
    w.openVmManager = vi.fn();
    w.openManagementSection = vi.fn();
    ROUTES.vms();
    expect(w.openVmManager).toHaveBeenCalled();
    expect(w.openManagementSection).not.toHaveBeenCalled();
    delete w.openVmManager;
    delete w.openManagementSection;
  });
});
