/**
 * Kiboto Notification & Confirmation Toast System
 * Displays top-centered notifications below the top navbar (z-index 100000).
 */
import { KibotoEventBus } from './event-bus.js';
import { state } from './state.js';
import { t } from './i18n.js';
import { detailsFor } from './error-details.js';
import { escapeHtml } from './utils.js';
import { sanitizeModalHtml } from './sanitize-html.js';
import { triggerHaptic } from './haptics.js';

let _toastContainer = null;
// a toast's edge colour: information, and a failure (showToast and showActionToast alike)
const EDGE = { info: 'var(--role-primary, #4fd8c4)', error: 'var(--role-danger, #ef4444)' };

function _getOrCreateToastContainer() {
  if (_toastContainer && document.body.contains(_toastContainer)) {
    _aboveModalWindows(_toastContainer);
    return _toastContainer;
  }
  _toastContainer = document.getElementById('top-toast-container');
  if (!_toastContainer) {
    _toastContainer = document.createElement('div');
    _toastContainer.id = 'top-toast-container';
    _toastContainer.setAttribute('role', 'status');
    _toastContainer.setAttribute('aria-live', 'polite');
    _toastContainer.setAttribute('aria-atomic', 'false');
    document.body.appendChild(_toastContainer);
  }
  _aboveModalWindows(_toastContainer);
  return _toastContainer;
}

export function showToast(msg, type = 'error') {
  if (
    state.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    (document.body && document.body.classList.contains('lcd-direct'))
  )
    return;
  triggerHaptic(type === 'success' ? 'success' : type === 'warn' ? 'warning' : 'light');
  _showTopNotification(msg, type);
  KibotoEventBus.emit('toast:show', { msg, type });
}

/**
 * A message with one action button (Undo, Make the folder…).
 * @param {string} msg
 * @param {string} actionText
 * @param {() => unknown} onAction
 * @param {number} [durationMs]
 * @param {'info' | 'error'} [type] 'error' for a failure that offers its fix: red, said at once
 */
export function showActionToast(msg, actionText, onAction, durationMs = 10000, type = 'info') {
  if (
    state.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    (document.body && document.body.classList.contains('lcd-direct'))
  )
    return;
  if (!document.body) return;
  triggerHaptic('light');
  const container = _getOrCreateToastContainer();

  const isErr = type === 'error';
  const toast = document.createElement('div');
  // an error's heading is red like any error toast's (it was the brand colour)
  toast.className = isErr ? 'top-toast-item is-error' : 'top-toast-item';
  toast.style.borderLeft = `4px solid ${isErr ? EDGE.error : EDGE.info}`;
  if (isErr) toast.setAttribute('role', 'alert');
  const tag = isErr ? t('toast.error_heading', 'Error') : t('toast.notification', 'Notification');
  toast.innerHTML = `
    <div class="tst-ico" aria-hidden="true">${isErr ? '⚠️' : '↺'}</div>
    <div class="tst-body">
      <div class="tst-tag">${escapeHtml(tag)}</div>
      <div class="tst-msg">${escapeHtml(msg)}</div>
    </div>
    <button class="top-toast-action-btn tst-act"${UNDO_RE.test(actionText) ? ' aria-keyshortcuts="Control+Z Meta+Z"' : ''}>${escapeHtml(actionText)}</button>
    <button class="top-toast-close tst-close" title="${escapeHtml(t('toast.dismiss', 'Dismiss'))}" data-i18n-title="toast.dismiss" aria-label="${escapeHtml(t('toast.dismiss', 'Dismiss'))}" data-i18n-aria-label="toast.dismiss">&times;</button>
  `;

  if (UNDO_RE.test(actionText)) toast.dataset.undo = '1';
  container.appendChild(toast);

  const actionBtn = toast.querySelector('.top-toast-action-btn');
  if (actionBtn) {
    actionBtn.onclick = () => {
      _dismissToastItem(toast);
      if (typeof onAction === 'function') onAction();
    };
  }

  const closeBtn = toast.querySelector('.top-toast-close');
  if (closeBtn) {
    closeBtn.onclick = () => _dismissToastItem(toast);
  }

  requestAnimationFrame(() => {
    toast.classList.add('show');
  });

  _armDismiss(toast, durationMs);
}

