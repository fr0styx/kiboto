/**
 * Opt-in Canvas overlay primitives (<dialog class="kb-dialog"> and <dialog class="kb-sheet">).
 * Lazy-loaded (never imported on desktop boot) so desktop first-load budget stays unchanged.
 * Handles showModal(), Escape dismissal, backdrop click, sheet swipe-to-dismiss, and focus restore.
 */
import '../styles/sheet-lazy.css';
import { html, raw } from '../html.js';
import { t } from '../i18n.js';
import { attachSheetSwipe } from '../mobile-sheet.js';

let _seq = 0;
const _openers = new WeakMap();
const _cleanups = new WeakMap();
const _onCloses = new WeakMap();

/** @param {HTMLElement | null} opener */
function restoreOpenerFocus(opener) {
  if (!opener || !opener.isConnected || typeof opener.focus !== 'function') return;
  try {
    opener.focus({ preventScroll: true });
  } catch {
    opener.focus();
  }
}

/**
 * Closes a Canvas dialog or sheet cleanly and restores keyboard focus to its opener.
 * @param {HTMLDialogElement | null} dlg
 * @param {string} [returnValue]
 */
export function closeCanvasDialog(dlg, returnValue) {
  if (!dlg) return;
  const opener = _openers.get(dlg) || null;
  _openers.delete(dlg);
  const notify = _onCloses.get(dlg) || null;
  _onCloses.delete(dlg);
  const cleanup = _cleanups.get(dlg);
  if (cleanup) {
    _cleanups.delete(dlg);
    cleanup(true);
  }
  const wasOpen = Boolean(dlg.open || dlg.hasAttribute('open'));
  if (returnValue !== undefined) dlg.returnValue = returnValue;
  if (typeof dlg.close === 'function' && dlg.open) {
    if (returnValue !== undefined) dlg.close(returnValue);
    else dlg.close();
  } else if (wasOpen) {
    dlg.removeAttribute('open');
  }
  if (wasOpen || notify) notify?.(dlg.returnValue || '');
  if (opener) queueMicrotask(() => restoreOpenerFocus(opener));
}

/**
 * Opens an existing <dialog class="kb-dialog"> or <dialog class="kb-sheet"> with showModal(),
 * Escape, backdrop click, close-button clicks, swipe dismissal (for sheets), and focus restore.
 * @param {HTMLDialogElement} dlg
 * @param {{ closeOnBackdrop?: boolean, onClose?: (returnValue: string) => void }} [opts]
 * @returns {{ dialog: HTMLDialogElement, close: (returnValue?: string) => void }}
 */
export function openCanvasDialog(dlg, opts = {}) {
  const prevCleanup = _cleanups.get(dlg);
  if (prevCleanup) {
    _cleanups.delete(dlg);
    prevCleanup(true);
  }
  const { closeOnBackdrop = true, onClose } = opts;
  const prevOnClose = _onCloses.get(dlg);
  if (prevOnClose) _onCloses.delete(dlg);
  const opener =
    document.activeElement instanceof HTMLElement && document.activeElement !== document.body
      ? document.activeElement
      : null;
  if (opener) _openers.set(dlg, opener);

  let closed = false;
  const notifyClose = (val) => {
    if (closed) return;
    closed = true;
    onClose?.(val);
  };
  _onCloses.set(dlg, notifyClose);

  const close = (returnValue) => closeCanvasDialog(dlg, returnValue);

  const onClick = (e) => {
    const target = e.target;
    if (target instanceof Element && target.closest('[data-dialog-close], .kb-dialog-close, [data-sheet-x]')) {
      e.preventDefault();
      close('dismiss');
      return;
    }
    if (closeOnBackdrop && target === dlg) {
      const rect = dlg.getBoundingClientRect();
      const inside =
        rect.width > 0 &&
        rect.height > 0 &&
        e.clientX >= rect.left &&
        e.clientX <= rect.right &&
        e.clientY >= rect.top &&
        e.clientY <= rect.bottom;
      if (!inside) close('backdrop');
    }
  };

  const onCancel = (e) => {
    e.preventDefault();
    close('cancel');
  };

  const onNativeClose = () => {
    const prevOpener = _openers.get(dlg) || null;
    _openers.delete(dlg);
    _onCloses.delete(dlg);
    const cleanup = _cleanups.get(dlg);
    if (cleanup) {
      _cleanups.delete(dlg);
      cleanup();
    }
    if (prevOpener) queueMicrotask(() => restoreOpenerFocus(prevOpener));
    notifyClose(dlg.returnValue || '');
  };

  dlg.addEventListener('click', onClick);
  dlg.addEventListener('cancel', onCancel);
  dlg.addEventListener('close', onNativeClose, { once: true });

  const isPhoneViewport = typeof window !== 'undefined' && Boolean(window.matchMedia?.('(max-width: 640px)').matches);
  const allowSwipe =
    dlg.classList.contains('kb-sheet') && (!dlg.classList.contains('kb-sheet--side') || isPhoneViewport);
  const detachSwipe = allowSwipe ? attachSheetSwipe(dlg, () => close('swipe')) : null;

  _cleanups.set(dlg, (removeClose = true) => {
    dlg.removeEventListener('click', onClick);
    dlg.removeEventListener('cancel', onCancel);
    if (removeClose) dlg.removeEventListener('close', onNativeClose);
    detachSwipe?.();
  });

  if (!dlg.open) {
    if (typeof dlg.showModal === 'function') {
      try {
        dlg.showModal();
      } catch {
        dlg.setAttribute('open', '');
      }
    } else {
      dlg.setAttribute('open', '');
    }
  }

  return { dialog: dlg, close };
}

