import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(() => Promise.resolve({ ok: true })),
    put: vi.fn(() => Promise.resolve({ ok: true })),
  },
}));

import {
  KEYBOARD_THRESHOLD_PX,
  isEditableTarget,
  syncVirtualKeyboard,
  initVirtualKeyboard,
  teardownVirtualKeyboard,
} from '../virtual-keyboard.js';
import {
  SHEET_DISMISS_RATIO,
  SHEET_VELOCITY_THRESHOLD,
  attachSheetSwipe,
  closeSheetDialog,
  showBottomSheet,
} from '../mobile-sheet.js';
import { wireSheetX } from '../components/sheet-head.js';
import {
  EDGE_SWIPE_MIN_DX,
  EDGE_SWIPE_ZONE_PX,
  isEdgeSwipeBlockedElement,
  insideHorizontalScroller,
  installEdgeSwipeBack,
} from '../phone-gestures.js';
import { enablePhoneShell, handleBackAction, isRelevantDomChange, onPhoneBack } from '../components/phone-shell.js';
import { applyLook, _resetForTests as resetLook } from '../look.js';
import { setAppBadge } from '../pwa-badge.js';

function listCssFiles(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...listCssFiles(full));
    else if (entry.name.endsWith('.css')) out.push(full);
  }
  return out;
}

function pointerEv(
  type,
  { clientX = 0, clientY = 0, pointerId = 1, button = 0, timeStamp = 0, isPrimary = true } = {}
) {
  const ev = new MouseEvent(type, { clientX, clientY, button, bubbles: true, cancelable: true });
  Object.defineProperty(ev, 'pointerId', { value: pointerId, configurable: true });
  Object.defineProperty(ev, 'isPrimary', { value: isPrimary, configurable: true });
  if (timeStamp > 0) Object.defineProperty(ev, 'timeStamp', { value: timeStamp, configurable: true });
  return ev;
}

describe('Wave 4: Safe-area tokens, 100dvh viewport sweep, coarse touch targets & rem font scale', () => {
  it('defines --sat/--sab/--sal/--sar, --kb-vvh, --kb-kb-h and rem --kb-fs-* tokens in 00-tokens.css', () => {
    const tokens = fs.readFileSync('frontend/src/styles/00-tokens.css', 'utf8');
    const comp = fs.readFileSync('frontend/src/styles/50-components.css', 'utf8');
    expect(tokens).toContain('--sat: env(safe-area-inset-top, 0px);');
    expect(tokens).toContain('--sab: env(safe-area-inset-bottom, 0px);');
    expect(tokens).toContain('--sal: env(safe-area-inset-left, 0px);');
    expect(tokens).toContain('--sar: env(safe-area-inset-right, 0px);');
    expect(tokens).toContain('--kb-vvh: 100dvh;');
    expect(tokens).toContain('--kb-kb-h: 0px;');

    for (const [tok, rem] of [
      ['--kb-fs-xs', '0.8125rem'],
      ['--kb-fs-sm', '0.8125rem'],
      ['--kb-fs', '0.875rem'],
      ['--kb-fs-title', '1rem'],
      ['--kb-fs-lg', '1.125rem'],
      ['--kb-fs-heading', '1.25rem'],
      ['--kb-fs-display', '1.5rem'],
    ]) {
      expect(tokens).toContain(`${tok}: ${rem};`);
      expect(comp).not.toMatch(new RegExp(`${tok}:\s*\d+px`));
    }
  });

  it('sweeps every legacy 100vh across frontend/src/styles/ and portal.css to 100dvh / var(--kb-vvh, 100dvh)', () => {
    const styleFiles = listCssFiles('frontend/src/styles');
    const offenders = [];
    for (const file of [...styleFiles, 'frontend/public/portal/portal.css']) {
      const text = fs.readFileSync(file, 'utf8');
      if (text.includes('100vh')) offenders.push(file);
    }
    expect(offenders).toEqual([]);

    const sharedPhoneCss = fs.readFileSync('frontend/src/styles/mobile-primitives.css', 'utf8');
    expect(sharedPhoneCss).toContain('var(--kb-vvh, 100dvh)');
    for (const sel of ['.editor-window', '.security-hub-window', '.terminal-window']) {
      expect(sharedPhoneCss).toContain(sel);
    }
  });

  it('applies safe-area tokens, 44x44 coarse hit-slops, and keyboard-open composer shifts across stylesheets', () => {
    const phoneCss = fs.readFileSync('frontend/src/styles/56-phone.css', 'utf8');
    const touchCss = fs.readFileSync('frontend/src/styles/61-touch.css', 'utf8');
    const toastCss = fs.readFileSync('frontend/src/styles/18-toasts-dialogs.css', 'utf8');
    const mbsCss = fs.readFileSync('frontend/src/styles/mobile-bottom-sheet.css', 'utf8');
    const sheetCss = fs.readFileSync('frontend/src/styles/sheet-lazy.css', 'utf8');
    const hwdCss = fs.readFileSync('frontend/src/styles/hardware-drawer.css', 'utf8');

    expect(phoneCss).toContain('calc(52px + var(--sat))');
    expect(phoneCss).toContain('var(--sab)');
    expect(toastCss).toContain('top: calc(10px + var(--sat));');
    expect(hwdCss).toContain('var(--sat)');
    expect(hwdCss).toContain('var(--sab)');
    expect(hwdCss).toContain('var(--sal)');
    expect(hwdCss).toContain('var(--sar)');

    expect(touchCss).toContain('--kb-hit: 44px;');
    expect(touchCss).toContain(':where(input[type="checkbox"]:not([role="switch"]');
    expect(touchCss).toContain('inset: -11px;');
    expect(touchCss).toContain(':where(label:not(.switch, .switch-toggle, .calx-cpick):has(');
    expect(touchCss).toContain('width: auto;');
    expect(touchCss).toContain('padding-bottom: 12px;');
    expect(phoneCss).toContain('width: auto !important;');
    expect(mbsCss).toContain('opacity 190ms ease-out;');
    for (const panelFile of [
      'frontend/src/styles/notif-lazy.css',
      'frontend/src/styles/start-phone-lazy.css',
      'frontend/src/styles/27-file-explorer-board.css',
      'frontend/src/styles/kib-window.css',
      'frontend/src/styles/photos-app-lazy.css',
      'frontend/src/styles/videos-lazy.css',
    ]) {
      expect(fs.readFileSync(panelFile, 'utf8')).toContain('calc(52px + var(--sat))');
    }
    expect(touchCss).toContain('body.phone-shell.kb-keyboard-open .phone-tabs');
    expect(touchCss).toContain('body.phone-shell.kb-keyboard-open .kibc-bottom');
    expect(touchCss).toContain('.tm-touch-keys');
    expect(touchCss).toContain('var(--sal)');
    expect(touchCss).toContain('var(--sar)');

    expect(mbsCss).toContain('overscroll-behavior: contain;');
    expect(mbsCss).toContain('calc(12px + var(--sab))');
    expect(mbsCss).toContain('@starting-style');
    expect(mbsCss).toContain('[data-closing]');

    expect(sheetCss).toContain('overscroll-behavior: contain;');
    expect(sheetCss).toContain('calc(12px + var(--sab))');
    expect(sheetCss).toContain('transition-behavior: allow-discrete;');
    expect(sheetCss).toContain('overlay');
    expect(sheetCss).toContain('@starting-style');
    expect(sheetCss).toContain('prefers-reduced-motion: reduce');
  });
});

