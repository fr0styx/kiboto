import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initDraggableDesktopIcons } from '../components/dock/desktop-icons.js';
import { makeDraggable, makeResizable } from '../components/dock/window-drag.js';
import { initSnapAssistFlyout } from '../components/dock/snap-assist.js';

function ptr(type, x, y, extra = {}) {
  const ev = new Event(type, { bubbles: true, cancelable: true });
  Object.assign(ev, { clientX: x, clientY: y, button: 0, pointerId: 1, pointerType: 'mouse', ...extra });
  return ev;
}

describe('desktop icon click reliability & post-right-click window controls', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
    document.body.innerHTML = `
      <div id="desktop-icons-container">
        <div id="rb-desktop-icon" class="chassis-hero-box" style="position:fixed; left:24px; top:525px; width:100px; height:80px;">
          <div class="icon-text">Trash</div>
        </div>
      </div>
      <div id="notes-window" class="os-window notes-window" style="position:fixed; left:120px; top:80px; width:640px; height:480px;">
        <div class="os-window-header">
          <div class="os-window-title">Notes</div>
          <div class="os-window-controls">
            <button type="button" class="win-btn min-btn" data-ntw="min"></button>
            <button type="button" class="win-btn max-btn" data-ntw="max"></button>
            <button type="button" class="win-btn close-btn" data-ntw="close"></button>
          </div>
        </div>
        <div class="nt-shell"><textarea id="nt-body-input"></textarea></div>
        <div class="window-resizer-grip"></div>
      </div>
      <div id="management-window" class="management-window"></div>
    `;
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('opens Trash desktop icon even with 8px pointer jitter during click and recovers cleanly after contextmenu/blur', () => {
    initDraggableDesktopIcons();
    const trash = document.getElementById('rb-desktop-icon');
    const onOpen = vi.fn();
    trash.addEventListener('click', onOpen);

    // Slight 8px pointer drift during click must NOT be swallowed as a drag
    trash.dispatchEvent(ptr('pointerdown', 50, 540));
    document.dispatchEvent(ptr('pointermove', 56, 545)); // hypot ~7.8px <= 10px
    document.dispatchEvent(ptr('pointerup', 56, 545));
    trash.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    expect(onOpen).toHaveBeenCalledTimes(1);

    // Interrupted drag (contextmenu fires mid-drag) cleans up immediately so next click works
    trash.dispatchEvent(ptr('pointerdown', 50, 540));
    document.dispatchEvent(ptr('pointermove', 80, 540)); // > 10px drag
    expect(trash.classList.contains('dragging')).toBe(true);
    window.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    expect(trash.classList.contains('dragging')).toBe(false);

    trash.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    expect(onOpen).toHaveBeenCalledTimes(2);
  });

  it('does not open #desktop-ctx-menu on right-click inside Settings (.management-window) or Notes (.os-window)', () => {
    initDraggableDesktopIcons();
    const ctx = document.getElementById('desktop-ctx-menu');
    const mgmt = document.getElementById('management-window');
    const notesBody = document.getElementById('nt-body-input');

    mgmt.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    expect(ctx.style.display).toBe('none');

    notesBody.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    expect(ctx.style.display).toBe('none');
  });

  it('releases window drag/resize capture on contextmenu/blur and never hijacks .os-window-controls clicks', () => {
    const win = document.getElementById('notes-window');
    const header = win.querySelector('.os-window-header');
    const controls = win.querySelector('.os-window-controls');
    const resizer = win.querySelector('.window-resizer-grip');
    const closeBtn = win.querySelector('.close-btn');

    const releaseHeaderCap = vi.fn();
    header.setPointerCapture = vi.fn();
    header.hasPointerCapture = vi.fn(() => true);
    header.releasePointerCapture = releaseHeaderCap;

    const releaseResizeCap = vi.fn();
    resizer.setPointerCapture = vi.fn();
    resizer.hasPointerCapture = vi.fn(() => true);
    resizer.releasePointerCapture = releaseResizeCap;

    makeDraggable(win, header, 'notes');
    makeResizable(win, resizer, 'notes');

    // Clicking inside .os-window-controls container never starts a drag or captures pointer
    controls.dispatchEvent(ptr('pointerdown', 600, 90));
    expect(header.setPointerCapture).not.toHaveBeenCalled();

    // Drag interrupted by contextmenu tears down cleanly and releases pointer capture
    header.dispatchEvent(ptr('pointerdown', 200, 90));
    window.dispatchEvent(ptr('pointermove', 230, 110));
    expect(win.classList.contains('window-dragging')).toBe(true);
    window.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    expect(win.classList.contains('window-dragging')).toBe(false);
    expect(releaseHeaderCap).toHaveBeenCalledWith(1);

    // Resize interrupted by blur tears down cleanly and releases pointer capture
    resizer.dispatchEvent(ptr('pointerdown', 750, 550));
    expect(win.classList.contains('window-resizing')).toBe(true);
    window.dispatchEvent(new Event('blur'));
    expect(win.classList.contains('window-resizing')).toBe(false);
    expect(releaseResizeCap).toHaveBeenCalledWith(1);

    // Close button still fires normally afterwards
    const onClose = vi.fn();
    closeBtn.addEventListener('click', onClose);
    closeBtn.click();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('dismisses #snap-assist-flyout immediately on contextmenu and window blur', () => {
    vi.useFakeTimers();
    initSnapAssistFlyout({
      applyWindowSnap: vi.fn(),
      keyboardFocused: () => false,
      resolveCanonicalWindowId: () => 'notes',
    });
    const maxBtn = document.querySelector('.win-btn.max-btn');
    const flyout = document.getElementById('snap-assist-flyout');

    maxBtn.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    vi.advanceTimersByTime(200);
    expect(flyout.classList.contains('visible')).toBe(true);

    document.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true }));
    expect(flyout.classList.contains('visible')).toBe(false);

    maxBtn.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    vi.advanceTimersByTime(200);
    expect(flyout.classList.contains('visible')).toBe(true);

    window.dispatchEvent(new Event('blur'));
    expect(flyout.classList.contains('visible')).toBe(false);
    vi.useRealTimers();
  });
});
