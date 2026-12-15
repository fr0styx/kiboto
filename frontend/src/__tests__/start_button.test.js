// The Start button in the dock, on for everyone: Start is the dock's first item, one node kept across
// renders, there is no magnifier (Start's search is the one search), and Ctrl/Cmd+K opens Start with
// its search focused. A switch left in a browser from the trial changes nothing.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return {
    api,
    default: api,
    apiFetch: vi.fn(),
    setSessionUserProvider: vi.fn(),
    auth: { getToken: () => 't', getUser: () => null },
  };
});

const { DockManager } = await import('../components/dock.js');
const { KibotoEventBus } = await import('../event-bus.js');
const start = await import('../components/start/start-button.js');
const panel = await import('../components/start/start-panel.js');
const spotlight = await import('../components/spotlight.js');

const OWNER = { id: 'u1', role_id: 'superadmin', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };
const dockHtml =
  '<div id="os-dock-container" class="os-dock-container dock-pos-bottom"><div id="os-dock" class="os-dock"></div></div>';
const items = () => Array.from(document.querySelectorAll('#os-dock .dock-item'));
spotlight.initSpotlight();
const ctrlK = () =>
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true, cancelable: true }));

beforeEach(() => {
  panel.close();
  localStorage.clear();
  document.body.innerHTML = dockHtml;
  document.getElementById('kb-start')?.remove();
  DockManager.windows = {};
});
afterEach(() => panel.close());

describe('on for everyone', () => {
  it('a switch left in the browser from the trial changes nothing: the button is there, no magnifier', () => {
    localStorage.setItem('kiboto_start_v1', '0');
    KibotoEventBus.emit('session:user', OWNER);
    DockManager.render();
    expect(items()[0].id).toBe('kb-start-btn');
    expect(document.querySelector('.dock-item-spotlight')).toBeNull();
    expect(document.getElementById('spotlight-palette-overlay')).toBeNull();
  });

  it('openSpotlight(words) opens Start with them', async () => {
    KibotoEventBus.emit('session:user', OWNER);
    spotlight.openSpotlight('backup');
    await vi.waitFor(() => expect(panel.isOpen()).toBe(true));
    expect(/** @type {HTMLInputElement} */ (document.getElementById('kb-start-search')).value).toBe('backup');
  });
});

