/**
 * A panel over the picture (timeline, compare, editor, look-alikes): a title bar with a close
 * button and room for actions. Escape (through the viewer) or the button closes it, and focus
 * goes back to where it was.
 */
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { ICONS } from '../viewer-kit.js';

function panelHtml(/** @type {string} */ title) {
  const close = escapeHtml(t('iv.panel_close', 'Close (Esc)'));
  return `<header class="iv-panel-head"><h2 class="iv-panel-title">${escapeHtml(title)}</h2><div class="iv-panel-actions"></div><button type="button" class="quicklook-close-btn iv-panel-close" title="${close}" aria-label="${close}">${ICONS.close}</button></header><div class="iv-panel-body"></div>`;
}

/**
 * @param {HTMLElement} body the viewer's body
 * @param {string} title
 * @param {{onClose?: () => void, cls?: string}} [opts]
 */
export function createPanel(body, title, opts = {}) {
  const prior = /** @type {HTMLElement|null} */ (
    document.activeElement instanceof HTMLElement ? document.activeElement : null
  );
  const el = document.createElement('section');
  el.className = `iv-panel${opts.cls ? ` ${opts.cls}` : ''}`;
  el.setAttribute('role', 'region');
  el.setAttribute('aria-label', title);
  el.tabIndex = -1;
  el.innerHTML = panelHtml(title);
  body.appendChild(el);
  const actions = /** @type {HTMLElement} */ (el.querySelector('.iv-panel-actions'));
  const content = /** @type {HTMLElement} */ (el.querySelector('.iv-panel-body'));
  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    el.remove();
    opts.onClose?.();
    if (prior && prior.isConnected) {
      try {
        prior.focus({ preventScroll: true });
      } catch (_) {
        // gone meanwhile
      }
    }
  };
  /** @type {HTMLElement} */ (el.querySelector('.iv-panel-close')).addEventListener('click', (e) => {
    e.stopPropagation();
    close();
  });
  // clicks and drags inside stay inside (not a swipe on the picture underneath)
  el.addEventListener('pointerdown', (e) => e.stopPropagation());
  el.addEventListener('click', (e) => e.stopPropagation());
  try {
    el.focus({ preventScroll: true });
  } catch (_) {
    // focus is a nicety
  }
  return {
    el,
    actions,
    content,
    close,
    get closed() {
      return closed;
    },
  };
}

/** Text shown in a panel while it loads, or when there is nothing (role=status, read out). */
export function statusHtml(/** @type {string} */ text) {
  return `<p class="iv-panel-status" role="status">${escapeHtml(text)}</p>`;
}
