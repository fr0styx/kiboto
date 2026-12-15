/** The header's menus (filescv-a, the boards FilesHome/FilesFolder; before: Files 3, design B's View
 *  and More): "New ▾" and the folder's own ▾ press the original buttons, which stay out of sight. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { installToolbarMenus, menuItems, openMenu } from '../components/fm-toolbar-menus.js';

function win() {
  document.body.innerHTML = `<div id="w"><div class="fm-toolbar">
    <button class="fm-back-btn"></button><button class="fm-fwd-btn"></button><button class="fm-up-btn"></button>
    <div class="fm-path-container"></div><button class="fm-refresh-btn"></button>
    <button class="fm-ai-search-toggle"></button><button class="fm-new-folder-btn"></button><button class="fm-new-file-btn"></button>
    <button class="fm-new-win-btn"></button><button class="fm-organize-btn" style="display:none"></button>
    <button class="fm-upload-btn"></button>
    <div class="fm-view-mode-group"><button class="fm-btn-view-list active"></button><button class="fm-btn-view-compact"></button><button class="fm-btn-view-icon"></button>
    <button class="fm-btn-hidden" aria-pressed="false"></button></div>
    <button class="fm-details-btn" aria-pressed="true"></button><button class="fm-settings-btn"></button></div></div>`;
  return /** @type {HTMLElement} */ (document.getElementById('w'));
}

describe('the header menus (filescv-a)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('puts New before Upload and the folder menu after the path; the buttons it presses go out of sight', () => {
    const w = win();
    const r = installToolbarMenus(w);
    expect(r?.new.textContent).toBe('New');
    expect(r?.new.getAttribute('aria-haspopup')).toBe('menu');
    expect(w.querySelector('.fm-upload-btn')?.previousElementSibling).toBe(r?.new);
    expect(w.querySelector('.fm-path-container')?.nextElementSibling).toBe(r?.folder);
    expect(r?.folder.getAttribute('aria-label')).toBe('This folder: view and more');
    for (const sel of [
      '.fm-new-folder-btn',
      '.fm-new-file-btn',
      '.fm-refresh-btn',
      '.fm-up-btn',
      '.fm-btn-view-icon',
    ]) {
      expect(w.querySelector(sel)?.classList.contains('fm-moved')).toBe(true);
    }
    // what the header shows itself stays: Back, Forward, Upload, the details panel and the gear
    for (const sel of ['.fm-back-btn', '.fm-fwd-btn', '.fm-upload-btn', '.fm-details-btn', '.fm-settings-btn']) {
      expect(w.querySelector(sel)?.classList.contains('fm-moved')).toBe(false);
    }
    expect(installToolbarMenus(w)).toBeNull(); // once
    expect(installToolbarMenus(null)).toBeNull();
    expect(menuItems('new').map((i) => i.sel)).toEqual([
      '.fm-new-folder-btn',
      '.fm-new-file-btn',
      '.fm-photo-import-btn',
      '.fm-new-tab-btn',
      '.fm-new-win-btn',
    ]);
    expect(menuItems('folder').map((i) => i.sel)).not.toContain('.fm-details-btn'); // it has its own button
  });

  it('the folder menu shows the current choices and presses the original button', () => {
    const w = win();
    const { folder } = /** @type {any} */ (installToolbarMenus(w));
    const icon = vi.fn();
    w.querySelector('.fm-btn-view-icon')?.addEventListener('click', icon);
    folder.click();
    const items = [...w.querySelectorAll('.fm-menu-item')];
    expect(items.map((i) => i.textContent?.replace('✓', ''))).toEqual([
      'Refresh',
      'Go up',
      'List',
      'Compact list',
      'Icons',
      'Show hidden items',
      'AI search',
    ]);
    expect(items[2].getAttribute('aria-checked')).toBe('true');
    expect(items[5].getAttribute('role')).toBe('menuitemcheckbox');
    expect(folder.getAttribute('aria-expanded')).toBe('true');
    /** @type {HTMLButtonElement} */ (items[4]).click();
    expect(icon).toHaveBeenCalled();
    expect(w.querySelector('.fm-menu')).toBeNull();
  });

  it('New leaves out what is hidden, closes on Escape, outside click or a second press', () => {
    const w = win();
    const { new: added } = /** @type {any} */ (installToolbarMenus(w));
    added.click();
    const texts = [...w.querySelectorAll('.fm-menu-item')].map((i) => i.textContent);
    expect(texts).toEqual(['New folder', 'New text file', 'New window']);
    const menu = /** @type {HTMLElement} */ (w.querySelector('.fm-menu'));
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }));
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(w.querySelector('.fm-menu')).toBeNull();
    added.click();
    document.body.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(w.querySelector('.fm-menu')).toBeNull();
    const bar = /** @type {HTMLElement} */ (w.querySelector('.fm-toolbar'));
    expect(openMenu(bar, added, 'new')).not.toBeNull();
    expect(openMenu(bar, added, 'new')).toBeNull(); // second press closes
  });
});
