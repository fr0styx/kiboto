/**
 * Windows open before a reload come back after it: a virtual machine's console and remote desktop
 * with the machine they showed, a window whose code still loads is not dropped by a save meanwhile,
 * one saved minimised is minimised once it opens, and a dialog bound to its caller is not saved.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import folderBrowserSrc from '../folder-browser.js?raw';
import editModalSrc from '../components/vm/edit-modal.js?raw';
import stackModalSrc from '../components/stack-modal.js?raw';
import dockerSrc from '../components/management/docker.js?raw';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
});
vi.mock('../components/vm-manager.js', () => ({
  initVmManager: vi.fn(),
  openVmConsole: vi.fn(),
  openIsoManagerModal: vi.fn(),
}));
vi.mock('../components/vm/remote-desktop.js', () => ({ openRemoteDesktop: vi.fn(async () => null) }));

const { DockManager } = await import('../components/dock/dock-manager.js');
const { KNOWN_APPS } = await import('../components/dock/apps.js');
const { OPEN_WINDOWS_KEY, restoreOpenWindowsState, saveOpenWindowsState, setWindowRestorationComplete, windowSession } =
  await import('../components/dock/window-state.js');
const { KibotoEventBus } = await import('../event-bus.js');
const vmManager = await import('../components/vm-manager.js');
const rdp = await import('../components/vm/remote-desktop.js');

const stored = () => JSON.parse(localStorage.getItem(OPEN_WINDOWS_KEY) || '{"windows":{}}');
const saveList = (windows) => localStorage.setItem(OPEN_WINDOWS_KEY, JSON.stringify({ windows }));
const el = (id) => {
  const d = document.createElement('div');
  d.id = id;
  document.body.appendChild(d);
  return d;
};

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  sessionStorage.clear();
  document.body.innerHTML =
    '<div id="os-dock-container" class="dock-pos-bottom"><div id="os-dock" class="os-dock active"></div></div>';
  DockManager.windows = {};
  windowSession.resetForTesting(); // each test is a page of its own
  setWindowRestorationComplete(true);
});
afterEach(() => {
  DockManager.windows = {};
  KibotoEventBus.emit('auth:logout'); // drops what is still waited for
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

describe("a virtual machine's screen after a reload", () => {
  it('the console is saved with its machine and reopened for it', async () => {
    const win = el('vm-console-window');
    Object.assign(win, { _vmId: 'vm-7', _vmName: 'Den' });
    DockManager.register('vm-console', win, '#i-vm', 'Console: Den');
    expect(stored().windows['vm-console'].vmData).toEqual({ vmId: 'vm-7', vmName: 'Den' });

    DockManager.windows = {}; // the reload
    document.body.removeChild(win);
    restoreOpenWindowsState();
    await vi.waitFor(() => expect(vmManager.openVmConsole).toHaveBeenCalledWith('vm-7', 'Den', 'gui'));
    expect(vmManager.initVmManager).toHaveBeenCalled();
  });

  it('the remote desktop comes back with its sign-in form for the same machine', async () => {
    const win = el('vm-rdp-window');
    win.dataset.vmId = 'vm-9';
    win.dataset.vmName = 'Office';
    DockManager.register('vm-rdp', win, '#i-vm', 'Remote desktop: Office');
    expect(stored().windows['vm-rdp'].vmData).toEqual({ vmId: 'vm-9', vmName: 'Office' });

    DockManager.windows = {};
    restoreOpenWindowsState();
    await vi.waitFor(() => expect(rdp.openRemoteDesktop).toHaveBeenCalledWith({ id: 'vm-9', name: 'Office' }));
  });

  it('a saved console without its machine opens nothing, and neither do the dock or Start', async () => {
    saveList({ 'vm-console': { open: true } });
    restoreOpenWindowsState();
    await expect(KNOWN_APPS['vm-console'].launch()).resolves.toBeUndefined();
    await expect(KNOWN_APPS['vm-rdp'].launch()).resolves.toBeUndefined();
    expect(vmManager.openVmConsole).not.toHaveBeenCalled();
    expect(KNOWN_APPS['vm-console'].fromClosed).toBe(false);
    expect(KNOWN_APPS['vm-rdp'].fromClosed).toBe(false);
  });

  it('the ISO library comes back', async () => {
    saveList({ 'vm-iso-manager': { open: true } });
    restoreOpenWindowsState();
    await vi.waitFor(() => expect(vmManager.openIsoManagerModal).toHaveBeenCalledWith('catalog'));
  });
});

describe('a dialog bound to its caller', () => {
  it('is not saved with the open windows', () => {
    DockManager.register('modal-vm-create', el('modal-vm-create'), '#i-vm', 'Create');
    DockManager.forgetOnReload('modal-vm-create');
    expect(stored().windows).not.toHaveProperty('modal-vm-create');
    DockManager.forgetOnReload('not-open'); // nothing to mark
  });

  it('each one says so right where it registers', () => {
    expect(folderBrowserSrc).toContain("forgetOnReload?.('fb')");
    expect(editModalSrc).toContain("forgetOnReload?.('modal-vm-edit')");
    expect(stackModalSrc).toContain("forgetOnReload?.('stack-inspector')");
    expect(dockerSrc).toContain("forgetOnReload?.('app-deploy')");
  });
});

describe('a window whose code still loads', () => {
  it('stays in the saved list across a save until it opens; closed, it goes', async () => {
    const launch = vi.spyOn(KNOWN_APPS.photos, 'launch').mockImplementation(() => undefined);
    saveList({ photos: { open: true, minimized: false } });
    await restoreOpenWindowsState();
    expect(launch).toHaveBeenCalled();
    DockManager.register('console', el('console-window'), '#i-terminal', 'Console'); // another window saves
    expect(stored().windows.photos).toEqual({ open: true, minimized: false });
    vi.advanceTimersByTime(250); // the re-save after a restore
    expect(stored().windows.photos).toBeTruthy();

    DockManager.register('photos', el('photos-window'), '#i-photo', 'Photos');
    window.dispatchEvent(new Event('pointerdown'));
    DockManager.unregister('photos'); // the person closes it
    expect(stored().windows).not.toHaveProperty('photos');
  });

  it('is dropped once it has not opened for a while (a chunk that failed to load)', async () => {
    vi.spyOn(KNOWN_APPS.photos, 'launch').mockImplementation(() => undefined);
    saveList({ photos: { open: true, minimized: false } });
    await restoreOpenWindowsState();
    saveOpenWindowsState();
    expect(stored().windows).toHaveProperty('photos');
    vi.advanceTimersByTime(20001);
    window.dispatchEvent(new Event('pointerdown')); // the person changes something
    saveOpenWindowsState();
    expect(stored().windows).not.toHaveProperty('photos');
  });

  it('saved minimised, registers a lazy stub without eagerly launching its chunk until restored', async () => {
    const launchSpy = vi.spyOn(KNOWN_APPS.photos, 'launch').mockImplementation(() => {
      DockManager.register('photos', el('photos-window'), '#i-photo', 'Photos');
    });
    saveList({ photos: { open: true, minimized: true } });
    await restoreOpenWindowsState();
    vi.advanceTimersByTime(500);
    expect(launchSpy).not.toHaveBeenCalled();
    expect(DockManager.windows.photos.lazyStub).toBe(true);
    expect(DockManager.windows.photos.el).toBeNull();
    expect(DockManager.windows.photos.minimized).toBe(true);
    expect(stored().windows.photos.minimized).toBe(true);

    await DockManager.restore('photos');
    expect(launchSpy).toHaveBeenCalledTimes(1);
    expect(DockManager.windows.photos.lazyStub).toBe(false);
    expect(DockManager.windows.photos.minimized).toBe(false);
  });
});
