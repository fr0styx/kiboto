import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import diagnostics from '../windows/smart-dialog.html?raw';
import folderBrowser from '../windows/folder-browser.html?raw';
import { makeDraggable } from '../components/dock/window-drag.js';
import { applyWindowSnap, getSnapGeometry, restoreWindowSnap } from '../components/dock/snap.js';
import {
  applySavedBounds,
  loadSavedWindowBounds,
  saveWindowBounds,
  windowSession,
} from '../components/dock/window-state.js';

function pointer(target, type, x, y, id = 1) {
  const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y });
  Object.defineProperty(event, 'pointerId', { value: id });
  target.dispatchEvent(event);
}

function stubRect(el, defaults = { left: 200, top: 150, width: 600, height: 450 }) {
  el.getBoundingClientRect = () => {
    const s = el.style;
    const width = parseFloat(s.width) || defaults.width;
    const height = parseFloat(s.height) || defaults.height;
    const left = s.left === 'auto' ? innerWidth - parseFloat(s.right) - width : parseFloat(s.left) || defaults.left;
    const top = s.top === 'auto' ? innerHeight - parseFloat(s.bottom) - height : parseFloat(s.top) || defaults.top;
    return { left, top, width, height, right: left + width, bottom: top + height };
  };
}

function unwrapDesktopMedia(css) {
  const marker = '@media (min-width: 769px) {';
  let out = '';
  let i = 0;
  while (i < css.length) {
    const at = css.indexOf(marker, i);
    if (at === -1) {
      out += css.slice(i);
      break;
    }
    out += css.slice(i, at);
    let depth = 1;
    let j = at + marker.length;
    while (j < css.length && depth > 0) {
      if (css[j] === '{') depth += 1;
      else if (css[j] === '}') depth -= 1;
      j += 1;
    }
    out += css.slice(at + marker.length, j - 1);
    i = j;
  }
  return out;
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
  stubRect(win);
  cleanup = makeDraggable(win, header, 'notes');
});
afterEach(() => {
  cleanup?.();
  document.querySelectorAll('style[data-test-css]').forEach((el) => el.remove());
  document.body.replaceChildren();
  document.body.className = '';
  localStorage.clear();
  vi.restoreAllMocks();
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

it('unclamps snapped smart-modal windows across CSS cascade and inline stack-picker limits', async () => {
  const readCss = (name) => readFileSync(resolve(process.cwd(), 'frontend/src/styles', name), 'utf8');
  const resizeCss = readCss('28-spotlight-resize.css');
  expect(resizeCss).toMatch(
    /@media\s*\(min-width:\s*769px\)[\s\S]*body:not\(\.mobile-mode,\s*\.phone-shell\)[\s\S]*\.smart-modal-window[\s\S]*\[data-snapped\]:not\(\[data-snapped=""\]\)/
  );

  const style = document.createElement('style');
  style.dataset.testCss = '1';
  style.textContent = [
    readCss('12-cloud-remote.css'),
    readCss('20-backup-buttons.css'),
    unwrapDesktopMedia(resizeCss),
    readCss('63-start-page.css'),
    readCss('65-index-markup.css'),
    readCss('65-container-inspector.css'),
    readCss('66-docker-dialogs.css'),
    readCss('68-vm-dialogs.css'),
    readCss('70-stack-inspector.css'),
  ].join('\n');
  document.head.appendChild(style);

  const cases = [
    ['smart-modal-overlay', '', 'smart-modal-window'],
    [
      'container-inspector-overlay',
      'container-inspector-window',
      'smart-modal-window container-inspector-window ci-window',
    ],
    ['stack-inspector-overlay', 'stack-inspector-window', 'smart-modal-window stack-inspector-window stk-size'],
    ['app-deploy-modal-overlay', 'app-deploy-modal-window', 'smart-modal-window app-deploy-window dkd-size'],
    ['event-detail-modal-overlay', '', 'smart-modal-window event-detail-window ixedmo-div1'],
    ['folder-browser-modal', '', 'smart-modal-window fbm-size'],
    ['modal-vm-snapshots', '', 'smart-modal-window vm-modal-window vmsn-col'],
  ];

  for (const [overlayId, winId, cls] of cases) {
    const overlay = document.createElement('div');
    overlay.id = overlayId;
    const modal = document.createElement('div');
    if (winId) modal.id = winId;
    modal.className = cls;
    overlay.appendChild(modal);
    document.body.appendChild(overlay);

    expect(getComputedStyle(modal).maxWidth).not.toBe('none');
    expect(getComputedStyle(modal).maxHeight).not.toBe('none');

    for (const zone of ['maximize', 'left']) {
      modal.dataset.snapped = zone;
      expect(getComputedStyle(modal).maxWidth).toBe('none');
      expect(getComputedStyle(modal).maxHeight).toBe('none');
    }

    document.body.classList.add('mobile-mode');
    expect(getComputedStyle(modal).maxWidth).not.toBe('none');
    document.body.classList.remove('mobile-mode');

    document.body.classList.add('phone-shell');
    expect(getComputedStyle(modal).maxWidth).not.toBe('none');
    document.body.classList.remove('phone-shell');

    modal.dataset.snapped = '';
    expect(getComputedStyle(modal).maxWidth).not.toBe('none');
  }

  const copyToast = document.createElement('div');
  copyToast.id = 'copy-toast';
  copyToast.className = 'smart-modal-window';
  copyToast.dataset.snapped = 'maximize';
  document.body.appendChild(copyToast);
  expect(getComputedStyle(copyToast).maxWidth).not.toBe('none');

  const { openStackPickerModal } = await import('../components/stack-modal.js');
  await openStackPickerModal([]);
  const picker = document.getElementById('stack-picker-window');
  stubRect(picker, { left: 200, top: 140, width: 620, height: 500 });
  expect(picker.style.maxWidth).toBe('95vw');
  expect(picker.style.maxHeight).toBe('86vh');

  const maxGeom = getSnapGeometry('maximize');
  applyWindowSnap(picker, 'maximize', 'stack-picker');
  expect(picker.style.maxWidth).toBe('none');
  expect(picker.style.maxHeight).toBe('none');
  expect(picker.style.width).toBe(`${maxGeom.width}px`);
  expect(picker.style.height).toBe(`${maxGeom.height}px`);

  applyWindowSnap(picker, 'left', 'stack-picker');
  expect(picker.style.maxWidth).toBe('none');
  expect(picker.style.maxHeight).toBe('none');

  restoreWindowSnap(picker, 'stack-picker');
  expect(picker.style.maxWidth).toBe('95vw');
  expect(picker.style.maxHeight).toBe('86vh');

  applyWindowSnap(picker, 'maximize', 'stack-picker');
  const pickerHdr = picker.querySelector('.smart-modal-header');
  pointer(pickerHdr, 'pointerdown', 400, 60);
  pointer(window, 'pointermove', 460, 140);
  pointer(window, 'pointerup', 460, 140);
  expect(picker.style.maxWidth).toBe('95vw');
  expect(picker.style.maxHeight).toBe('86vh');

  // Restoring saved maximized bounds on a fresh inline-clamped picker also releases max-width/height.
  applyWindowSnap(picker, 'maximize', 'stack-picker');
  const freshPicker = document.createElement('div');
  freshPicker.style.cssText = 'width: 620px; max-width: 95vw; max-height: 86vh;';
  applySavedBounds(freshPicker, 'stack-picker');
  expect(freshPicker.dataset.snapped).toBe('maximize');
  expect(freshPicker.style.maxWidth).toBe('none');
  expect(freshPicker.style.maxHeight).toBe('none');

  picker._cleanupDraggable?.();
});

it('resizes, maximizes, and dock-restores Diagnostics via diagnostics/smart alias without stranding snap state', async () => {
  cleanup();
  expect(windowSession.canonicalWindowId('smart-modal-window')).toBe('smart');
  expect(windowSession.canonicalWindowId('diagnostics')).toBe('smart');
  expect(windowSession.canonicalWindowId('fb')).toBe('folder-browser');

  document.body.innerHTML = diagnostics;
  const { ensureSmartDom } = await import('../modals.js');
  await ensureSmartDom();
  const overlay = document.getElementById('smart-modal-overlay');
  overlay.classList.add('open');
  win = overlay.querySelector('.smart-modal-window');
  win.style.resize = 'both';
  header = win.querySelector('.smart-modal-header');
  stubRect(win, { left: 200, top: 150, width: 620, height: 600 });
  cleanup = makeDraggable(win, header, 'smart');
  expect(Array.from(win.querySelectorAll(':scope > .kb-resize-edge'), (el) => el.dataset.edge)).toEqual([
    'left',
    'right',
    'top',
    'bottom',
  ]);

  pointer(edge('right'), 'pointerdown', 820, 400);
  expect(win.classList.contains('window-resizing')).toBe(true);
  pointer(window, 'pointermove', 880, 400);
  pointer(window, 'pointerup', 880, 400);
  expect(win.style.width).toBe('680px');
  expect(loadSavedWindowBounds().smart).toMatchObject({ left: 200, top: 150, width: 680, height: 600 });

  // Simulate Dock restore after minimize while floating.
  win.style.width = '500px';
  win.style.height = '420px';
  applySavedBounds(win, 'diagnostics');
  expect(win.style.width).toBe('680px');
  expect(win.style.height).toBe('600px');

  const maxGeom = getSnapGeometry('maximize');
  const maximize = document.getElementById('smart-modal-max');
  maximize.click();
  expect(win.dataset.snapped).toBe('maximize');
  expect(win.style.width).toBe(`${maxGeom.width}px`);
  expect(win.style.height).toBe(`${maxGeom.height}px`);

  // Dock restore while maximized preserves maximized bounds and keeps edge drag locked.
  win.style.width = '500px';
  win.dataset.snapped = '';
  applySavedBounds(win, 'diagnostics');
  expect(win.dataset.snapped).toBe('maximize');
  expect(win.style.width).toBe(`${maxGeom.width}px`);
  expect(win.style.height).toBe(`${maxGeom.height}px`);
  pointer(edge('right'), 'pointerdown', 900, 350);
  expect(win.classList.contains('window-resizing')).toBe(false);

  // Restore returns to resized floating dimensions and clears any stale snap state on Dock restore.
  maximize.click();
  expect(win.dataset.snapped).toBeFalsy();
  expect(win.style.width).toBe('680px');
  expect(win.style.height).toBe('600px');

  win.dataset.snapped = 'maximize';
  applySavedBounds(win, 'diagnostics');
  expect(win.dataset.snapped).toBe('');
  expect(win.style.width).toBe('680px');
  expect(win.style.height).toBe('600px');

  pointer(edge('right'), 'pointerdown', 880, 350);
  expect(win.classList.contains('window-resizing')).toBe(true);
  pointer(window, 'pointerup', 880, 350);

  cleanup();
  overlay.id = 'unrelated-dialog';
  cleanup = makeDraggable(win, header);
  expect(win.querySelector('.kb-resize-edge')).toBeNull();
});

it('restores Folder Browser resized bounds through the fb dock alias', async () => {
  cleanup();
  document.body.innerHTML = folderBrowser;
  const { initFolderBrowser } = await import('../folder-browser.js');
  initFolderBrowser();
  const overlay = document.getElementById('folder-browser-modal');
  overlay.classList.add('open');
  win = overlay.querySelector('.smart-modal-window');
  win.style.resize = 'both';
  stubRect(win, { left: 220, top: 140, width: 480, height: 500 });
  cleanup = win._cleanupDraggable;

  pointer(edge('right'), 'pointerdown', 700, 350);
  expect(win.classList.contains('window-resizing')).toBe(true);
  pointer(window, 'pointermove', 760, 350);
  pointer(window, 'pointerup', 760, 350);
  expect(win.style.width).toBe('540px');

  win.style.width = '480px';
  applySavedBounds(win, 'fb');
  expect(win.style.width).toBe('540px');
});

it('guards against lost-pointer-capture backdrop close across all resizable modal overlays while allowing deliberate clicks', async () => {
  cleanup();

  // 1. Diagnostics (#smart-modal-overlay) + bindBackdropClose state reset on click and pointercancel
  document.body.innerHTML = diagnostics;
  const { ensureSmartDom } = await import('../modals.js');
  await ensureSmartDom();
  const smartOverlay = document.getElementById('smart-modal-overlay');
  smartOverlay.classList.add('open');
  const smartWin = smartOverlay.querySelector('.smart-modal-window');
  smartWin.style.resize = 'both';
  stubRect(smartWin, { left: 200, top: 150, width: 620, height: 600 });

  pointer(smartWin.querySelector('[data-edge="right"]'), 'pointerdown', 820, 400);
  expect(smartWin.classList.contains('window-resizing')).toBe(true);
  pointer(smartWin.querySelector('[data-edge="right"]'), 'lostpointercapture', 840, 400);
  expect(smartWin.classList.contains('window-resizing')).toBe(false);
  smartOverlay.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(smartOverlay.classList.contains('open')).toBe(true);

  // pointercancel resets startedOnBackdrop so a stray click cannot close it
  pointer(smartOverlay, 'pointerdown', 900, 400);
  pointer(smartOverlay, 'pointercancel', 900, 400);
  smartOverlay.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(smartOverlay.classList.contains('open')).toBe(true);

  // Deliberate backdrop click closes it
  pointer(smartOverlay, 'pointerdown', 900, 400);
  smartOverlay.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(smartOverlay.classList.contains('open')).toBe(false);

  // Reopen: startedOnBackdrop was reset inside click so a click without pointerdown does not close
  smartOverlay.classList.add('open');
  smartOverlay.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(smartOverlay.classList.contains('open')).toBe(true);
  smartWin._cleanupDraggable?.();

  // 2. Stack Picker (#stack-picker-overlay)
  document.body.replaceChildren();
  const { openStackPickerModal } = await import('../components/stack-modal.js');
  await openStackPickerModal([]);
  const pickerOverlay = document.getElementById('stack-picker-overlay');
  const pickerWin = document.getElementById('stack-picker-window');
  pickerWin.style.resize = 'both';
  stubRect(pickerWin, { left: 200, top: 140, width: 620, height: 500 });

  pointer(pickerWin.querySelector('[data-edge="right"]'), 'pointerdown', 820, 350);
  expect(pickerWin.classList.contains('window-resizing')).toBe(true);
  pointer(pickerWin.querySelector('[data-edge="right"]'), 'lostpointercapture', 850, 350);
  expect(pickerWin.classList.contains('window-resizing')).toBe(false);
  pickerOverlay.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(pickerOverlay.classList.contains('open')).toBe(true);
  expect(pickerOverlay.style.display).not.toBe('none');

  // pointerup and pointercancel on an edge resize also swallow the immediate trailing backdrop click
  pointer(pickerWin.querySelector('[data-edge="right"]'), 'pointerdown', 820, 350);
  pointer(window, 'pointerup', 820, 350);
  pickerOverlay.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(pickerOverlay.classList.contains('open')).toBe(true);

  pointer(pickerWin.querySelector('[data-edge="right"]'), 'pointerdown', 820, 350);
  pointer(window, 'pointercancel', 820, 350);
  pickerOverlay.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(pickerOverlay.classList.contains('open')).toBe(true);

  // Keyboard/programmatic click (detail === 0) is not swallowed right after resize
  pointer(pickerWin.querySelector('[data-edge="right"]'), 'pointerdown', 820, 350);
  pointer(window, 'pointerup', 820, 350);
  const cancelBtn = document.getElementById('stack-picker-cancel-btn');
  cancelBtn.click();
  expect(pickerOverlay.classList.contains('open')).toBe(false);

  // Timer expiry (setTimeout 0) disarms the suppressor if no click or pointerdown arrives
  await openStackPickerModal([]);
  vi.useFakeTimers();
  try {
    pointer(pickerWin.querySelector('[data-edge="right"]'), 'pointerdown', 820, 350);
    pointer(window, 'pointerup', 820, 350);
    vi.advanceTimersByTime(0);
    pickerOverlay.dispatchEvent(new MouseEvent('click', { detail: 1 }));
    expect(pickerOverlay.classList.contains('open')).toBe(false);
  } finally {
    vi.useRealTimers();
  }

  await openStackPickerModal([]);
  pointer(pickerOverlay, 'pointerdown', 950, 350);
  pickerOverlay.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(pickerOverlay.classList.contains('open')).toBe(false);
  pickerWin._cleanupDraggable?.();

  // 3. Folder Browser (#folder-browser-modal)
  document.body.replaceChildren();
  document.body.innerHTML = folderBrowser;
  const { initFolderBrowser } = await import('../folder-browser.js');
  initFolderBrowser();
  const fbOverlay = document.getElementById('folder-browser-modal');
  fbOverlay.classList.add('open');
  fbOverlay.style.display = 'flex';
  const fbWin = fbOverlay.querySelector('.smart-modal-window');
  fbWin.style.resize = 'both';
  stubRect(fbWin, { left: 220, top: 140, width: 480, height: 500 });

  pointer(fbWin.querySelector('[data-edge="right"]'), 'pointerdown', 700, 350);
  expect(fbWin.classList.contains('window-resizing')).toBe(true);
  pointer(fbWin.querySelector('[data-edge="right"]'), 'lostpointercapture', 740, 350);
  expect(fbWin.classList.contains('window-resizing')).toBe(false);
  fbOverlay.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(fbOverlay.classList.contains('open')).toBe(true);

  pointer(fbOverlay, 'pointerdown', 950, 350);
  fbOverlay.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(fbOverlay.classList.contains('open')).toBe(false);
  fbWin._cleanupDraggable?.();

  // 4. VM Snapshots (#modal-vm-snapshots)
  document.body.replaceChildren();
  const { api } = await import('../api.js');
  vi.spyOn(api, 'get').mockResolvedValue([]);
  const { openVmSnapshotsModal } = await import('../components/vm/snapshots.js');
  await openVmSnapshotsModal('vm-snap-1', { id: 'vm-snap-1', name: 'Lab VM', state: 'stopped' });
  const snapModal = document.getElementById('modal-vm-snapshots');
  const snapWin = snapModal.querySelector('.smart-modal-window');
  snapWin.style.resize = 'both';
  stubRect(snapWin, { left: 220, top: 140, width: 660, height: 500 });

  pointer(snapWin.querySelector('[data-edge="right"]'), 'pointerdown', 880, 350);
  expect(snapWin.classList.contains('window-resizing')).toBe(true);
  pointer(snapWin.querySelector('[data-edge="right"]'), 'lostpointercapture', 910, 350);
  expect(snapWin.classList.contains('window-resizing')).toBe(false);
  snapModal.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(snapModal.classList.contains('open')).toBe(true);

  pointer(snapModal, 'pointerdown', 950, 350);
  snapModal.dispatchEvent(new MouseEvent('click', { detail: 1 }));
  expect(snapModal.classList.contains('open')).toBe(false);
  snapWin._cleanupDraggable?.();
  snapModal._unbindTrap?.();
});
