// The dock redraws whenever a window opens, closes or changes; a keyboard user on a dock button keeps
// focus through it (it used to drop to the page, so the next Enter did nothing).
import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
});

const { DockManager } = await import('../components/dock.js');
const { KibotoEventBus } = await import('../event-bus.js');

const OWNER = { id: 'u1', role_id: 'superadmin', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };
const items = () => Array.from(document.querySelectorAll('#os-dock .dock-item'));

beforeEach(() => {
  document.body.innerHTML =
    '<div id="os-dock-container" class="os-dock-container dock-pos-bottom"><div id="os-dock" class="os-dock"></div></div>';
  DockManager.windows = {};
  KibotoEventBus.emit('session:user', OWNER);
  DockManager.render();
});

describe('the dock keeps keyboard focus when it redraws', () => {
  it('the Start button keeps focus', () => {
    const btn = document.getElementById('kb-start-btn');
    btn.focus();
    DockManager.render();
    expect(document.activeElement).toBe(btn);
    expect(btn.tabIndex).toBe(0);
  });

  it('a rebuilt button (the bell) gets focus back, and is the one tab stop', () => {
    document.querySelector('.dock-notif-btn').focus();
    DockManager.render();
    const bell = document.querySelector('.dock-notif-btn');
    expect(document.activeElement).toBe(bell);
    expect(bell.tabIndex).toBe(0);
    expect(items().filter((b) => b.tabIndex === 0)).toEqual([bell]);
  });

  it("an open window's button gets focus back by its window", () => {
    const win = document.createElement('div');
    win.id = 'file-manager-window';
    win.className = 'os-window';
    document.body.appendChild(win);
    DockManager.register('file-manager-window', win, 'folder', 'File Explorer');
    DockManager.render();
    const first = items().find((b) => b.getAttribute('data-window-id'));
    expect(first).toBeTruthy();
    const id = first.getAttribute('data-window-id');
    first.focus();
    DockManager.render();
    expect(document.activeElement.getAttribute('data-window-id')).toBe(id);
  });

  it('nothing in the dock had focus: the redraw takes none, and Start stays the tab stop', () => {
    const outside = document.createElement('input');
    document.body.appendChild(outside);
    outside.focus();
    DockManager.render();
    expect(document.activeElement).toBe(outside);
    expect(document.getElementById('kb-start-btn').tabIndex).toBe(0);
  });
});
