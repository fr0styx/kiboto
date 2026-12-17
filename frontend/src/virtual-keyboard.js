/**
 * Virtual keyboard viewport manager (Wave 4).
 * Loaded lazily on phone/touch viewports so desktop first load pays 0 B.
 * Tracks window.visualViewport height/offset, publishes --kb-vvh and --kb-kb-h
 * on <html>, and toggles body.kb-keyboard-open when a soft keyboard (> 120px)
 * is open with an editable control focused.
 */

export const KEYBOARD_THRESHOLD_PX = 120;

const NON_TEXT_INPUT_TYPES = new Set([
  'button',
  'checkbox',
  'color',
  'file',
  'hidden',
  'image',
  'radio',
  'range',
  'reset',
  'submit',
]);

/**
 * True when el is an active text-editable control that brings up a soft keyboard.
 * @param {Element | null | undefined} el
 * @returns {boolean}
 */
export function isEditableTarget(el) {
  if (!el || el.nodeType !== 1) return false;
  const h = /** @type {HTMLElement} */ (el);
  if (h.classList?.contains('xterm-helper-textarea')) return true;
  const tag = h.tagName;
  if (tag === 'TEXTAREA') {
    const ta = /** @type {HTMLTextAreaElement} */ (el);
    return !ta.disabled && !ta.readOnly;
  }
  if (tag === 'INPUT') {
    const inp = /** @type {HTMLInputElement} */ (el);
    if (inp.disabled || inp.readOnly) return false;
    const type = (inp.getAttribute('type') || 'text').toLowerCase();
    return !NON_TEXT_INPUT_TYPES.has(type);
  }
  if (h.hasAttribute('contenteditable')) {
    const val = (h.getAttribute('contenteditable') || '').toLowerCase();
    return val !== 'false';
  }
  return Boolean(h.isContentEditable);
}

/**
 * Measures window.visualViewport and updates CSS custom properties & body class.
 * @param {Window & typeof globalThis} [win]
 * @param {Document} [doc]
 * @returns {{ vvh: number, keyboardHeight: number, open: boolean }}
 */
export function syncVirtualKeyboard(
  win = typeof window !== 'undefined' ? window : /** @type {any} */ (null),
  doc = typeof document !== 'undefined' ? document : /** @type {any} */ (null)
) {
  const root = doc?.documentElement;
  const body = doc?.body;
  const vv = win?.visualViewport;
  if (!vv || !root) {
    if (root) {
      root.style.setProperty('--kb-vvh', '100dvh');
      root.style.setProperty('--kb-kb-h', '0px');
    }
    body?.classList?.remove('kb-keyboard-open');
    return { vvh: 0, keyboardHeight: 0, open: false };
  }
  const vvh = Math.max(0, Math.round(Number(vv.height) || 0));
  const innerH = Math.max(0, Number(win.innerHeight) || 0);
  const scale = Number(vv.scale) || 1;
  if (scale > 1.05) {
    root.style.setProperty('--kb-vvh', `${innerH || vvh}px`);
    root.style.setProperty('--kb-kb-h', '0px');
    body?.classList?.remove('kb-keyboard-open');
    return { vvh: innerH || vvh, keyboardHeight: 0, open: false };
  }
  const offsetTop = Math.max(0, Number(vv.offsetTop) || 0);
  const keyboardHeight = Math.max(0, Math.round(innerH - vvh - offsetTop));
  root.style.setProperty('--kb-vvh', `${vvh}px`);
  root.style.setProperty('--kb-kb-h', `${keyboardHeight}px`);
  const open = keyboardHeight > KEYBOARD_THRESHOLD_PX && isEditableTarget(doc.activeElement);
  body?.classList?.toggle('kb-keyboard-open', open);
  return { vvh, keyboardHeight, open };
}

/** @type {AbortController | null} */
let _ctrl = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _blurTimer = null;

/**
 * Tears down virtual keyboard listeners and resets CSS state.
 * @param {Document} [doc]
 */
export function teardownVirtualKeyboard(doc = typeof document !== 'undefined' ? document : /** @type {any} */ (null)) {
  if (_blurTimer !== null) {
    clearTimeout(_blurTimer);
    _blurTimer = null;
  }
  _ctrl?.abort();
  _ctrl = null;
  const root = doc?.documentElement;
  if (root) {
    root.style.removeProperty('--kb-vvh');
    root.style.removeProperty('--kb-kb-h');
  }
  doc?.body?.classList?.remove('kb-keyboard-open');
}

/**
 * Installs visualViewport & focus listeners once. Returns a teardown function.
 * @param {Window & typeof globalThis} [win]
 * @param {Document} [doc]
 * @returns {() => void}
 */
export function initVirtualKeyboard(
  win = typeof window !== 'undefined' ? window : /** @type {any} */ (null),
  doc = typeof document !== 'undefined' ? document : /** @type {any} */ (null)
) {
  if (!win || !doc) return () => {};
  if (_ctrl) {
    syncVirtualKeyboard(win, doc);
    return () => teardownVirtualKeyboard(doc);
  }
  _ctrl = new AbortController();
  const { signal } = _ctrl;
  const sync = () => syncVirtualKeyboard(win, doc);
  const vv = win.visualViewport;
  if (vv && typeof vv.addEventListener === 'function') {
    vv.addEventListener('resize', sync, { passive: true, signal });
    vv.addEventListener('scroll', sync, { passive: true, signal });
  }
  win.addEventListener('resize', sync, { passive: true, signal });
  doc.addEventListener('focusin', sync, { passive: true, signal });
  doc.addEventListener(
    'focusout',
    () => {
      if (_blurTimer !== null) clearTimeout(_blurTimer);
      _blurTimer = setTimeout(() => {
        _blurTimer = null;
        if (!signal.aborted) sync();
      }, 0);
    },
    { passive: true, signal }
  );
  sync();
  return () => teardownVirtualKeyboard(doc);
}