// Words that mark an action as destructive (the button turns red), in the five UI languages
const DESTRUCTIVE_RE =
  /\b(delete|remove|destroy|wipe|format|erase|revoke|reset|clear|uninstall|purge|discard|kill|forget|löschen|entfernen|zurücksetzen|zerstören|vergessen|supprimer|effacer|retirer|détruire|oublier|eliminar|borrar|quitar|destruir|olvidar)\b|删除|移除|清除|清空|销毁|忘记/i;
const GENERIC_TITLES = new Set(['confirm action', 'confirm', 'are you sure?']);
const isGenericTitle = (title) =>
  GENERIC_TITLES.has(
    String(title || '')
      .trim()
      .toLowerCase()
  ) || String(title || '').trim() === t('confirm.title', 'Confirm action');

/** The button label and colour for a confirm dialog (UX-5: verbs, red only when destructive). */
export function confirmButtonFor(title, msg, options = {}) {
  const text = `${title || ''} ${options.okText || ''}`;
  const destructive =
    options.destructive ??
    (DESTRUCTIVE_RE.test(text) || (isGenericTitle(title) && DESTRUCTIVE_RE.test(String(msg || '').slice(0, 60))));
  let label = options.okText;
  if (!label) {
    const plain = String(title || '').trim();
    if (plain && !isGenericTitle(plain) && plain.length <= 28) label = plain.replace(/[?.!…]+$/, '');
    else label = t('confirm.continue', 'Continue');
  }
  return { label, destructive };
}

function _focusables(card) {
  return [...card.querySelectorAll('button, input, textarea, select, [tabindex]:not([tabindex="-1"])')].filter(
    (el) => !el.disabled && el.style.display !== 'none' && !el.closest('[hidden]')
  );
}

// A dialog that was dragged opens in its usual place next time
function resetDraggedPosition(el) {
  for (const prop of ['position', 'left', 'top', 'right', 'bottom', 'margin', 'transition'])
    el.style.removeProperty(prop);
}

export function showConfirmToast(title, msg, onConfirm, onCancel, options = {}) {
  if (typeof msg === 'function') {
    options = onCancel || {};
    onCancel = onConfirm || null;
    onConfirm = msg;
    msg = title;
    title = options.title || t('confirm.title', 'Confirm action');
  }
  if (
    state.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    (document.body && document.body.classList.contains('lcd-direct'))
  )
    return;
  triggerHaptic('warning');
  _showTopConfirm(title, msg, onConfirm, onCancel, options);
  KibotoEventBus.emit('toast:confirm', { title, msg, onConfirm, onCancel, options });
}

/** A confirmation for an action that loses or overwrites something: red, with focus on Cancel,
 *  whatever the language of its words (SET-00). Takes what showConfirmToast takes. */
export function showDangerConfirm(title, msg, onConfirm, onCancel, options = {}) {
  if (typeof msg === 'function')
    return showConfirmToast(title, msg, onConfirm, { ...(onCancel || {}), destructive: true });
  return showConfirmToast(title, msg, onConfirm, onCancel, { ...options, destructive: true });
}

const CONFIRM_TRANSITION_MS = 200;
const TOAST_DISMISS_MS = 200;

function _reducedMotion() {
  try {
    return typeof window !== 'undefined' && Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
  } catch {
    return false;
  }
}

function _cancelConfirmTimers(backdrop) {
  if (!backdrop) return;
  if (backdrop._hideTimer) {
    clearTimeout(backdrop._hideTimer);
    backdrop._hideTimer = 0;
  }
  if (backdrop._openRaf1 && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(backdrop._openRaf1);
    backdrop._openRaf1 = 0;
  }
  if (backdrop._openRaf2 && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(backdrop._openRaf2);
    backdrop._openRaf2 = 0;
  }
}

function _openConfirmAnimated(backdrop, card, onShown) {
  _cancelConfirmTimers(backdrop);
  backdrop.style.display = 'block';
  card.style.display = 'flex';
  card.style.pointerEvents = 'auto';
  const reveal = () => {
    backdrop.classList.add('open');
    card.classList.add('open');
    backdrop.style.opacity = '1';
    card.style.opacity = '1';
    card.style.transform = 'translate3d(-50%, 0, 0) scale(1)';
    onShown?.();
  };
  if (typeof requestAnimationFrame === 'function' && !_reducedMotion()) {
    backdrop._openRaf1 = requestAnimationFrame(() => {
      backdrop._openRaf1 = 0;
      backdrop._openRaf2 = requestAnimationFrame(() => {
        backdrop._openRaf2 = 0;
        reveal();
      });
    });
  } else {
    reveal();
  }
}

