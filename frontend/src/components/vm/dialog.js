/**
 * The small dialogs of the VM rebuild (why it stopped, details, backups, copy, export): one
 * backdrop, a title, a body and a footer; a dialog to screen readers, the focus kept inside, Escape
 * and the close button close it, and the focus goes back where it was.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { trapFocus } from '../../utils.js';
import { asDialog } from './dialog-a11y.js';

/**
 * keepOpen: while it answers true, a click on the backdrop or Escape leaves the dialog open (its own
 * Close buttons still close it), e.g. while it shows something that is shown only once.
 * host: a window to fill instead of a dialog over the page (the new machine inside the VM window).
 * sheet: raised from the bottom over the dimmed page, as on a phone (a machine's sheet): no title bar,
 *   a grabber on top that closes it (as a tap beside it and Escape do); the body names what it is for.
 * head: markup in place of the plain title (a badge and a line under it); title still names the dialog.
 * aside: markup at the end of the title row of a page that fills a window (`host`): the board's page
 *   head is ✕, the title and this (the new machine's steps), with no window buttons of its own.
 * plain: a small choice drawn as its board does: the title in the dialog's own type and a ✕ at the top
 *   of its body, with no title bar, so the shared frame (dialog-chrome.js) adds no window buttons.
 * @param {{ id: string, title: string, body: any, footer?: any, wide?: boolean, onClose?: () => void,
 *   keepOpen?: () => boolean, host?: HTMLElement | null, sheet?: boolean, head?: any, aside?: any, plain?: boolean }} o
 * @returns {{ modal: HTMLElement, close: () => void }}
 */
export function openVmDialog(o) {
  const before = /** @type {HTMLElement | null} */ (document.activeElement);
  document.getElementById(o.id)?.remove();
  const modal = document.createElement('div');
  modal.id = o.id;
  modal.className = `smart-modal-backdrop vmx-backdrop${o.host ? ' is-page' : ''}${o.sheet ? ' is-sheet' : ''}`;
  const close_ = t('diagnostics.close_btn', 'Close');
  modal.innerHTML = html`<div class="smart-modal-window vm-modal-window vmx-dlg${o.wide ? ' is-wide' : ''}${o.sheet ? ' vmx-sheet' : ''}"${o.sheet ? html` aria-label="${o.title}"` : ''}>
    ${
      o.sheet
        ? html`<button type="button" class="vmx-close vmx-grab" aria-label="${close_}" data-i18n-aria-label="diagnostics.close_btn" title="${close_}" data-i18n-title="diagnostics.close_btn"><span aria-hidden="true"></span></button>`
        : o.host
          ? html`<div class="vmx-page-head">
      <button type="button" class="btn-pill-toggle is-small vmx-close vmx-page-x" aria-label="${close_}" data-i18n-aria-label="diagnostics.close_btn" title="${close_}" data-i18n-title="diagnostics.close_btn"><span aria-hidden="true">×</span></button>
      <div class="smart-modal-title">${o.head || html`<span>${o.title}</span>`}</div>${o.aside || ''}
    </div>`
          : o.plain
            ? ''
            : html`<div class="smart-modal-header${o.head ? ' vmx-head-tall' : ''}">
      <div class="smart-modal-title">${o.head || html`<span>${o.title}</span>`}</div>
      <button type="button" class="btn-pill-toggle is-ghost is-small vmx-close" aria-label="${close_}" data-i18n-aria-label="diagnostics.close_btn" title="${close_}" data-i18n-title="diagnostics.close_btn"><span aria-hidden="true">×</span></button>
    </div>`
    }
    <div class="smart-modal-body vmx-dlg-body">${
      o.plain
        ? html`<div class="vmx-head-plain">
      <h2 class="vmx-plain-title" id="${o.id}-title">${o.title}</h2>
      <button type="button" class="btn-pill-toggle is-ghost is-small vmx-close" aria-label="${close_}" data-i18n-aria-label="diagnostics.close_btn" title="${close_}" data-i18n-title="diagnostics.close_btn"><span aria-hidden="true">×</span></button>
    </div>`
        : ''
    }${o.body}</div>
    ${o.footer ? html`<div class="smart-modal-footer vmx-dlg-foot">${o.footer}</div>` : ''}
  </div>`;
  (o.host || document.body).appendChild(modal);
  let untrap = () => {};
  const close = () => {
    untrap();
    modal.remove();
    o.onClose?.();
    if (before && document.body.contains(before)) before.focus();
  };
  const closeUnlessKept = () => {
    if (!o.keepOpen?.()) close();
  };
  modal.querySelector('.vmx-close')?.addEventListener('click', close);
  modal.addEventListener('click', (e) => {
    if (e.target === modal) closeUnlessKept();
  });
  modal.classList.add('open');
  const win = asDialog(modal, { escape: false });
  if (o.plain) win?.setAttribute('aria-labelledby', `${o.id}-title`);
  untrap = trapFocus(modal, closeUnlessKept);
  return { modal, close };
}
