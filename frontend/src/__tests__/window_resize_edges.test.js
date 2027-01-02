import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { makeDraggable } from '../components/dock/window-drag.js';
import { applyWindowSnap, restoreWindowSnap } from '../components/dock/snap.js';
import { applySavedBounds, loadSavedWindowBounds, saveWindowBounds } from '../components/dock/window-state.js';

function pointer(target, type, x, y, id = 1) {
  const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y });
  Object.defineProperty(event, 'pointerId', { value: id });
  target.dispatchEvent(event);
}

let win, header, cleanup;
const edge = (side) => win.querySelector('[data-edge="' + side + '"]');
beforeEach(() => {
  vi.stubGlobal('innerWidth', 1280);
  vi.stubGlobal('innerHeight', 900);
  localStorage.clear();
  document.body.innerHTML =
    '<div class="os-window" style="width:600px;height:450px;min-width:380px;min-height:300px;resize:both"><header></header></div>';
  win = document.querySelector('.os-window');
  header = win.firstElementChild;
  win.getBoundingClientRect = () => {
    const s = win.style;
    const width = parseFloat(s.width);
    const height = parseFloat(s.height);
    const left = s.left === 'auto' ? innerWidth - parseFloat(s.right) - width : parseFloat(s.left) || 200;
    const top = s.top === 'auto' ? innerHeight - parseFloat(s.bottom) - height : parseFloat(s.top) || 150;
    return { left, top, width, height, right: left + width, bottom: top + height };
  };
  cleanup = makeDraggable(win, header, 'notes');
});
afterEach(() => {
  cleanup();
  document.body.replaceChildren();
  document.body.className = '';
  localStorage.clear();
  vi.unstubAllGlobals();
});

it.each([
  ['left', 240, 150, 560, 450],
  ['right', 200, 150, 640, 450],
  ['top', 200, 180, 600, 420],
  ['bottom', 200, 150, 600, 480],
])('pins the other three edges and saves the %s resize', (side, left, top, width, height) => {
  pointer(edge(side), 'pointerdown', 300, 300);
  expect(document.body.classList.contains('kb-window-resizing')).toBe(true);
  pointer(window, 'pointermove', 340, 330);
  pointer(window, 'pointerup', 340, 330);
  expect(win.getBoundingClientRect()).toMatchObject({ left, top, width, height });
  expect(loadSavedWindowBounds().notes).toMatchObject({ left, top, width, height });
  expect(win.style.transform).toBe('none');
  expect(document.body.classList.contains('kb-window-interacting')).toBe(false);
});

it('honours the minimum and desktop limits without moving the opposite edge', () => {
  pointer(edge('left'), 'pointerdown', 200, 350);
  pointer(window, 'pointermove', 900, 350);
  pointer(window, 'pointerup', 900, 350);
  expect(win.getBoundingClientRect()).toMatchObject({ right: 800, width: 380 });
  pointer(edge('top'), 'pointerdown', 500, 150);
  pointer(window, 'pointermove', 500, -900);
  window.dispatchEvent(new Event('blur'));
  expect(win.getBoundingClientRect()).toMatchObject({ top: 48, bottom: 600 });
  expect(document.body.style.userSelect).toBe('');
});

it('ignores unrelated pointers, cleans up gestures and never duplicates handles', () => {
  makeDraggable(win, header, 'notes');
  expect(win.querySelectorAll('.kb-resize-edge')).toHaveLength(4);
  pointer(edge('right'), 'pointerdown', 800, 400);
  pointer(window, 'pointermove', 830, 405, 2);
  pointer(window, 'pointerup', 830, 405, 2);
  expect(win.classList.contains('window-resizing')).toBe(true);
  pointer(window, 'pointercancel', 800, 400);
  expect(win.style.width).toBe('600px');
  expect(win.style.left).toBe('');
  pointer(edge('left'), 'pointerdown', 200, 400);
  cleanup();
  expect(document.body.classList.contains('kb-window-interacting')).toBe(false);
  expect(win.querySelector('.kb-resize-edge')).toBeNull();
});