function _closeConfirmAnimated(backdrop, card) {
  if (!backdrop || !card) return;
  _cancelConfirmTimers(backdrop);
  backdrop.classList.remove('open');
  card.classList.remove('open');
  backdrop.style.opacity = '0';
  card.style.opacity = '0';
  card.style.pointerEvents = 'none';
  card.style.transform = 'translate3d(-50%, -12px, 0) scale(0.97)';
  const hideNow = () => {
    backdrop._hideTimer = 0;
    backdrop.style.display = 'none';
    card.style.display = 'none';
  };
  if (_reducedMotion()) hideNow();
  else backdrop._hideTimer = setTimeout(hideNow, CONFIRM_TRANSITION_MS);
}

export function hideConfirmToast() {
  const backdrop = document.getElementById('confirm-toast-backdrop');
  const card = document.getElementById('confirm-toast-modal');
  _closeConfirmAnimated(backdrop, card);
}

KibotoEventBus.on('auth:required', hideConfirmToast);
KibotoEventBus.on('auth:logout', hideConfirmToast);

// --- Multi-Toast Notification System (Top-centered stacked) ---
function _showTopNotification(msg, type = 'error') {
  if (!document.body) return;
  const container = _getOrCreateToastContainer();

  // If container already has 3 or more active toasts, auto-dismiss oldest
  const existing = container.querySelectorAll('.top-toast-item');
  if (existing.length >= 3) {
    _dismissToastItem(existing[0]);
  }

  const toast = document.createElement('div');
  toast.className = 'top-toast-item';

  const isSecurity = type === 'security';
  const isErr = type === 'error' || type === 'crit' || isSecurity;
  const isWarn = type === 'warn' || type === 'warning';
  const isSucc = type === 'success' || type === 'ok';

  let borderColor = EDGE.info;
  let icon = 'ℹ️';
  let tagText = t('toast.info', 'Information');
  // heading colours from the theme: the light theme needs darker ones for 4.5:1 (UX-27)
  let tagColor = 'var(--kb-toast-info)';

  if (isErr) {
    borderColor = EDGE.error;
    icon = '⚠️';
    // Security wording only for security events; an ordinary failure is just an error.
    tagText = isSecurity ? t('toast.security_alert', 'Security alert') : t('toast.error_heading', 'Error');
    tagColor = 'var(--kb-toast-err)';
  } else if (isWarn) {
    borderColor = 'var(--role-warning, #f59e0b)';
    icon = '⚠️';
    tagText = t('toast.warning', 'Warning');
    tagColor = 'var(--kb-toast-warn)';
  } else if (isSucc) {
    borderColor = 'var(--role-success, #22c55e)';
    icon = '✅';
    tagText = t('toast.success', 'Done');
    tagColor = 'var(--kb-toast-ok)';
  }

  toast.style.borderLeft = `4px solid ${borderColor}`;
  if (isErr) toast.setAttribute('role', 'alert');
  // UX-22: a translated error keeps the server's own words under "Details"
  const details = isErr ? detailsFor(msg) : '';
  toast.innerHTML = `
    <div class="tst-ico" aria-hidden="true">${icon}</div>
    <div class="tst-body">
      <div style="font-size: var(--kb-fs-xs); font-weight: 800; letter-spacing: 0.8px; text-transform: uppercase; margin-bottom: 2px; color: ${tagColor};">${escapeHtml(tagText)}</div>
      <div class="tst-msg">${escapeHtml(msg)}</div>
      ${details ? `<details class="top-toast-details"><summary>${escapeHtml(t('toast.details', 'Details'))}</summary><div class="top-toast-details-text">${escapeHtml(details)}</div></details>` : ''}
    </div>
    <button class="top-toast-close tst-close" title="${escapeHtml(t('toast.dismiss', 'Dismiss'))}" data-i18n-title="toast.dismiss" aria-label="${escapeHtml(t('toast.dismiss', 'Dismiss'))}" data-i18n-aria-label="toast.dismiss">&times;</button>
  `;

  container.appendChild(toast);

  const closeBtn = toast.querySelector('.top-toast-close');
  if (closeBtn) closeBtn.onclick = () => _dismissToastItem(toast); // its hover is in 18-toasts-dialogs.css

  requestAnimationFrame(() => {
    toast.classList.add('show');
  });

  // UX-27: an error stays until it is closed; anything else goes after a while, but not while
  // the pointer or the keyboard is on it
  if (!isErr) _armDismiss(toast, TOAST_MS);
}

