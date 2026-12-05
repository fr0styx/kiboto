// The Start button in the dock (stage 2) and its switch: off (the default), nothing changes — no
// button, the magnifier stays and Ctrl/Cmd+K opens Spotlight. On, Start is the dock's first item, one
// node kept across renders, the magnifier leaves, and Ctrl/Cmd+K opens Start with its search focused.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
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
  spotlight.closeSpotlight();
  localStorage.clear();
  const keep = document.getElementById('spotlight-palette-overlay'); // made once, as on the page
  document.body.innerHTML = dockHtml;
  if (keep) document.body.appendChild(keep);
  document.getElementById('kb-start')?.remove();
  DockManager.windows = {};
});
afterEach(() => panel.close());

describe('switched off (the default)', () => {
  it('draws the dock as before: no Start button, the magnifier stays, Ctrl+K opens Spotlight', () => {
    KibotoEventBus.emit('session:user', OWNER);
    expect(start.startEnabled()).toBe(false);
    expect(start.startDockButton()).toBeNull();
    DockManager.render();
    expect(document.getElementById('kb-start-btn')).toBeNull();
    expect(document.querySelector('.dock-item-spotlight')).not.toBeNull();
    expect(items()[0].getAttribute('aria-label')).toBe('Dashboard Home');
    ctrlK();
    expect(document.getElementById('spotlight-palette-overlay').style.display).toBe('flex');
    expect(document.getElementById('kb-start')).toBeNull();
  });

  it('toggleStart does nothing', async () => {
    expect(await start.toggleStart()).toBe(false);
  });
});

describe('switched on', () => {
  beforeEach(() => localStorage.setItem(start.START_FLAG, '1'));

  it('shows nothing until the account is known, then draws the dock again with the button', () => {
    KibotoEventBus.emit('session:user', null);
    expect(start.startDockButton()).toBeNull();
    const render = vi.spyOn(DockManager, 'render');
    KibotoEventBus.emit('session:user', OWNER);
    expect(render).toHaveBeenCalled();
    render.mockRestore();
  });

  it('is the first dock item and its one tab stop; the magnifier leaves; the same node after each render', () => {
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

  it('Ctrl+K opens Start with the search focused, not Spotlight; again closes it with focus back', async () => {
    KibotoEventBus.emit('session:user', OWNER);
    DockManager.render();
    document.body.insertAdjacentHTML('beforeend', '<button id="here">here</button>');
    document.getElementById('here').focus();
    ctrlK();
    await vi.waitFor(() => expect(document.activeElement?.id).toBe('kb-start-search'));
    expect(document.getElementById('spotlight-palette-overlay').style.display).not.toBe('flex');
    ctrlK();
    await vi.waitFor(() => expect(panel.isOpen()).toBe(false));
    expect(document.activeElement.id).toBe('here');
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