it.each(['maximized', 'is-maximized', 'snapped', 'phone-shell', 'compact', 'ci-embedded', 'vmx-dlg'])(
  'does not resize in %s mode',
  (mode) => {
    if (mode === 'compact') vi.stubGlobal('innerWidth', 390);
    else if (mode === 'snapped') win.dataset.snapped = 'left';
    else if (mode === 'phone-shell') document.body.classList.add(mode);
    else win.classList.add(mode);
    pointer(edge('top'), 'pointerdown', 500, 150);
    expect(document.body.classList.contains('kb-window-interacting')).toBe(false);
  }
);

it('keeps the previous floating bounds if Escape hides a picker during resize', () => {
  pointer(edge('right'), 'pointerdown', 800, 400);
  pointer(window, 'pointermove', 840, 400);
  pointer(window, 'pointerup', 840, 400);
  const saved = loadSavedWindowBounds().notes;
  pointer(edge('left'), 'pointerdown', 200, 400);
  pointer(window, 'pointermove', 250, 400);
  document.addEventListener(
    'keydown',
    () => {
      win.parentElement.style.display = 'none';
    },
    { once: true }
  );
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  win.getBoundingClientRect = () => new DOMRect();
  pointer(window, 'pointerup', 250, 400);
  document.body.style.removeProperty('display');
  expect(loadSavedWindowBounds().notes).toEqual(saved);
  expect(win.style.width).toBe('640px');
  expect(document.body.classList.contains('kb-window-interacting')).toBe(false);
});

it.each(['ci-embedded', 'maximized', 'hidden'])('does not commit when the window becomes %s mid-drag', (mode) => {
  const saved = loadSavedWindowBounds().notes;
  pointer(edge('right'), 'pointerdown', 800, 400);
  pointer(window, 'pointermove', 850, 400);
  if (mode === 'hidden') win.getBoundingClientRect = () => new DOMRect();
  else win.classList.add(mode);
  pointer(window, 'pointerup', 850, 400);
  expect(loadSavedWindowBounds().notes).toEqual(saved);
  expect(win.style.width).toBe('600px');
});

it('restores the resized rectangle after maximize, even when the older size was cached', () => {
  win.dataset.preferredRect = JSON.stringify({ left: 200, top: 150, width: 600, height: 450 });
  win._preSnapWidth = '600px';
  win._preSnapHeight = '450px';
  pointer(edge('left'), 'pointerdown', 200, 300);
  pointer(window, 'pointermove', 255, 310);
  pointer(window, 'pointerup', 255, 310);
  applyWindowSnap(win, 'maximize', 'notes');
  restoreWindowSnap(win, 'notes');
  expect(win.getBoundingClientRect()).toMatchObject({ left: 255, top: 150, width: 545, height: 450 });
});

it.each(['vm-console', 'stack-inspector'])('remembers a move after restoring %s from the dock', (id) => {
  cleanup();
  win.dataset.windowId = id;
  cleanup = makeDraggable(win, header, id);
  saveWindowBounds(id, { left: 200, top: 150, width: 600, height: 450 });
  applySavedBounds(win, id);
  pointer(header, 'pointerdown', 300, 160);
  pointer(window, 'pointermove', 375, 215);
  pointer(window, 'pointerup', 375, 215);
  applyWindowSnap(win, 'maximize', id);
  restoreWindowSnap(win, id);
  expect(win.getBoundingClientRect()).toMatchObject({ left: 275, top: 205, width: 600, height: 450 });
});

it.each(['vm-console', 'stack-inspector'])('remembers a native corner resize after restoring %s', (id) => {
  cleanup();
  win.dataset.windowId = id;
  let notify;
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(fn) {
        notify = fn;
      }
      observe() {}
      disconnect() {}
    }
  );
  cleanup = makeDraggable(win, header, id);
  saveWindowBounds(id, { left: 200, top: 150, width: 600, height: 450 });
  applySavedBounds(win, id);
  win.style.width = '720px';
  win.style.height = '510px';
  notify();
  // Maximize before the debounced write of the new dimensions.
  applyWindowSnap(win, 'maximize', id);
  restoreWindowSnap(win, id);
  expect(win.getBoundingClientRect()).toMatchObject({ left: 200, top: 150, width: 720, height: 510 });
});

it('ignores maximized dialog chrome and releases capture on compact transition', () => {
  win.dataset.chromeMax = '1';
  pointer(edge('right'), 'pointerdown', 800, 400);
  expect(win.classList.contains('window-resizing')).toBe(false);
  delete win.dataset.chromeMax;
  pointer(edge('right'), 'pointerdown', 800, 400);
  pointer(window, 'pointermove', 700, 400);
  vi.stubGlobal('innerWidth', 390);
  pointer(window, 'pointermove', 300, 400);
  expect(win.classList.contains('window-resizing')).toBe(false);
  expect(win.style.width).toBe('600px');
});