describe('Wave 4: Virtual keyboard viewport manager (virtual-keyboard.js)', () => {
  afterEach(() => {
    teardownVirtualKeyboard(document);
    document.body.innerHTML = '';
    document.body.className = '';
    vi.useRealTimers();
  });

  it('classifies editable vs non-editable controls accurately', () => {
    const textInp = document.createElement('input');
    textInp.type = 'text';
    const searchInp = document.createElement('input');
    searchInp.type = 'search';
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    const disabledInp = document.createElement('input');
    disabledInp.disabled = true;
    const roArea = document.createElement('textarea');
    roArea.readOnly = true;
    const area = document.createElement('textarea');
    const ce = document.createElement('div');
    ce.setAttribute('contenteditable', 'true');
    const ceFalse = document.createElement('div');
    ceFalse.setAttribute('contenteditable', 'false');
    const xterm = document.createElement('textarea');
    xterm.className = 'xterm-helper-textarea';
    const plain = document.createElement('div');

    expect(isEditableTarget(textInp)).toBe(true);
    expect(isEditableTarget(searchInp)).toBe(true);
    expect(isEditableTarget(area)).toBe(true);
    expect(isEditableTarget(ce)).toBe(true);
    expect(isEditableTarget(xterm)).toBe(true);
    expect(isEditableTarget(checkbox)).toBe(false);
    expect(isEditableTarget(disabledInp)).toBe(false);
    expect(isEditableTarget(roArea)).toBe(false);
    expect(isEditableTarget(ceFalse)).toBe(false);
    expect(isEditableTarget(plain)).toBe(false);
    expect(isEditableTarget(null)).toBe(false);
  });

  it('publishes --kb-vvh and --kb-kb-h and toggles body.kb-keyboard-open on visualViewport + focus changes', () => {
    vi.useFakeTimers();
    const vvTarget = new EventTarget();
    const vv = Object.assign(vvTarget, { height: 844, offsetTop: 0 });
    const fakeWin = Object.assign(new EventTarget(), {
      innerHeight: 844,
      visualViewport: vv,
    });

    const inp = document.createElement('input');
    inp.type = 'text';
    document.body.appendChild(inp);

    const stop = initVirtualKeyboard(/** @type {any} */ (fakeWin), document);
    // Idempotent second call syncs without duplicating listeners
    initVirtualKeyboard(/** @type {any} */ (fakeWin), document);

    expect(document.documentElement.style.getPropertyValue('--kb-vvh')).toBe('844px');
    expect(document.documentElement.style.getPropertyValue('--kb-kb-h')).toBe('0px');
    expect(document.body.classList.contains('kb-keyboard-open')).toBe(false);

    // Keyboard opens (300px > 120px) but no editable element focused -> class stays off
    vv.height = 544;
    vv.dispatchEvent(new Event('resize'));
    expect(document.documentElement.style.getPropertyValue('--kb-vvh')).toBe('544px');
    expect(document.documentElement.style.getPropertyValue('--kb-kb-h')).toBe('300px');
    expect(document.body.classList.contains('kb-keyboard-open')).toBe(false);

    // Focusing input activates kb-keyboard-open
    inp.focus();
    document.dispatchEvent(new Event('focusin'));
    expect(document.body.classList.contains('kb-keyboard-open')).toBe(true);

    // Visual viewport scroll offset reduces remaining keyboard height below threshold (120px)
    vv.offsetTop = 180;
    vv.dispatchEvent(new Event('scroll'));
    expect(KEYBOARD_THRESHOLD_PX).toBe(120);
    expect(document.documentElement.style.getPropertyValue('--kb-kb-h')).toBe('120px');
    expect(document.body.classList.contains('kb-keyboard-open')).toBe(false);

    // Back above threshold then focusout clears kb-keyboard-open after tick
    vv.offsetTop = 0;
    vv.dispatchEvent(new Event('resize'));
    expect(document.body.classList.contains('kb-keyboard-open')).toBe(true);
    inp.blur();
    document.dispatchEvent(new Event('focusout'));
    vi.advanceTimersByTime(5);
    expect(document.body.classList.contains('kb-keyboard-open')).toBe(false);

    stop();
    expect(document.documentElement.style.getPropertyValue('--kb-vvh')).toBe('');
    expect(document.documentElement.style.getPropertyValue('--kb-kb-h')).toBe('');
  });

  it('falls back cleanly when visualViewport is unavailable', () => {
    const res = syncVirtualKeyboard(/** @type {any} */ ({ innerHeight: 800 }), document);
    expect(res).toEqual({ vvh: 0, keyboardHeight: 0, open: false });
    expect(document.documentElement.style.getPropertyValue('--kb-vvh')).toBe('100dvh');
    expect(document.documentElement.style.getPropertyValue('--kb-kb-h')).toBe('0px');
  });
});