export const TOAST_MS = 6500;

/** Dismisses the toast after ms, paused while it is hovered or focused (UX-27). */
function _armDismiss(toast, ms) {
  toast._remaining = ms;
  const start = () => {
    if (toast._dismissTimer || !toast.isConnected) return;
    toast._startedAt = Date.now();
    toast._dismissTimer = setTimeout(() => _dismissToastItem(toast), toast._remaining);
  };
  const pause = () => {
    if (!toast._dismissTimer) return;
    clearTimeout(toast._dismissTimer);
    toast._dismissTimer = null;
    toast._remaining = Math.max(1500, toast._remaining - (Date.now() - toast._startedAt));
  };
  toast.addEventListener('mouseenter', pause);
  toast.addEventListener('focusin', pause);
  toast.addEventListener('mouseleave', () => {
    if (!toast.contains(document.activeElement)) start();
  });
  toast.addEventListener('focusout', (e) => {
    if (!toast.contains(e.relatedTarget) && !toast.matches(':hover')) start();
  });
  start();
}

// UX-27: Ctrl/Cmd+Z takes the newest Undo offer (outside text fields, where it undoes typing)
const UNDO_RE = /undo|rückgängig|deshacer|annuler|撤销|↺/i;

function _onUndoKey(e) {
  if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || String(e.key).toLowerCase() !== 'z') return;
  const el = /** @type {HTMLElement | null} */ (document.activeElement);
  if (el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))) return;
  const offers = document.querySelectorAll('#top-toast-container .top-toast-item[data-undo] .top-toast-action-btn');
  const newest = offers[offers.length - 1];
  if (!newest) return;
  e.preventDefault();
  newest.click();
}

if (typeof document !== 'undefined' && !document._znUndoKey) {
  document._znUndoKey = true;
  document.addEventListener('keydown', _onUndoKey);
}

function _dismissToastItem(toast) {
  if (!toast || !toast.parentNode || toast._dismissing) return;
  toast._dismissing = true;
  if (toast._dismissTimer) {
    clearTimeout(toast._dismissTimer);
    toast._dismissTimer = null;
  }
  toast.classList.remove('show');
  const removeAndSlideSiblings = () => {
    const parent = toast.parentNode;
    if (!parent) return;
    const reduced = _reducedMotion();
    const siblings = reduced
      ? []
      : Array.from(parent.querySelectorAll('.top-toast-item')).filter(
          (el) => el !== toast && !el._dismissing && typeof el.getBoundingClientRect === 'function'
        );
    const beforeTops = siblings.map((el) => el.getBoundingClientRect().top);
    parent.removeChild(toast);
    if (!siblings.length) return;
    siblings.forEach((el, idx) => {
      if (!el.isConnected || typeof el.animate !== 'function') return;
      const dy = beforeTops[idx] - el.getBoundingClientRect().top;
      if (Math.abs(dy) < 1) return;
      el.animate([{ transform: `translate3d(0, ${dy}px, 0)` }, { transform: 'translate3d(0, 0, 0)' }], {
        duration: 180,
        easing: 'cubic-bezier(0.16, 1, 0.3, 1)',
      });
    });
  };
  if (_reducedMotion()) removeAndSlideSiblings();
  else setTimeout(removeAndSlideSiblings, TOAST_DISMISS_MS);
}

// --- Confirm Toast (Top-centered below navbar with backdrop) ---
/**
 * A native modal window (the snapshot browser, the restore window, the versions of a backup) is
 * in the browser's top layer: everything else on the page is under it and cannot be clicked. A
 * question asked from such a window was drawn underneath, dimmed and dead; the only way on was to
 * close the window (SET-06). While one is open, the question's two elements live inside it.
 * @param {...HTMLElement} elements
 */
function _aboveModalWindows(...elements) {
  const open = [...document.querySelectorAll('dialog[open]')].filter((d) => {
    try {
      return d.matches(':modal');
    } catch {
      return true; // a browser without the selector: an open dialog is taken as modal
    }
  });
  const host = open.at(-1) || document.body;
  for (const el of elements) if (el.parentNode !== host) host.appendChild(el);
}