it.each(['maximized', 'embedded'])('never persists %s dimensions, even from a delayed resize callback', (mode) => {
  cleanup();
  vi.useFakeTimers();
  try {
    let notify = () => {};
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(fn) {
          notify = fn;
        }
        observe() {}
        disconnect() {}
      }
    );
    cleanup = makeDraggable(win, header, 'notes');
    pointer(edge('right'), 'pointerdown', 800, 400);
    pointer(window, 'pointermove', 840, 400);
    pointer(window, 'pointerup', 840, 400);
    notify();
    if (mode === 'embedded') win.classList.add('ci-embedded');
    else win.dataset.chromeMax = '1';
    win.style.width = '1100px';
    win.style.height = '780px';
    vi.advanceTimersByTime(300);
    notify();
    vi.advanceTimersByTime(300);
    expect(loadSavedWindowBounds().notes).toMatchObject({ width: 640, height: 450 });
    delete win.dataset.chromeMax;
    win.classList.remove('ci-embedded');
    // The last native corner notification can arrive before the browser releases the grip.
    win.classList.add('window-resizing');
    win.style.width = '710px';
    notify();
    win.classList.remove('window-resizing');
    pointer(window, 'pointerup', 910, 600);
    vi.advanceTimersByTime(300);
    expect(loadSavedWindowBounds().notes.width).toBe(710);
  } finally {
    vi.useRealTimers();
  }
});

it.each(['vm-console-standalone', 'vm-console-direct'])('leaves %s out of floating resize tracking', (mode) => {
  cleanup();
  win.id = 'vm-console-window';
  if (mode === 'vm-console-direct') document.body.classList.add(mode);
  else win.classList.add(mode);
  const observe = vi.fn();
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe = observe;
      disconnect() {}
    }
  );
  cleanup = makeDraggable(win, header, 'vm-console') || (() => {});
  expect(edge('right')).toBeNull();
  expect(observe).not.toHaveBeenCalled();
});

it('restores the stack inspector to its resized position after a title-button maximize', async () => {
  const { initStackModal } = await import('../components/stack-modal.js');
  initStackModal();
  const stack = document.getElementById('stack-inspector-window');
  const size = { width: '740px', height: '530px', left: '147px', top: '98px' };
  Object.assign(stack.style, size);
  const button = document.getElementById('stack-max-btn');
  button.click();
  expect(stack.style.width).not.toBe(size.width);
  document.getElementById('stack-inspector-header').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
  expect(stack.dataset.snapped).toBeFalsy();
  for (const [key, value] of Object.entries(size)) expect(stack.style[key]).toBe(value);
  stack._cleanupDraggable?.();
});

it('locks edge drags while VM Console is maximized and allows them after restore', async () => {
  const { openVmConsole } = await import('../components/vm/console.js');
  openVmConsole('lxc-lab', 'lab', 'gui', { light: 'lab', permit: async () => null });
  const vm = document.getElementById('vm-console-window');
  vm.style.resize = 'both';
  const button = document.getElementById('vm-console-max');
  const grip = vm.querySelector('[data-edge="right"]');
  vm.getBoundingClientRect = () => new DOMRect(130, 100, parseFloat(vm.style.width), parseFloat(vm.style.height));
  pointer(grip, 'pointerdown', 1010, 350);
  pointer(window, 'pointermove', 970, 350);
  pointer(window, 'pointerup', 970, 350);
  expect(vm.style.width).toBe('840px');
  button.click();
  const maximizedWidth = vm.style.width;
  // Dock restore reapplies the saved bounds after minimizing.
  applySavedBounds(vm, 'vm-console');
  expect(vm.style.width).toBe(maximizedWidth);
  pointer(grip, 'pointerdown', 900, 350);
  expect(vm.classList.contains('window-resizing')).toBe(false);
  button.click();
  expect(vm.style.width).toBe('840px');
  pointer(grip, 'pointerdown', 900, 350);
  expect(vm.classList.contains('window-resizing')).toBe(true);
  pointer(window, 'pointerup', 900, 350);
  vm._cleanupDraggable?.();
});
