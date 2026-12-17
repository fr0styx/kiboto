/**
 * The head of App Center's sheets (appcv-e; board AppsAddOwn): a tile with a line icon, the title,
 * a line under it and a close X. Add your own app, Follow a Git repository and Who can reach an app
 * share it, with the look in sheet-lazy.css.
 */
import '../styles/sheet-lazy.css';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { iconSvg } from './apps-icons.js';
import { attachSheetSwipe } from '../mobile-sheet.js';

export const SHEET_ICONS = {
  add: 'M12 5v14 M5 12h14',
  git: 'M6 3v12 M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M18 9a9 9 0 0 1-9 9',
  who: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M22 21v-2a4 4 0 0 0-3-3.9 M16 3.1a4 4 0 0 1 0 7.8',
};

/**
 * @param {{ icon: string, id: string, title: string, sub?: string }} head
 */
export function sheetHeadHtml(head) {
  return html`<header class="kb-sheet-head">
    <span class="kb-sheet-tile">${iconSvg(SHEET_ICONS[head.icon] || head.icon, 'kb-sheet-ic')}</span>
    <span class="kb-sheet-words"><h2 class="kb-sheet-title" id="${head.id}">${head.title}</h2>
      ${head.sub ? html`<span class="kb-sheet-sub">${head.sub}</span>` : ''}</span>
    <button type="button" class="kb-sheet-x" data-sheet-x aria-label="${t('common.close', 'Close')}" data-i18n-aria-label="common.close">${iconSvg('close', 'kb-sheet-ic')}</button>
  </header>`;
}

/** The X or downward swipe closes the sheet (Escape does too, as a dialog). */
export function wireSheetX(dlg, shut) {
  dlg.addEventListener('click', (e) => {
    if (e.target instanceof Element && e.target.closest('[data-sheet-x]')) shut();
  });
  const detachSwipe = attachSheetSwipe(dlg, shut);
  dlg.addEventListener('close', detachSwipe, { once: true });
}