describe('Wave 4: Unified spring bottom sheet primitive (attachSheetSwipe & closeSheetDialog)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('dismisses on velocity flick (> 0.5 px/ms) even below 30% sheet height, and fades backdrop live', () => {
    const sheet = document.createElement('div');
    const backdrop = document.createElement('div');
    sheet.getBoundingClientRect = () => /** @type {any} */ ({ height: 400 });
    document.body.append(backdrop, sheet);

    const onDismiss = vi.fn();
    const detach = attachSheetSwipe(sheet, onDismiss, { backdrop });
    expect(SHEET_VELOCITY_THRESHOLD).toBe(0.5);
    expect(SHEET_DISMISS_RATIO).toBe(0.3);

    // Fast flick: 50px in 40ms -> 1.25 px/ms (> 0.5), well below 30% of 400px (120px)
    sheet.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 1000 }));
    sheet.dispatchEvent(pointerEv('pointermove', { clientY: 150, timeStamp: 1040 }));
    vi.advanceTimersByTime(16);
    expect(sheet.style.transform).toBe('translate3d(0, 50px, 0)');
    expect(parseFloat(backdrop.style.opacity)).toBeCloseTo(0.875, 2);
    expect(parseFloat(sheet.style.getPropertyValue('--kb-sheet-backdrop-opacity'))).toBeCloseTo(0.875, 2);

    sheet.dispatchEvent(pointerEv('pointerup', { clientY: 150, timeStamp: 1040 }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
    expect(sheet.hasAttribute('data-closing')).toBe(false);
    expect(backdrop.style.opacity).toBe('');
    detach();
  });

  it('dismisses on > 30% drag threshold, applies rubber-band resistance upward, and snaps back on short drag or pointercancel', () => {
    const sheet = document.createElement('div');
    const backdrop = document.createElement('div');
    sheet.getBoundingClientRect = () => /** @type {any} */ ({ height: 300 });
    document.body.append(backdrop, sheet);

    const onDismiss = vi.fn();
    const detach = attachSheetSwipe(sheet, onDismiss, { backdrop });

    // Upward over-drag: -100px damped by 0.25 -> -25px, backdrop stays clear
    sheet.dispatchEvent(pointerEv('pointerdown', { clientY: 200, timeStamp: 100 }));
    sheet.dispatchEvent(pointerEv('pointermove', { clientY: 100, timeStamp: 300 }));
    vi.advanceTimersByTime(16);
    expect(sheet.style.transform).toBe('translate3d(0, -25px, 0)');
    expect(backdrop.style.opacity).toBe('');
    sheet.dispatchEvent(pointerEv('pointerup', { clientY: 100, timeStamp: 300 }));
    expect(onDismiss).not.toHaveBeenCalled();
    expect(sheet.style.transform).toBe('');

    // Slow drag below 30% (70px / 300px = 23%, 700ms -> 0.1 px/ms) snaps back
    sheet.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 1000 }));
    sheet.dispatchEvent(pointerEv('pointermove', { clientY: 170, timeStamp: 1700 }));
    sheet.dispatchEvent(pointerEv('pointerup', { clientY: 170, timeStamp: 1700 }));
    expect(onDismiss).not.toHaveBeenCalled();
    expect(sheet.style.transform).toBe('');

    // pointercancel never dismisses even past 30%
    sheet.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 2000 }));
    sheet.dispatchEvent(pointerEv('pointermove', { clientY: 260, timeStamp: 2500 }));
    sheet.dispatchEvent(pointerEv('pointercancel', { clientY: 260, timeStamp: 2500 }));
    expect(onDismiss).not.toHaveBeenCalled();
    expect(sheet.style.transform).toBe('');

    // Slow drag > 30% (100px > 90px) dismisses
    sheet.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 3000 }));
    sheet.dispatchEvent(pointerEv('pointermove', { clientY: 200, timeStamp: 4000 }));
    sheet.dispatchEvent(pointerEv('pointerup', { clientY: 200, timeStamp: 4000 }));
    expect(onDismiss).toHaveBeenCalledTimes(1);

    // After detach, further swipes do nothing
    detach();
    sheet.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 5000 }));
    sheet.dispatchEvent(pointerEv('pointermove', { clientY: 250, timeStamp: 5100 }));
    sheet.dispatchEvent(pointerEv('pointerup', { clientY: 250, timeStamp: 5100 }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('ignores pointerdown on interactive children or scrolled containers and wires dialog.kb-sheet via wireSheetX', async () => {
    const dlg = /** @type {HTMLDialogElement} */ (document.createElement('dialog'));
    dlg.className = 'kb-sheet';
    dlg.setAttribute('open', '');
    dlg.close = vi.fn(() => {
      dlg.removeAttribute('open');
      dlg.dispatchEvent(new Event('close'));
    });
    const scrollBox = document.createElement('div');
    Object.defineProperty(scrollBox, 'scrollTop', { value: 30, configurable: true });
    Object.defineProperty(scrollBox, 'scrollHeight', { value: 500, configurable: true });
    Object.defineProperty(scrollBox, 'clientHeight', { value: 200, configurable: true });
    const inner = document.createElement('p');
    scrollBox.appendChild(inner);
    const inp = document.createElement('input');
    const closeBtn = document.createElement('button');
    closeBtn.setAttribute('data-sheet-x', '');
    dlg.append(scrollBox, inp, closeBtn);
    document.body.appendChild(dlg);

    const shut = vi.fn(() => dlg.close());
    wireSheetX(dlg, shut);

    // Drag starting on input is ignored
    inp.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 100 }));
    inp.dispatchEvent(pointerEv('pointermove', { clientY: 250, timeStamp: 140 }));
    inp.dispatchEvent(pointerEv('pointerup', { clientY: 250, timeStamp: 140 }));
    expect(shut).not.toHaveBeenCalled();

    // Drag starting in scrolled child is ignored
    inner.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 200 }));
    inner.dispatchEvent(pointerEv('pointermove', { clientY: 250, timeStamp: 240 }));
    inner.dispatchEvent(pointerEv('pointerup', { clientY: 250, timeStamp: 240 }));
    expect(shut).not.toHaveBeenCalled();

    // Drag directly on dialog chrome dismisses
    dlg.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 300 }));
    dlg.dispatchEvent(pointerEv('pointermove', { clientY: 250, timeStamp: 350 }));
    dlg.dispatchEvent(pointerEv('pointerup', { clientY: 250, timeStamp: 350 }));
    expect(shut).toHaveBeenCalledTimes(1);

    // closeSheetDialog waits for active animations when not reduced-motion
    const dlg2 = /** @type {HTMLDialogElement} */ (document.createElement('dialog'));
    dlg2.setAttribute('open', '');
    dlg2.close = vi.fn(() => dlg2.removeAttribute('open'));
    let resolveAnim;
    dlg2.getAnimations = () => [/** @type {any} */ ({ finished: new Promise((r) => (resolveAnim = r)) })];
    document.body.appendChild(dlg2);
    const onClosed = vi.fn();
    closeSheetDialog(dlg2, onClosed);
    expect(dlg2.hasAttribute('data-closing')).toBe(true);
    expect(dlg2.close).not.toHaveBeenCalled();
    resolveAnim();
    await vi.advanceTimersByTimeAsync(0);
    expect(dlg2.close).toHaveBeenCalledTimes(1);
    expect(onClosed).toHaveBeenCalledTimes(1);
  });
});

