/**
 * One dialog frame for the File Explorer's phase 2 dialogs (Properties, Rename several): a name,
 * the keyboard kept inside, Esc to close, the focus given back. It looks like the clash dialog.
 */
import { t } from '../i18n.js';

/**
 * Opens a dialog with `title` over the page; returns its parts. `wide` for a larger one.
 * @param {{ id: string, title: string, wide?: boolean, onClose?: () => void }} opts
 */
export function openFmDialog({ id, title, wide = false, onClose }) {
  document.getElementById(id)?.remove();
  const back = /** @type {HTMLElement | null} */ (document.activeElement);
  const host = document.createElement('div');
  host.id = id;
  host.className = 'smart-modal-backdrop open fm-collision-layer';
  host.style.display = 'flex';
  const box = document.createElement('div');
  box.className = `fm-collision-dialog glassmorphic-card fm-dlg${wide ? ' fm-dlg-wide' : ''}`;
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'true');
  box.setAttribute('aria-labelledby', `${id}-title`);
  const head = document.createElement('div');
  head.className = 'fm-clash-head';
  const h = document.createElement('h3');
  h.id = `${id}-title`;
  h.className = 'fm-clash-title';
  h.textContent = title;
  const x = document.createElement('button');
  x.type = 'button';
  x.className = 'fm-clash-x';
  x.textContent = '✕';
  x.title = t('common.close', 'Close');
  x.setAttribute('aria-label', t('common.close', 'Close'));
  head.append(h, x);
  const body = document.createElement('div');
  body.className = 'fm-dlg-body';
  const actions = document.createElement('div');
  actions.className = 'fm-clash-actions';
  box.append(head, body, actions);
  host.append(box);
  document.body.append(host);
  let open = true;
  const close = () => {
    if (!open) return;
    open = false;
    host.remove();
    if (back && back.isConnected && typeof back.focus === 'function') back.focus();
    onClose?.();
  };
  x.addEventListener('click', close);
  host.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      close();
    } else if (e.key === 'Tab') keepInside(e, box);
  });
  host.addEventListener('click', (e) => {
    if (e.target === host) close();
  });
  return { host, box, body, actions, title: h, close, isOpen: () => open };
}

function keepInside(e, box) {
  const items = /** @type {HTMLElement[]} */ ([
    ...box.querySelectorAll('button, input, select, textarea, a[href], [tabindex="0"]'),
  ]).filter((el) => !el.hidden && !(/** @type {any} */ (el).disabled));
  if (!items.length) return;
  const first = items[0];
  const last = items[items.length - 1];
  if (e.shiftKey && document.activeElement === first) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && document.activeElement === last) {
    e.preventDefault();
    first.focus();
  }
}

/** A button for a dialog's actions row. */
export function dlgButton(label, cls = '') {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = `btn-pill-toggle${cls ? ` ${cls}` : ''}`;
  b.textContent = label;
  return b;
}

/** One "name: value" row; `value` may be a node. */
export function infoRow(label, value) {
  const row = document.createElement('div');
  row.className = 'fm-prop-row';
  const k = document.createElement('span');
  k.className = 'fm-prop-key';
  k.textContent = label;
  const v = document.createElement('span');
  v.className = 'fm-prop-val';
  if (value instanceof Node) v.append(value);
  else v.textContent = String(value ?? '');
  row.append(k, v);
  return row;
}
