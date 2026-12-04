import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { initDraggableDesktopIcons, DockManager } from '../components/dock.js';
import { initDesktopContextMenu, _resetDesktopContextMenuForTesting } from '../components/desktop-context-menu.js';

// Right-clicking a desktop icon offers to pin its app to the dock, and to unpin it again.
const icon = (id, name, extra = '') =>
  `<div id="${id}" class="chassis-hero-box chassis-desktop-icon" ${extra} style="position:fixed; left:24px; top:77px; width:136px; height:87px;">
     <div class="desktop-icon-label"><span class="icon-text">${name}</span></div>
   </div>`;

function rightClick(id) {
  document
    .getElementById(id)
    .dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 50, clientY: 90 }));
  return document.getElementById('desktop-ctx-menu');
}

describe('Pin to Dock from a desktop icon', () => {
  beforeEach(() => {
    localStorage.clear();
    _resetDesktopContextMenuForTesting();
    document.body.innerHTML = `
      <div id="os-dock-container"><div id="os-dock"></div></div>
      <div id="desktop" class="chassis-workbench-stage" style="width:1200px; height:800px; position:relative;">
        <div id="desktop-icons-container">
          ${icon('management-desktop-icon', 'Settings')}
          ${icon('photos-desktop-icon', 'Photos', 'data-app="photos"')}
          ${icon('rb-desktop-icon', 'Recycle Bin')}
        </div>
      </div>
      <div id="desktop-context-menu" class="desktop-context-menu" style="display:none; position:fixed;"></div>`;
    initDesktopContextMenu();
    initDraggableDesktopIcons();
  });

  afterEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
  });

  it('pins the app the icon opens, then offers to unpin it', () => {
    expect(DockManager.isPinned('photos')).toBe(false);
    let menu = rightClick('photos-desktop-icon');
    const pin = menu.querySelector('#ctx-pin-dock');
    expect(pin?.textContent).toContain('Pin to Dock');
    pin.click();
    expect(DockManager.isPinned('photos')).toBe(true);

    menu = rightClick('photos-desktop-icon');
    const unpin = menu.querySelector('#ctx-pin-dock');
    expect(unpin?.textContent).toContain('Unpin from Dock');
    unpin.click();
    expect(DockManager.isPinned('photos')).toBe(false);
  });

  it('works for the built-in icons too', () => {
    rightClick('management-desktop-icon').querySelector('#ctx-pin-dock').click();
    expect(DockManager.isPinned('management')).toBe(true);
  });

  it('offers no pin for the Recycle Bin, which only opens File Explorer', () => {
    expect(rightClick('rb-desktop-icon').querySelector('#ctx-pin-dock')).toBeNull();
  });
});