describe('Wave 4: Unified OS Back (popstate) priority stack & iOS left-edge swipe-back', () => {
  beforeEach(() => {
    document.body.innerHTML =
      '<header class="suite-navbar"><div class="suite-brand"></div><div class="suite-telemetry-pills"></div></header>';
    document.body.className = '';
    enablePhoneShell(true);
  });

  afterEach(() => {
    enablePhoneShell(false);
    document.body.innerHTML = '';
    document.body.className = '';
    vi.restoreAllMocks();
  });

  it('dismisses layers in exact priority order: dialog[open] -> #mobile-bottom-sheet -> #hw-drawer -> page -> non-Home tab -> no trap on Home', () => {
    // 5. Non-Home launcher tab ("all")
    const launcher = document.getElementById('phone-launcher');
    launcher.dataset.view = 'all';
    // Simulate having navigated to 'all' by clicking the tab isn't needed; test full stack with real layers:
    const page = document.createElement('div');
    page.id = 'management-window';
    page.className = 'os-window';
    page.style.display = 'flex';
    page.style.zIndex = '2000';
    document.body.appendChild(page);

    // 3. Hardware drawer open
    const hw = document.createElement('aside');
    hw.id = 'hw-drawer';
    hw.className = 'hwd open';
    document.body.appendChild(hw);
    document.body.classList.add('hwd-is-open');

    // 2. Mobile bottom sheet open
    const onSheetCancel = vi.fn();
    showBottomSheet({ title: 'Sheet', items: [{ label: 'One' }], onCancel: onSheetCancel });
    const sheet = document.getElementById('mobile-bottom-sheet');
    sheet.classList.add('open');

    // 1. Native <dialog open>
    const dlg = /** @type {HTMLDialogElement} */ (document.createElement('dialog'));
    dlg.setAttribute('open', '');
    dlg.close = vi.fn(() => {
      dlg.removeAttribute('open');
      dlg.dispatchEvent(new Event('close'));
    });
    document.body.appendChild(dlg);

    // Back #1 -> closes <dialog[open]> ONLY
    expect(handleBackAction()).toBe(true);
    expect(dlg.hasAttribute('open')).toBe(false);
    expect(onSheetCancel).not.toHaveBeenCalled();
    expect(document.body.classList.contains('hwd-is-open')).toBe(true);
    expect(page.style.display).toBe('flex');

    // Back #2 -> closes #mobile-bottom-sheet ONLY
    expect(handleBackAction()).toBe(true);
    expect(onSheetCancel).toHaveBeenCalledTimes(1);
    expect(document.body.classList.contains('hwd-is-open')).toBe(true);
    expect(page.style.display).toBe('flex');

    // Back #3 -> closes #hw-drawer ONLY
    expect(handleBackAction()).toBe(true);
    expect(document.body.classList.contains('hwd-is-open')).toBe(false);
    expect(hw.classList.contains('open')).toBe(false);
    expect(page.style.display).toBe('flex');

    // Back #4 -> closes active sub-page
    expect(handleBackAction()).toBe(true);
    expect(page.style.display).toBe('none');

    // Back #5 on Home -> returns false, zero trap loop
    const pushSpy = vi.spyOn(history, 'pushState');
    expect(handleBackAction()).toBe(false);
    onPhoneBack();
    expect(pushSpy).not.toHaveBeenCalled();
  });

  it('syncs popstate history sentinel without ghost entries or back-button trap loops, and returns non-Home tab to Home', async () => {
    const pushSpy = vi.spyOn(history, 'pushState');
    const backSpy = vi.spyOn(history, 'back').mockImplementation(() => {});

    // Open a native <dialog open> and let sync() arm one sentinel entry
    const dlg = /** @type {HTMLDialogElement} */ (document.createElement('dialog'));
    dlg.setAttribute('open', '');
    dlg.close = vi.fn(() => {
      dlg.removeAttribute('open');
      dlg.dispatchEvent(new Event('close'));
    });
    document.body.appendChild(dlg);
    // Trigger sync via handleBackAction on nothing? Better: trigger popstate after opening page via tab
    const page = document.createElement('div');
    page.id = 'management-window';
    page.className = 'os-window';
    page.style.display = 'flex';
    document.body.appendChild(page);

    // Popstate #1 closes dialog while page remains open
    onPhoneBack();
    expect(dlg.hasAttribute('open')).toBe(false);
    expect(page.style.display).toBe('flex');

    // Popstate #2 closes page
    onPhoneBack();
    expect(page.style.display).toBe('none');

    // Popstate #3 at Home does not trap or push ghost history entries
    pushSpy.mockClear();
    onPhoneBack();
    expect(pushSpy).not.toHaveBeenCalled();

    // Opening 'all' tab then pressing Back returns to Home
    const allTab = /** @type {HTMLElement | null} */ (document.querySelector('#phone-tabs [data-phone-tab="all"]'));
    expect(allTab).not.toBeNull();
    allTab.click();
    expect(handleBackAction()).toBe(true);
    expect(document.getElementById('phone-launcher')?.dataset.view).toBe('home');
    backSpy.mockRestore();
  });

  it('handles iOS left-edge swipe-back (clientX <= 20, dx > 60, |dx| > 2*|dy|) and respects inputs, canvases & horizontal scrollers', () => {
    const onBack = vi.fn();
    let canBackVal = true;
    const unsub = installEdgeSwipeBack({ canBack: () => canBackVal, onBack });
    expect(EDGE_SWIPE_ZONE_PX).toBe(20);
    expect(EDGE_SWIPE_MIN_DX).toBe(60);

    const content = document.createElement('div');
    document.body.appendChild(content);

    // Valid left-edge swipe: x 10 -> 90, dy = 10 (dx=80 > 60, 80 > 20)
    content.dispatchEvent(pointerEv('pointerdown', { clientX: 10, clientY: 200 }));
    content.dispatchEvent(pointerEv('pointermove', { clientX: 50, clientY: 205 }));
    content.dispatchEvent(pointerEv('pointerup', { clientX: 90, clientY: 210 }));
    expect(onBack).toHaveBeenCalledTimes(1);

    // Outside left edge (clientX = 35 > 20) -> ignored
    content.dispatchEvent(pointerEv('pointerdown', { clientX: 35, clientY: 200 }));
    content.dispatchEvent(pointerEv('pointerup', { clientX: 150, clientY: 200 }));
    expect(onBack).toHaveBeenCalledTimes(1);

    // Too vertical (dx = 70, dy = 45 -> 70 <= 90) -> ignored
    content.dispatchEvent(pointerEv('pointerdown', { clientX: 10, clientY: 200 }));
    content.dispatchEvent(pointerEv('pointermove', { clientX: 30, clientY: 230 }));
    content.dispatchEvent(pointerEv('pointerup', { clientX: 80, clientY: 245 }));
    expect(onBack).toHaveBeenCalledTimes(1);

    // Too short (dx = 40 <= 60) -> ignored
    content.dispatchEvent(pointerEv('pointerdown', { clientX: 10, clientY: 200 }));
    content.dispatchEvent(pointerEv('pointerup', { clientX: 50, clientY: 200 }));
    expect(onBack).toHaveBeenCalledTimes(1);

    // Blocked when activeElement is an input or canvas
    const inp = document.createElement('input');
    const canvas = document.createElement('canvas');
    document.body.append(inp, canvas);
    expect(isEdgeSwipeBlockedElement(inp)).toBe(true);
    expect(isEdgeSwipeBlockedElement(canvas)).toBe(true);
    inp.focus();
    content.dispatchEvent(pointerEv('pointerdown', { clientX: 8, clientY: 200 }));
    content.dispatchEvent(pointerEv('pointerup', { clientX: 100, clientY: 200 }));
    expect(onBack).toHaveBeenCalledTimes(1);
    inp.blur();

    // Blocked inside horizontal scroller
    const scroller = document.createElement('div');
    scroller.style.overflowX = 'auto';
    Object.defineProperty(scroller, 'scrollWidth', { value: 800, configurable: true });
    Object.defineProperty(scroller, 'clientWidth', { value: 300, configurable: true });
    const chip = document.createElement('span');
    scroller.appendChild(chip);
    document.body.appendChild(scroller);
    expect(insideHorizontalScroller(chip)).toBe(true);
    chip.dispatchEvent(pointerEv('pointerdown', { clientX: 8, clientY: 200 }));
    chip.dispatchEvent(pointerEv('pointerup', { clientX: 100, clientY: 200 }));
    expect(onBack).toHaveBeenCalledTimes(1);

    // Blocked when canBack() is false (at Home)
    canBackVal = false;
    content.dispatchEvent(pointerEv('pointerdown', { clientX: 8, clientY: 200 }));
    content.dispatchEvent(pointerEv('pointerup', { clientX: 100, clientY: 200 }));
    expect(onBack).toHaveBeenCalledTimes(1);

    unsub();
  });
});