function _showTopConfirm(title, msg, onConfirm, onCancel, options = {}) {
  if (typeof msg === 'function') {
    options = onCancel || {};
    onCancel = onConfirm || null;
    onConfirm = msg;
    msg = title;
    title = options.title || t('confirm.title', 'Confirm action');
  }
  if (!document.body) return;

  let backdrop = document.getElementById('confirm-toast-backdrop');
  if (!backdrop) {
    backdrop = document.createElement('div');
    backdrop.id = 'confirm-toast-backdrop';
    document.body.appendChild(backdrop);
  }

  let card = document.getElementById('confirm-toast-modal');
  if (!card) {
    card = document.createElement('div');
    card.id = 'confirm-toast-modal';
    card.dataset.dialogChrome = 'alert'; // standard title bar and close button (dialog-chrome.js)
    document.body.appendChild(card);
  }
  _aboveModalWindows(backdrop, card);
  if (card.dataset.mode !== 'confirm') {
    card.dataset.mode = 'confirm';
    card.setAttribute('role', 'alertdialog');
    card.setAttribute('aria-modal', 'true');
    card.setAttribute('aria-labelledby', 'confirm-toast-title');
    card.setAttribute('aria-describedby', 'confirm-toast-msg');
    card.innerHTML = `
      <div class="cfd-head" id="confirm-toast-header-bg" data-dialog-header>
        <div class="cfd-title" id="confirm-toast-title">
          ${t('toast.confirm_title', 'Please confirm')}
        </div>
        <button type="button" id="confirm-toast-close" class="win-btn close-btn" title="${t('jobs.cancel', 'Cancel')}" data-i18n-title="jobs.cancel" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
      </div>
      <div class="cfd-body">
        <div id="confirm-toast-msg" class="cfd-msg"></div>
        <div class="cfd-actions">
          <button id="confirm-toast-eject" class="btn-pill-toggle is-danger is-small" style="display: none; margin-right: auto;" title="${t('ui.safely_unmount_and_eject_card', 'Safely unmount and eject card')}" data-i18n-title="ui.safely_unmount_and_eject_card">⏏ ${t('toast.eject', 'Eject')}</button>
          <button id="confirm-toast-cancel" class="btn-pill-toggle is-small">${t('common.cancel', 'Cancel')}</button>
          <button id="confirm-toast-ok" class="cfd-ok">${t('toast.confirm', 'Confirm')}</button>
        </div>
      </div>
    `;
  }

  const titleEl = document.getElementById('confirm-toast-title');
  const msgEl = document.getElementById('confirm-toast-msg');
  const closeBtn = document.getElementById('confirm-toast-close');
  const cancelBtn = document.getElementById('confirm-toast-cancel');
  const okBtn = /** @type {HTMLButtonElement} */ (document.getElementById('confirm-toast-ok'));
  const ejectBtn = document.getElementById('confirm-toast-eject');
  const headerBg = document.getElementById('confirm-toast-header-bg');

  const isStandby = title && title.toLowerCase().includes('standby');
  const isMedia =
    options.isMedia ||
    (title &&
      (title.toLowerCase().includes('media') ||
        title.toLowerCase().includes('ingest') ||
        title.toLowerCase().includes('card') ||
        title.toLowerCase().includes('import')));
  const isUpdate =
    options.isUpdate || (title && (title.toLowerCase().includes('update') || title.toLowerCase().includes('upgrade')));

  const safeTitle = escapeHtml(title || t('confirm.title', 'Confirm action'));
  let safeMsg;
  if (options.allowHtml === false) {
    safeMsg = escapeHtml(msg || '');
  } else if (options.allowHtml || (msg && /<[a-z0-9]+/i.test(msg))) {
    safeMsg = sanitizeModalHtml(msg || '');
  } else {
    safeMsg = escapeHtml(msg || '');
  }

  if (isMedia) {
    titleEl.innerHTML = `<span aria-hidden="true">📷</span> ${safeTitle}`;
    okBtn.innerHTML = options.okText ? escapeHtml(options.okText) : '📥 Import Media';
    okBtn.style.background = 'linear-gradient(135deg, var(--role-primary, #33cdb8), var(--role-primary, #33cdb8))';
    okBtn.style.border = '1px solid var(--role-primary, #33cdb8)';
    okBtn.style.color = '#fff';
    headerBg.style.background = 'var(--role-primary-soft, rgba(51, 205, 184, 0.12))';
    titleEl.style.color = 'var(--role-primary-text, #4fd8c4)';
  } else if (isStandby) {
    titleEl.innerHTML = `<span aria-hidden="true">⚡</span> ${safeTitle}`;
    okBtn.innerHTML = options.okText ? escapeHtml(options.okText) : '⚡ Wake & Inspect';
    okBtn.style.background = 'var(--role-warning, #fbbf24)';
    okBtn.style.border = '1px solid var(--role-warning, #f59e0b)';
    okBtn.style.color = 'var(--role-on-warning, #0a1113)';
    headerBg.style.background = 'var(--role-warning-soft, rgba(245, 158, 11, 0.08))';
    titleEl.style.color = 'var(--role-warning-text, #fbbf24)';
  } else if (isUpdate) {
    titleEl.innerHTML = `<span aria-hidden="true">⬆️</span> ${safeTitle}`;
    okBtn.innerHTML = options.okText ? escapeHtml(options.okText) : '⬆️ Update Now';
    okBtn.style.background = 'linear-gradient(135deg, var(--role-warning, #f59e0b), var(--role-warning, #d97706))';
    okBtn.style.border = '1px solid var(--role-warning, #f59e0b)';
    okBtn.style.color = 'var(--role-on-warning, #0a1113)';
    okBtn.style.fontWeight = '700';
    headerBg.style.background = 'var(--role-warning-soft, rgba(245, 158, 11, 0.14))';
    titleEl.style.color = 'var(--role-warning-text, #fbbf24)';
  } else {
    const { label, destructive } = confirmButtonFor(title, msg, options);
    card.dataset.destructive = destructive ? 'true' : 'false';
    // a plain question: the title alone, no chat bubble or bin before it (ui-confirm-dialog-icons)
    titleEl.innerHTML = options.icon ? `<span aria-hidden="true">${options.icon}</span> ${safeTitle}` : safeTitle;
    okBtn.innerHTML = escapeHtml(label);
    if (destructive) {
      okBtn.style.background = 'var(--kb-confirm-danger)';
      okBtn.style.border = '1px solid var(--kb-confirm-danger-line)';
      headerBg.style.background = 'var(--role-danger-soft, rgba(239, 68, 68, 0.1))';
      titleEl.style.color = 'var(--kb-confirm-danger-title)';
      card.style.borderColor = 'rgba(239, 68, 68, 0.45)';
      card.style.boxShadow = 'var(--kb-elev-4, 0 24px 60px rgba(0, 0, 0, 0.9), 0 0 30px rgba(239, 68, 68, 0.15))';
    } else {
      okBtn.style.background = 'var(--kb-confirm-ok)';
      okBtn.style.border = '1px solid var(--kb-confirm-ok-line)';
      headerBg.style.background = 'var(--role-primary-soft, rgba(51, 205, 184, 0.1))';
      titleEl.style.color = 'var(--kb-confirm-title)';
      card.style.borderColor = '';
      card.style.boxShadow = '';
    }
    okBtn.style.color = '#fff';
  }

  cancelBtn.innerHTML = options.cancelText ? escapeHtml(options.cancelText) : escapeHtml(t('confirm.cancel', 'Cancel'));
  msgEl.innerHTML = safeMsg;

  // UX-6: big deletes ask to type the name first
  card.querySelector('#confirm-toast-type')?.remove();
  let typeInput = null;
  okBtn.disabled = false;
  okBtn.style.opacity = '';
  if (options.typeToConfirm) {
    const expected = String(options.typeToConfirm);
    const wrap = document.createElement('div');
    wrap.id = 'confirm-toast-type';
    wrap.style.marginTop = '12px';
    wrap.innerHTML = `<label for="confirm-toast-type-input" class="cfd-type-label"></label>
      <input id="confirm-toast-type-input" type="text" autocomplete="off" spellcheck="false" class="cfd-type-input" />`;
    wrap.querySelector('label').textContent = t('confirm.type_to_confirm', 'Type {name} to confirm', {
      name: expected,
    });
    msgEl.after(wrap);
    typeInput = wrap.querySelector('input');
    const sync = () => {
      const ok = typeInput.value.trim() === expected;
      okBtn.disabled = !ok;
      okBtn.style.opacity = ok ? '' : '0.45';
    };
    typeInput.addEventListener('input', sync);
    sync();
  }
  // a tick under the question (off), its state given to onConfirm; `note` says what ticking it means
  card.querySelector('#confirm-toast-tick')?.remove();
  let tickBox = null;
  if (options.tick) {
    const wrap = document.createElement('div');
    wrap.id = 'confirm-toast-tick';
    wrap.className = 'cfd-tick';
    const label = document.createElement('label');
    label.className = 'cfd-type-label';
    const box = document.createElement('input');
    box.type = 'checkbox';
    const words = document.createElement('span');
    words.textContent = options.tick.label;
    label.append(box, ' ', words);
    const note = document.createElement('p');
    note.className = options.tick.calm ? 'cfd-tick-note is-calm' : 'cfd-tick-note'; // calm: ticking it keeps something
    note.setAttribute('aria-live', 'polite');
    wrap.append(label, note);
    (card.querySelector('#confirm-toast-type') || msgEl).after(wrap);
    tickBox = box;
    const said = () => (note.textContent = options.tick.note?.(box.checked) || '');
    box.addEventListener('change', said);
    said();
  }
  const returnFocusTo = /** @type {HTMLElement | null} */ (document.activeElement);

  if (options.onEject && ejectBtn) {
    ejectBtn.style.display = 'block';
    ejectBtn.innerHTML = options.ejectText || `⏏ ${escapeHtml(t('toast.eject', 'Eject'))}`;
    // the third button is red for "Eject"; a caller with another third answer says how it looks
    ejectBtn.className = options.ejectClass || 'btn-pill-toggle is-danger is-small';
  } else if (ejectBtn) {
    ejectBtn.style.display = 'none';
  }

  resetDraggedPosition(card);
  _openConfirmAnimated(backdrop, card, () => {
    // UX-5: focus moves into the dialog; a destructive action starts on Cancel
    const start = typeInput || (card.dataset.destructive === 'true' ? cancelBtn : okBtn);
    try {
      start.focus({ preventScroll: true });
    } catch {
      start.focus();
    }
  });

  const cleanup = () => {
    _closeConfirmAnimated(backdrop, card);
    closeBtn.removeEventListener('click', onCancelClick);
    cancelBtn.removeEventListener('click', onCancelClick);
    backdrop.removeEventListener('click', onCancelClick);
    okBtn.removeEventListener('click', onOkClick);
    if (ejectBtn) ejectBtn.removeEventListener('click', onEjectClick);
    document.removeEventListener('keydown', onKeyDown);
    if (returnFocusTo && typeof returnFocusTo.focus === 'function' && document.contains(returnFocusTo)) {
      try {
        returnFocusTo.focus({ preventScroll: true });
      } catch {
        /* the element went away */
      }
    }
  };

  const onCancelClick = (e) => {
    if (e) e.preventDefault();
    cleanup();
    if (onCancel) onCancel();
  };
  const onOkClick = (e) => {
    if (e) e.preventDefault();
    if (okBtn.disabled) return;
    cleanup();
    if (onConfirm) onConfirm(tickBox ? { ticked: tickBox.checked } : undefined);
  };
  const onEjectClick = (e) => {
    if (e) e.preventDefault();
    cleanup();
    if (options.onEject) options.onEject();
  };
  const onKeyDown = (e) => {
    if (e.key === 'Escape') {
      onCancelClick(e);
    } else if (e.key === 'Enter' && e.target === typeInput) {
      onOkClick(e);
    } else if (e.key === 'Tab') {
      // UX-5: Tab stays inside the dialog
      const items = _focusables(card);
      if (!items.length) return;
      const i = items.indexOf(document.activeElement);
      const next = e.shiftKey ? (i <= 0 ? items.length - 1 : i - 1) : i === -1 || i === items.length - 1 ? 0 : i + 1;
      e.preventDefault();
      items[next].focus();
    }
  };

  closeBtn.addEventListener('click', onCancelClick);
  cancelBtn.addEventListener('click', onCancelClick);
  backdrop.addEventListener('click', onCancelClick);
  okBtn.addEventListener('click', onOkClick);
  if (ejectBtn && options.onEject) ejectBtn.addEventListener('click', onEjectClick);
  document.addEventListener('keydown', onKeyDown);
}

