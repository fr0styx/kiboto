/**
 * The Apps list's two button columns (Open, and the main action with "···") fit their buttons in
 * every language. Their widths were fixed at 72 and 132 px: in German "Fortsetzen" or "Neu starten"
 * with "···" is wider than that, and the menu button was cut off at the window's edge.
 *
 * The widest button each column can hold is measured once per language and text size, in a
 * footer row of the same table (so the window's own rules draw it), which is taken out again before
 * anything is painted. The columns then take that width (--cw-open-w, --cw-act-w on the table).
 */
import { html } from '../html.js';
import { getLanguage, t } from '../i18n.js';
import { MAIN_ACTIONS } from './docker-table.js';

function probeHtml() {
  const groups = MAIN_ACTIONS.map(
    (a) =>
      html`<div><div class="docker-actions-btn-group"><button type="button" tabindex="-1" class="btn-container-act cw-main-act ${a.cls}"><span aria-hidden="true">${a.icon}</span><span class="cw-main-label">${t(a.key, a.english)}</span></button><button type="button" tabindex="-1" class="btn-container-act cw-more-btn">···</button></div></div>`
  );
  return html`<tr><td class="docker-actions-cell" colspan="6">${groups}</td></tr><tr><td class="docker-open-cell" colspan="6"><a class="btn-pill-toggle cw-open-btn">${t('apps.open', 'Open')}</a></td></tr>`;
}

const sidePadding = (cell) => {
  const st = window.getComputedStyle(cell);
  return (parseFloat(st.paddingLeft) || 0) + (parseFloat(st.paddingRight) || 0);
};

/**
 * Sizes the Open and actions columns of the Apps table to their widest button. False when the
 * header is not drawn (a hidden window, the phone's cards), so the next render tries again.
 * @param {HTMLTableElement | null} table
 */
export function fitAppsColumns(table) {
  const actTh = /** @type {HTMLElement | null} */ (table?.querySelector('thead th.cwm-x-3'));
  if (!table || !actTh || !actTh.offsetWidth) return false;
  const key = `${getLanguage()}|${window.getComputedStyle(document.documentElement).fontSize}`;
  if (table.dataset.colsFitFor === key) return true;
  const foot = document.createElement('tfoot');
  foot.className = 'cw-fit-probe';
  foot.setAttribute('aria-hidden', 'true');
  foot.innerHTML = probeHtml();
  table.appendChild(foot);
  try {
    const widest = (sel) =>
      Math.max(0, ...Array.from(foot.querySelectorAll(sel), (el) => el.getBoundingClientRect().width));
    const act = widest('.docker-actions-btn-group');
    const open = widest('.cw-open-btn');
    if (!act) return false;
    const cell = (sel) => /** @type {HTMLElement} */ (foot.querySelector(sel));
    // a pixel to spare each side: a width measured as 117.4 px is drawn in 118
    table.style.setProperty('--cw-act-w', `${Math.ceil(act + sidePadding(cell('.docker-actions-cell'))) + 2}px`);
    if (open)
      table.style.setProperty('--cw-open-w', `${Math.ceil(open + sidePadding(cell('.docker-open-cell'))) + 2}px`);
    table.dataset.colsFitFor = key;
    return true;
  } finally {
    foot.remove();
  }
}