describe('the button', () => {
  it('shows nothing until the account is known, then draws the dock again with the button', () => {
    KibotoEventBus.emit('session:user', null);
    expect(start.startDockButton()).toBeNull();
    const render = vi.spyOn(DockManager, 'render');
    KibotoEventBus.emit('session:user', OWNER);
    expect(render).toHaveBeenCalled();
    render.mockRestore();
  });

  it('is in the first dock of a signed-in page, before the account is read (instant refresh)', () => {
    KibotoEventBus.emit('session:user', null);
    document.documentElement.classList.add('has-auth-session');
    try {
      expect(start.startDockButton()?.id).toBe('kb-start-btn');
    } finally {
      document.documentElement.classList.remove('has-auth-session');
    }
  });

  it('is the first dock item and its one tab stop; no magnifier; the same node after each render', () => {
    KibotoEventBus.emit('session:user', OWNER);
    DockManager.render();
    const btn = document.getElementById('kb-start-btn');
    expect(items()[0]).toBe(btn);
    expect(btn.tabIndex).toBe(0);
    expect(btn.getAttribute('aria-label')).toBe('Start');
    expect(btn.getAttribute('aria-controls')).toBe('kb-start');
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    expect(document.querySelector('.dock-item-spotlight')).toBeNull();
    DockManager.render();
    expect(document.getElementById('kb-start-btn')).toBe(btn);
  });

  it('opens on a press, and keeps aria-expanded when the dock draws itself again', async () => {
    KibotoEventBus.emit('session:user', OWNER);
    DockManager.render();
    const btn = document.getElementById('kb-start-btn');
    btn.dispatchEvent(new Event('pointerenter')); // starts loading the panel
    btn.click();
    await vi.waitFor(() => expect(panel.isOpen()).toBe(true));
    DockManager.render();
    expect(document.getElementById('kb-start-btn').getAttribute('aria-expanded')).toBe('true');
    btn.click();
    await vi.waitFor(() => expect(panel.isOpen()).toBe(false));
  });

  it('Ctrl+K opens Start with the search focused; again closes it with focus back', async () => {
    KibotoEventBus.emit('session:user', OWNER);
    DockManager.render();
    document.body.insertAdjacentHTML('beforeend', '<button id="here">here</button>');
    document.getElementById('here').focus();
    ctrlK();
    await vi.waitFor(() => expect(document.activeElement?.id).toBe('kb-start-search'));
    ctrlK();
    await vi.waitFor(() => expect(panel.isOpen()).toBe(false));
    expect(document.activeElement.id).toBe('here');
  });

  it('Ctrl+K inside Remote desktop goes to the machine, not to Start (OS9-UI-20)', async () => {
    KibotoEventBus.emit('session:user', OWNER);
    DockManager.render();
    document.body.insertAdjacentHTML('beforeend', '<div class="vm-rdp-screen"><canvas tabindex="0"></canvas></div>');
    const canvas = document.querySelector('.vm-rdp-screen canvas');
    canvas.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true, cancelable: true }));
    const taken = (e) => e.preventDefault(); // Guacamole's keyboard, elsewhere on the page
    document.addEventListener('keydown', taken);
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true, cancelable: true }));
    document.removeEventListener('keydown', taken);
    expect(panel.isOpen()).toBe(false);
    expect(await start.toggleStart({ search: true })).toBe(true); // the queue had no open of its own
  });

  it('Ctrl+K does nothing while a native modal dialog is open', async () => {
    KibotoEventBus.emit('session:user', OWNER);
    DockManager.render();
    document.body.insertAdjacentHTML('beforeend', '<dialog id="dlg" open><button id="in-dlg">ok</button></dialog>');
    const dlg = document.getElementById('dlg');
    const matches = dlg.matches.bind(dlg);
    dlg.matches = (sel) => sel === ':modal' || matches(sel); // opened with showModal() (jsdom has none)
    document.getElementById('in-dlg').focus();
    const opens = [];
    const off = KibotoEventBus.on('start:opened', () => opens.push(1));
    ctrlK();
    // the same queue as the shortcut: once this resolves, the shortcut's own call has run too
    expect(await start.toggleStart({ search: true })).toBe(false);
    off();
    expect(opens).toEqual([]);
    expect(panel.isOpen()).toBe(false);
    expect(document.activeElement.id).toBe('in-dlg');
    dlg.removeAttribute('open');
    ctrlK();
    await vi.waitFor(() => expect(panel.isOpen()).toBe(true));
  });

  it('pins to the dock and adds to the desktop through what the dock hands it', async () => {
    KibotoEventBus.emit('session:user', OWNER);
    DockManager.render();
    const pin = vi.spyOn(DockManager, 'pinApp').mockImplementation(() => {});
    document.body.insertAdjacentHTML('beforeend', '<div id="desktop-icons-container"></div>');
    await start.toggleStart({ search: true });
    const menu = () => {
      document
        .querySelector('[data-nav="all"] .kb-start-tile[data-key="activity"]')
        .dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
      return Array.from(document.querySelectorAll('[role="menuitem"]'));
    };
    window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
    menu()
      .find((b) => b.textContent === 'Pin to Dock')
      .click();
    expect(pin).toHaveBeenCalledWith('activity');
    menu()
      .find((b) => b.textContent === 'Add to desktop')
      .click();
    expect(document.getElementById('start-activity-desktop-icon')).not.toBeNull();
    pin.mockRestore();
  });

  it('opens Files from Start through the dock’s launcher (app:open)', async () => {
    KibotoEventBus.emit('session:user', OWNER);
    const seen = [];
    const off = KibotoEventBus.on('app:open', (d) => seen.push(d.id));
    await start.toggleStart({ search: true });
    const input = document.getElementById('kb-start-search');
    input.value = 'file expl';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    expect(seen).toContain('fm');
    off?.();
  });
});