describe('Wave 4: PWA manifest, cold-boot dark+light theme-color hex cache & badge helper', () => {
  beforeEach(() => {
    resetLook();
    localStorage.clear();
    document.body.className = '';
    document.documentElement.className = '';
  });

  it('aligns manifest.json theme/bg colors, display_override, 192px maskable icon, and distinct shortcuts', () => {
    const manifest = JSON.parse(fs.readFileSync('frontend/public/manifest.json', 'utf8'));
    expect(manifest.theme_color).toBe('#0a1113');
    expect(manifest.background_color).toBe('#0a1113');
    expect(manifest.display_override).toEqual(['standalone', 'minimal-ui']);
    expect(manifest.icons.some((ic) => ic.sizes === '192x192' && String(ic.purpose || '').includes('maskable'))).toBe(
      true
    );
    const urls = manifest.shortcuts.map((s) => s.url);
    expect(urls.length).toBeGreaterThanOrEqual(4);
    expect(new Set(urls).size).toBe(urls.length);
  });

  it('sets mobile PWA meta tags in index.html and caches + restores both dark and light theme-color hexes before first paint', () => {
    const indexHtml = fs.readFileSync('frontend/index.html', 'utf8');
    expect(indexHtml).toContain('interactive-widget=resizes-visual');
    expect(indexHtml).toContain('viewport-fit=cover');
    expect(indexHtml).not.toContain('user-scalable=no');
    expect(indexHtml).toContain('<meta name="theme-color" content="#0a1113">');
    expect(indexHtml).toContain('<meta name="mobile-web-app-capable" content="yes">');
    expect(indexHtml).toContain('<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">');

    document.head.innerHTML = '<meta name="color-scheme" content="dark"><meta name="theme-color" content="#0a1113">';
    applyLook({ theme: 'fjord', mode: 'dark' });
    expect(localStorage.getItem('kiboto_look_painted')).toBe('dark #0b1016');
    expect(document.querySelector('meta[name="theme-color"]').getAttribute('content')).toBe('#0b1016');

    // Run index.html inline head script for cold-boot dark restore
    const scriptMatch = indexHtml.match(/<script>([\s\S]*?)<\/script>/);
    expect(scriptMatch).not.toBeNull();
    localStorage.setItem('kiboto_look', JSON.stringify({ theme: 'fjord', mode: 'dark' }));
    document.head.innerHTML = '<meta name="color-scheme" content="dark"><meta name="theme-color" content="#0a1113">';
    new Function(scriptMatch[1])();
    expect(document.querySelector('meta[name="theme-color"]').getAttribute('content')).toBe('#0b1016');

    // Now test light mode hex cache & cold-boot restore
    applyLook({ theme: 'canyon', mode: 'light' });
    expect(localStorage.getItem('kiboto_look_painted')).toBe('light #f6f4f2');
    localStorage.setItem('kiboto_look', JSON.stringify({ theme: 'canyon', mode: 'light' }));
    document.head.innerHTML = '<meta name="color-scheme" content="dark"><meta name="theme-color" content="#0a1113">';
    document.documentElement.className = '';
    new Function(scriptMatch[1])();
    expect(document.documentElement.classList.contains('kb-light-first')).toBe(true);
    expect(document.querySelector('meta[name="theme-color"]').getAttribute('content')).toBe('#f6f4f2');
  });

  it('setAppBadge updates, deduplicates, clears, and handles unsupported navigators cleanly', () => {
    const set = vi.fn(() => Promise.resolve());
    const clear = vi.fn(() => Promise.resolve());
    const nav = { setAppBadge: set, clearAppBadge: clear };
    setAppBadge(3, nav);
    setAppBadge(3, nav); // deduped
    expect(set).toHaveBeenCalledTimes(1);
    expect(set).toHaveBeenCalledWith(3);
    setAppBadge(0, nav);
    expect(clear).toHaveBeenCalledTimes(1);
    expect(() =>
      setAppBadge(2, {
        setAppBadge: () => {
          throw new Error('denied');
        },
      })
    ).not.toThrow();
  });
});