/**
 * Builds, mounts, and opens a semantic Canvas <dialog class="kb-dialog"> or right-docked
 * <dialog class="kb-sheet kb-sheet--side">, removing it from the DOM once closed.
 * @param {{
 *   id?: string,
 *   title: string,
 *   subtitle?: string,
 *   icon?: string,
 *   size?: 'sm' | 'md' | 'lg',
 *   variant?: 'dialog' | 'sheet',
 *   bodyHtml?: string | { __html: string },
 *   footerHtml?: string | { __html: string },
 *   closeOnBackdrop?: boolean,
 *   onClose?: (returnValue: string) => void,
 * }} opts
 * @returns {{ dialog: HTMLDialogElement, close: (returnValue?: string) => void }}
 */
export function createCanvasDialog(opts) {
  const {
    id,
    title,
    subtitle = '',
    icon = '',
    size = 'md',
    variant = 'dialog',
    bodyHtml = '',
    footerHtml = '',
    closeOnBackdrop = true,
    onClose,
  } = opts;
  const uid = id || `kb-dlg-${++_seq}`;
  const titleId = `${uid}-title`;
  const subId = subtitle ? `${uid}-sub` : '';
  const isSheet = variant === 'sheet';

  const dlg = document.createElement('dialog');
  dlg.id = uid;
  dlg.className = isSheet
    ? 'kb-sheet kb-sheet--side'
    : `kb-dialog${size === 'sm' ? ' kb-dialog--sm' : size === 'lg' ? ' kb-dialog--lg' : ''}`;
  if (isSheet) dlg.dataset.sheet = 'side';
  dlg.setAttribute('aria-labelledby', titleId);
  if (subId) dlg.setAttribute('aria-describedby', subId);

  const iconPart = icon
    ? html`<span class="kb-dialog-icon" aria-hidden="true"><svg class="ic" aria-hidden="true"><use href="${icon}"/></svg></span>`
    : '';
  const bodyContent = typeof bodyHtml === 'string' ? raw(bodyHtml) : bodyHtml;
  const footContent = typeof footerHtml === 'string' ? raw(footerHtml) : footerHtml;
  const footPart = footerHtml
    ? html`<footer class="kb-dialog-foot${isSheet ? ' kb-sheet-foot' : ''}">${footContent}</footer>`
    : '';

  dlg.innerHTML = html`
    <header class="kb-dialog-head${isSheet ? ' kb-sheet-head' : ''}">
      ${iconPart}
      <div class="kb-dialog-titles">
        <h2 class="kb-dialog-title" id="${titleId}">${title}</h2>
        ${subtitle ? html`<p class="kb-dialog-sub" id="${subId}">${subtitle}</p>` : ''}
      </div>
      <button type="button" class="kb-dialog-close" data-dialog-close aria-label="${t('common.close', 'Close')}" data-i18n-aria-label="common.close">×</button>
    </header>
    <div class="kb-dialog-body${isSheet ? ' kb-sheet-body' : ''}">${bodyContent}</div>
    ${footPart}
  `;

  document.body.appendChild(dlg);
  return openCanvasDialog(dlg, {
    closeOnBackdrop,
    onClose: (val) => {
      onClose?.(val);
      dlg.remove();
    },
  });
}
