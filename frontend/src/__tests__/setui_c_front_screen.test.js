// The Front screen app (setui-c): Start lists it only on a machine with a front display Kiboto can
// drive; without one search still finds it and says there is none, and choosing it says so again.
// It has no desktop icon anywhere: not in the page, not offered by Start, and a saved layout or
// shortcut list that still names it drops it once.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

vi.mock('../components/file-manager.js', () => ({ searchFiles: vi.fn() }));
vi.mock('../components/auth.js', () => ({ lockDesktop: vi.fn(), switchUser: vi.fn(), logout: vi.fn() }));
vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, apiFetch: vi.fn(), setSessionUserProvider: vi.fn() };
});

const here = dirname(fileURLToPath(import.meta.url));
const { APPS, APP_GROUPS, appById } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const model = await import('../components/start/start-model.js');
const panel = await import('../components/start/start-panel.js');

const OWNER = { id: 'u1', role_id: 'share_user', display_name: 'Sam', scopes: ['*'], ai: { chat: true } };
const gate = (lcd) => ({ user: OWNER, canOpen, hasScope, hasLcd: () => lcd });

describe('Start and search', () => {
  it('lists the Front screen app only where a front display can be driven', () => {
    const ids = (lcd) => model.visibleApps(APPS, gate(lcd)).map((a) => a.id);
    expect(ids(true)).toContain('console');
    expect(ids(false)).not.toContain('console');
  });

  it('without a front display, search still finds it and says there is none', () => {
    const say = vi.fn();
    const [item] = model.absentItems(APPS, gate(false), say);
    expect(item).toMatchObject({ key: 'console', listed: false, absent: true });
    expect(item.sub).toBe('This machine has no front display.');
    expect(item.label()).toBe('Front screen, This machine has no front display.');
    item.open();
    expect(say).toHaveBeenCalledWith('This machine has no front display.');
    expect(model.absentItems(APPS, gate(true), say)).toEqual([]); // listed as usual there
  });

  describe('in the Start panel', () => {
    let opened;
    const toast = vi.fn();
    const ctx = () => ({
      button: document.getElementById('kb-start-btn'),
      apps: APPS,
      groups: APP_GROUPS,
      user: () => OWNER,
      canOpen,
      hasScope,
      hasLcd: () => false,
      open: (id) => opened.push(id),
      pinDock: vi.fn(),
      isDockPinned: () => false,
      canPinDock: () => true,
      addToDesktop: vi.fn(),
      toast,
    });
    window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
    beforeEach(() => {
      panel.close();
      localStorage.clear();
      opened = [];
      toast.mockClear();
      document.body.innerHTML =
        '<div id="os-dock-container" class="os-dock-container dock-pos-bottom"><div id="os-dock"><button id="kb-start-btn" class="dock-item">Start</button></div></div>';
      document.getElementById('kb-start')?.remove();
    });
    afterEach(() => panel.close());

    it('finds it with the sentence, opens nothing, and does not count it as an app hidden from Start', () => {
      panel.toggleStart(ctx(), { opener: document.getElementById('kb-start-btn') });
      expect(document.querySelector('.kb-start-hint')).toBeNull(); // "1 app is hidden from Start" would be wrong
      const input = /** @type {HTMLInputElement} */ (document.getElementById('kb-start-search'));
      input.value = 'front screen';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      const opt = /** @type {HTMLElement} */ (document.querySelector('#kb-start-results [role="option"]'));
      expect(opt.textContent).toContain('This machine has no front display.');
      opt.click();
      expect(opened).toEqual([]);
      expect(toast).toHaveBeenCalledWith('This machine has no front display.', 'info');
    });
  });
});

describe('no desktop icon', () => {
  it('is not in the page, and the registry offers none', () => {
    const page = readFileSync(join(here, '../../index.html'), 'utf8');
    expect(page).not.toContain('id="chassis-desktop-icon"');
    const entry = appById('console');
    expect(entry.desktopIconId).toBeUndefined();
    expect(entry.desktop).toBe(false);
  });

  it('a saved layout and a saved shortcut that name it drop it once', async () => {
    const { POSITIONS_STORAGE_KEY, SHORTCUTS_STORAGE_KEY } = await import('../components/desktop-shortcuts.js');
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    document.body.innerHTML =
      '<div id="desktop-icons-container"><div class="chassis-hero-box" id="fm-desktop-icon"><span class="icon-text">Files</span></div></div>';
    localStorage.setItem(
      POSITIONS_STORAGE_KEY,
      JSON.stringify({ 'fm-desktop-icon': { left: 24, top: 77 }, 'chassis-desktop-icon': { left: 24, top: 637 } })
    );
    localStorage.setItem(
      SHORTCUTS_STORAGE_KEY,
      JSON.stringify([
        { id: 'start-console-desktop-icon', name: 'Front screen', app: 'console', icon: '#i-screen', svg: true },
        { id: 'start-photos-desktop-icon', name: 'Photos', app: 'photos', icon: '#i-camera', svg: true },
      ])
    );
    initDraggableDesktopIcons();
    const saved = JSON.parse(localStorage.getItem(POSITIONS_STORAGE_KEY) || '{}');
    expect(saved['chassis-desktop-icon']).toBeUndefined();
    expect(saved['fm-desktop-icon']).toBeTruthy();
    const shortcuts = JSON.parse(localStorage.getItem(SHORTCUTS_STORAGE_KEY) || '[]');
    expect(shortcuts.map((s) => s.id)).toEqual(['start-photos-desktop-icon']);
    expect(document.getElementById('start-console-desktop-icon')).toBeNull();
  });
});