export function showPromptToast(title, msg, defaultVal, onConfirm, onCancel = null, options = {}) {
  if (
    state.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    (document.body && document.body.classList.contains('lcd-direct'))
  )
    return;
  if (!document.body) return;

  let backdrop = document.getElementById('confirm-toast-backdrop');
  if (!backdrop) {
    backdrop = document.createElement('div');
    backdrop.id = 'confirm-toast-backdrop';
    document.body.appendChild(backdrop);
  }

  let card = document.getElementById('confirm-toast-modal');
  if (!card) {
    card = document.createElement('div');
    card.id = 'confirm-toast-modal';
    card.dataset.dialogChrome = 'alert'; // standard title bar and close button (dialog-chrome.js)
    document.body.appendChild(card);
  }
  _aboveModalWindows(backdrop, card);

  card.dataset.mode = 'prompt';
  card.setAttribute('role', 'dialog');
  card.setAttribute('aria-modal', 'true');
  card.setAttribute('aria-labelledby', 'confirm-toast-title');

  const inputType = options.inputType || 'text';
  const okText = options.okText || t('toast.confirm', 'Confirm');
  const cancelText = options.cancelText || t('common.cancel', 'Cancel');
  const icon = options.icon || '✏️';
  const placeholder = options.placeholder || '';

  const isTextarea = inputType === 'textarea';
  const inputHtml = isTextarea
    ? `<textarea id="prompt-toast-input" placeholder="${escapeHtml(placeholder)}" class="pmt-area">${escapeHtml(defaultVal || '')}</textarea>`
    : `<input type="${inputType}" id="prompt-toast-input" placeholder="${escapeHtml(placeholder)}" class="pmt-input" value="${escapeHtml(defaultVal || '')}" />`;

  const safePromptMsg =
    options.allowHtml === false
      ? escapeHtml(msg || '')
      : options.allowHtml || (msg && /<[a-z0-9]+/i.test(msg))
        ? sanitizeModalHtml(msg || '')
        : escapeHtml(msg || '');

  card.innerHTML = `
    <div class="pmt-head" id="confirm-toast-header-bg" data-dialog-header>
      <div class="pmt-title" id="confirm-toast-title">
        <span>${icon}</span> ${escapeHtml(title || 'Rename')}
      </div>
      <button type="button" id="confirm-toast-close" class="win-btn close-btn" title="${t('jobs.cancel', 'Cancel')}" data-i18n-title="jobs.cancel" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
    </div>
    <div class="cfd-body">
      <div class="pmt-msg">${safePromptMsg}</div>
      ${inputHtml}
      <div class="cfd-actions">
        <button id="confirm-toast-cancel" class="btn-pill-toggle is-small">${escapeHtml(cancelText)}</button>
        <button id="confirm-toast-ok" class="btn-pill-toggle is-primary is-small">${escapeHtml(okText)}</button>
      </div>
    </div>
  `;

  resetDraggedPosition(card);
  _openConfirmAnimated(backdrop, card, () => {
    const input = document.getElementById('prompt-toast-input');
    if (input) {
      input.focus();
      input.select();
    }
  });

  const cleanup = () => {
    _closeConfirmAnimated(backdrop, card);
    document.removeEventListener('keydown', onKeyDown);
  };

  const onCancelClick = (e) => {
    if (e) e.preventDefault();
    cleanup();
    if (onCancel) onCancel();
  };

  const onOkClick = (e) => {
    if (e) e.preventDefault();
    const input = document.getElementById('prompt-toast-input');
    const val = input ? input.value : '';
    cleanup();
    if (onConfirm) onConfirm(val);
  };

  const onKeyDown = (e) => {
    if (e.key === 'Escape') {
      onCancelClick(e);
    }
  };

  document.getElementById('confirm-toast-close').onclick = onCancelClick;
  document.getElementById('confirm-toast-cancel').onclick = onCancelClick;
  backdrop.onclick = onCancelClick;
  document.getElementById('confirm-toast-ok').onclick = onOkClick;
  const inputEl = document.getElementById('prompt-toast-input');
  if (inputEl) {
    inputEl.onkeydown = (e) => {
      if (isTextarea) {
        if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
          e.preventDefault();
          onOkClick(e);
        }
      } else {
        if (e.key === 'Enter') {
          e.preventDefault();
          onOkClick(e);
        }
      }
    };
  }
  document.addEventListener('keydown', onKeyDown);
}

export { showBottomSheet } from './mobile-sheet.js';