describe('Wave 4 Review Regressions: pinch-zoom, dialog MutationObserver, scroll/summary/capture, rapid double-Back & multi-touch', () => {
  afterEach(() => {
    teardownVirtualKeyboard(document);
    enablePhoneShell(false);
    document.body.innerHTML = '';
    document.body.className = '';
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('ignores pinch-zoom (visualViewport.scale > 1.05) so zoomed pages never trigger kb-keyboard-open', () => {
    const vv = Object.assign(new EventTarget(), { height: 420, offsetTop: 0, scale: 2.0 });
    const fakeWin = Object.assign(new EventTarget(), { innerHeight: 844, visualViewport: vv });
    const inp = document.createElement('input');
    inp.type = 'text';
    document.body.appendChild(inp);
    inp.focus();

    const res = syncVirtualKeyboard(/** @type {any} */ (fakeWin), document);
    expect(res.open).toBe(false);
    expect(res.keyboardHeight).toBe(0);
    expect(document.documentElement.style.getPropertyValue('--kb-kb-h')).toBe('0px');
    expect(document.body.classList.contains('kb-keyboard-open')).toBe(false);
  });

  it('treats closing a native <dialog> (open removed) as a relevant DOM mutation and pops the Back history sentinel', async () => {
    document.body.innerHTML =
      '<header class="suite-navbar"><div class="suite-brand"></div><div class="suite-telemetry-pills"></div></header>';
    const pushSpy = vi.spyOn(history, 'pushState').mockImplementation((st) => {
      Object.defineProperty(history, 'state', { value: st, configurable: true });
    });
    const backSpy = vi.spyOn(history, 'back').mockImplementation(() => {});
    const rafs = [];
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => (rafs.push(cb), rafs.length));

    enablePhoneShell(true);
    const dlg = /** @type {HTMLDialogElement} */ (document.createElement('dialog'));
    dlg.setAttribute('open', '');
    document.body.appendChild(dlg);

    // Opening dialog is relevant and arms sentinel (flush MutationObserver queue)
    expect(isRelevantDomChange([{ type: 'attributes', target: dlg, attributeName: 'open' }])).toBe(true);
    await new Promise((r) => setTimeout(r, 0));
    while (rafs.length) rafs.shift()();
    expect(pushSpy).toHaveBeenCalledWith({ zettPhonePage: true }, '', expect.any(String));

    // Closing dialog removes `open` BEFORE MutationObserver fires -> bare `dialog` still matches!
    dlg.removeAttribute('open');
    expect(isRelevantDomChange([{ type: 'attributes', target: dlg, attributeName: 'open' }])).toBe(true);
    await new Promise((r) => setTimeout(r, 0));
    while (rafs.length) rafs.shift()();
    expect(backSpy).toHaveBeenCalledTimes(1);

    // Mid-exit [data-closing] dialog is not treated as an open layer
    dlg.setAttribute('open', '');
    dlg.setAttribute('data-closing', '');
    expect(handleBackAction()).toBe(false);
  });

  it('does not dismiss when sheetEl itself is scrolled, ignores <summary>/[role="slider"], defers setPointerCapture, and resets stale velocity after finger pause', () => {
    const sheet = document.createElement('dialog');
    sheet.getBoundingClientRect = () => /** @type {any} */ ({ height: 400 });
    Object.defineProperty(sheet, 'scrollTop', { value: 40, configurable: true });
    Object.defineProperty(sheet, 'scrollHeight', { value: 900, configurable: true });
    Object.defineProperty(sheet, 'clientHeight', { value: 400, configurable: true });
    const summary = document.createElement('summary');
    const slider = document.createElement('div');
    slider.setAttribute('role', 'slider');
    sheet.append(summary, slider);
    document.body.appendChild(sheet);

    const captureSpy = vi.fn();
    sheet.setPointerCapture = captureSpy;
    const onDismiss = vi.fn();
    const detach = attachSheetSwipe(sheet, onDismiss);

    // Scrolled sheetEl itself must NOT drag/dismiss
    sheet.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 100 }));
    sheet.dispatchEvent(pointerEv('pointermove', { clientY: 280, timeStamp: 140 }));
    sheet.dispatchEvent(pointerEv('pointerup', { clientY: 280, timeStamp: 140 }));
    expect(onDismiss).not.toHaveBeenCalled();

    // Reset scrollTop to 0 and verify <summary> and [role="slider"] are ignored
    Object.defineProperty(sheet, 'scrollTop', { value: 0, configurable: true });
    summary.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 200 }));
    summary.dispatchEvent(pointerEv('pointermove', { clientY: 280, timeStamp: 240 }));
    summary.dispatchEvent(pointerEv('pointerup', { clientY: 280, timeStamp: 240 }));
    slider.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 300 }));
    slider.dispatchEvent(pointerEv('pointermove', { clientY: 280, timeStamp: 340 }));
    slider.dispatchEvent(pointerEv('pointerup', { clientY: 280, timeStamp: 340 }));
    expect(onDismiss).not.toHaveBeenCalled();

    // Deferred setPointerCapture: NOT called on pointerdown or tiny move (<= 6px), called once raw > 6px
    sheet.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 400 }));
    expect(captureSpy).not.toHaveBeenCalled();
    sheet.dispatchEvent(pointerEv('pointermove', { clientY: 104, timeStamp: 410 }));
    expect(captureSpy).not.toHaveBeenCalled();
    sheet.dispatchEvent(pointerEv('pointermove', { clientY: 150, timeStamp: 430 }));
    expect(captureSpy).toHaveBeenCalledTimes(1);

    // Finger pauses for 200ms (> 100ms) at 50px (< 30% of 400px) -> stale vy resets to 0 -> snaps back instead of flick-dismissing
    sheet.dispatchEvent(pointerEv('pointerup', { clientY: 150, timeStamp: 650 }));
    expect(onDismiss).not.toHaveBeenCalled();
    expect(sheet.style.transform).toBe('');
    detach();
  });

  it('synchronously re-arms the Back history sentinel on rapid double-Back while a deeper layer remains, and counts all modal layers in tabTapped', () => {
    document.body.innerHTML =
      '<header class="suite-navbar"><div class="suite-brand"></div><div class="suite-telemetry-pills"></div></header>';
    const pushSpy = vi.spyOn(history, 'pushState');
    enablePhoneShell(true);

    const page = document.createElement('div');
    page.id = 'management-window';
    page.className = 'os-window';
    page.style.display = 'flex';
    document.body.appendChild(page);

    const dlg = /** @type {HTMLDialogElement} */ (document.createElement('dialog'));
    dlg.setAttribute('open', '');
    dlg.close = vi.fn(() => {
      dlg.removeAttribute('open');
      dlg.dispatchEvent(new Event('close'));
    });
    document.body.appendChild(dlg);

    // First Back closes dialog AND synchronously re-arms sentinel BEFORE next rAF because `page` is still open
    pushSpy.mockClear();
    onPhoneBack();
    expect(dlg.hasAttribute('open')).toBe(false);
    expect(page.style.display).toBe('flex');
    expect(pushSpy).toHaveBeenCalledTimes(1);
    expect(pushSpy).toHaveBeenCalledWith({ zettPhonePage: true }, '', expect.any(String));

    // Rapid second Back immediately closes `page` and does NOT re-arm at Home
    pushSpy.mockClear();
    onPhoneBack();
    expect(page.style.display).toBe('none');
    expect(pushSpy).not.toHaveBeenCalled();

    // Tapping Home tab while a native <dialog open> is up dismisses dialog and navigates cleanly
    const dlg2 = /** @type {HTMLDialogElement} */ (document.createElement('dialog'));
    dlg2.setAttribute('open', '');
    dlg2.close = vi.fn(() => {
      dlg2.removeAttribute('open');
      dlg2.dispatchEvent(new Event('close'));
    });
    document.body.appendChild(dlg2);
    const homeTab = /** @type {HTMLElement} */ (document.querySelector('#phone-tabs [data-phone-tab="home"]'));
    homeTab.click();
    expect(dlg2.hasAttribute('open')).toBe(false);
  });

  it('ignores multi-touch secondary pointers (isPrimary: false) and [role="slider"] in iOS left-edge swipe-back', () => {
    document.body.classList.add('phone-shell');
    const onBack = vi.fn();
    const unsub = installEdgeSwipeBack({ canBack: () => true, onBack });
    const content = document.createElement('div');
    const slider = document.createElement('div');
    slider.setAttribute('role', 'slider');
    document.body.append(content, slider);

    // Secondary finger pinch-zoom near left edge must NOT trigger back
    content.dispatchEvent(pointerEv('pointerdown', { clientX: 8, clientY: 200, pointerId: 2, isPrimary: false }));
    content.dispatchEvent(pointerEv('pointermove', { clientX: 50, clientY: 200, pointerId: 2, isPrimary: false }));
    content.dispatchEvent(pointerEv('pointerup', { clientX: 100, clientY: 200, pointerId: 2, isPrimary: false }));
    expect(onBack).not.toHaveBeenCalled();

    // Swiping a slider near left edge must NOT trigger back
    slider.dispatchEvent(pointerEv('pointerdown', { clientX: 8, clientY: 200, pointerId: 1, isPrimary: true }));
    slider.dispatchEvent(pointerEv('pointerup', { clientX: 100, clientY: 200, pointerId: 1, isPrimary: true }));
    expect(onBack).not.toHaveBeenCalled();

    unsub();
  });
});
