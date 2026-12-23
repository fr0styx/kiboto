/**
 * Files' keyboard shortcuts (kbdui-1): the "Keyboard shortcuts" button of Files' Settings opens a
 * panel under the header, titled, with a close button, the keys in four small groups, each key drawn
 * as its own key cap. On a Mac the caps show ⌘ and ⌥, the keys Files answers there (file-manager.js
 * takes Cmd wherever it takes Ctrl). Esc, the close button, the button again or a click outside closes
 * it, and focus goes back to the button. Only the keys the window really answers are listed.
 */
import { t } from '../i18n.js';
import { html, raw } from '../html.js';

/** True on a Mac (and an iPad or iPhone with a keyboard), where Files takes ⌘ for Ctrl. */
export function isMacKeys() {
  return /Mac|iPhone|iPad/.test(globalThis.navigator?.platform || '');
}

/**
 * The keys, in groups: [group key, fallback, rows]; a row is [text key, fallback, combos, Mac combos].
 * A combo is a list of caps pressed together; a row's combos are alternatives. Mod is Ctrl (⌘ on a
 * Mac), Alt is Alt (⌥ on a Mac); the arrows and ⌫ are words for a screen reader.
 * @type {[string, string, [string, string, string[][], string[][]?][]][][]}
 */
const COLUMNS = [
  [
    [
      'fmkeys.g_find',
      'Find and open',
      [
        ['fmkeys.search', 'Search', [['/'], ['Mod', 'F']]],
        ['fmkeys.open', 'Open', [['Enter']]],
      ],
    ],
    [
      'fmkeys.g_select',
      'Selection',
      [
        ['fmkeys.all', 'Select all', [['Mod', 'A']]],
        ['fmkeys.clear', 'Clear the selection', [['Esc']]],
      ],
    ],
    [
      'fmkeys.g_move',
      'Move around',
      [
        ['fm.back', 'Back', [['Alt', 'Left']]],
        ['fm.forward', 'Forward', [['Alt', 'Right']]],
        ['fm.go_up', 'Go up', [['Alt', 'Up']], [['Mod', 'Up']]],
      ],
    ],
  ],
  [
    [
      'fmkeys.g_edit',
      'Edit files',
      [
        ['fm.ctx_copy', 'Copy', [['Mod', 'C']]],
        ['fm.ctx_cut', 'Cut', [['Mod', 'X']]],
        ['fm.ctx_paste', 'Paste', [['Mod', 'V']]],
        ['fmkeys.duplicate', 'Make a copy here', [['Mod', 'D']]],
        ['fmkeys.rename', 'Rename', [['F2']]],
        ['fmkeys.bin', 'Move to Trash', [['Delete']], [['Mod', 'Bksp']]],
        ['fmkeys.undo', 'Undo the last move, rename or delete', [['Mod', 'Z']]],
      ],
    ],
  ],
];

/** A cap's face and, for a sign, the word a screen reader says instead. @returns {[string, string]} */
function face(cap, mac) {
  switch (cap) {
    case 'Mod':
      return mac ? ['⌘', t('fmkeys.k_cmd', 'Command key')] : [t('kbkeys.ctrl', 'Ctrl'), '']; // Strg in German
    case 'Alt':
      return mac ? ['⌥', t('fmkeys.k_opt', 'Option key')] : ['Alt', ''];
    case 'Left':
      return ['←', t('fmkeys.k_left', 'Left arrow')];
    case 'Right':
      return ['→', t('fmkeys.k_right', 'Right arrow')];
    case 'Up':
      return ['↑', t('fmkeys.k_up', 'Up arrow')];
    case 'Bksp':
      return ['⌫', t('fmkeys.k_bksp', 'Backspace')];
    case 'Delete': // named as the reader's keyboard prints them, as in Files' menus (Entf, Suppr)
      return [t('fm.kbd_delete', 'Delete'), ''];
    case 'Enter':
      return [t('fm.kbd_enter', 'Enter'), ''];
    default:
      return [cap, ''];
  }
}

function capHtml(cap, mac) {
  const [shown, said] = face(cap, mac);
  if (!said) return html`<kbd class="fm-key">${shown}</kbd>`;
  return html`<kbd class="fm-key"><span aria-hidden="true">${shown}</span><span class="sr-only">${said}</span></kbd>`;
}

function comboHtml(combo, mac) {
  return html`<span class="fm-keys-combo">${combo.map(
    (cap, i) => html`${i ? raw('<span class="fm-keys-plus">+</span>') : ''}${capHtml(cap, mac)}`
  )}</span>`;
}

/**
 * @param {[string, string, string[][], string[][]?]} row
 * @param {boolean} mac
 */
function rowHtml([key, fb, combos, macCombos], mac) {
  const list = (mac && macCombos) || combos;
  const or = t('fmkeys.or', 'or');
  return html`<div class="fm-keys-row"><dt>${t(key, fb)}</dt><dd>${list.map(
    (c, i) => html`${i ? html`<span class="fm-keys-or">${or}</span>` : ''}${comboHtml(c, mac)}`
  )}</dd></div>`;
}

/** The groups of keys, in two columns (one in a narrow panel). */
export function keysListHtml(mac = isMacKeys()) {
  return html`<div class="fm-keys-groups">${COLUMNS.map(
    (col) =>
      html`<div class="fm-keys-col">${col.map(
        ([gk, gfb, rows]) =>
          html`<section class="fm-keys-group"><h4 class="fm-keys-gtitle">${t(gk, gfb)}</h4><dl class="fm-keys-list">${rows.map(
            (r) => rowHtml(r, mac)
          )}</dl></section>`
      )}</div>`
  )}</div>`;
}

/** The button and its panel (closed), for Files' Settings header. */
export function keysButtonHtml() {
  return html`<button type="button" class="fm-word-btn fm-cfg-keys-btn" id="fm-cfg-keys-btn" aria-expanded="false" aria-controls="fm-cfg-keys" aria-haspopup="dialog"><span class="fm-keys-q" aria-hidden="true">?</span>${t('fmcfg.keys', 'Keyboard shortcuts')}</button>`;
}

/** The panel, closed; it goes last in the header and opens under it, at its right. */
export function keysPanelHtml() {
  return html`<section class="fm-keys-pop" id="fm-cfg-keys" role="dialog" aria-labelledby="fm-keys-title" hidden>
    <div class="fm-keys-head"><h3 class="fm-keys-title" id="fm-keys-title">${t('fmcfg.keys', 'Keyboard shortcuts')}</h3>
      <button type="button" class="fm-keys-close" aria-label="${t('common.close', 'Close')}" data-i18n-aria-label="common.close"><svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2.5" fill="none" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg></button>
    </div>
    <div class="fm-keys-body"></div>
  </section>`;
}

/**
 * Wires the button and the panel inside `page` (Files' Settings). The list is drawn when the panel
 * opens, so a Mac's caps follow the device in use.
 * @param {HTMLElement} page
 */
export function wireKeys(page) {
  const btn = /** @type {HTMLButtonElement | null} */ (page.querySelector('#fm-cfg-keys-btn'));
  const pop = /** @type {HTMLElement | null} */ (page.querySelector('#fm-cfg-keys'));
  if (!btn || !pop) return;
  const isOpen = () => !pop.hidden;
  const show = () => {
    /** @type {HTMLElement} */ (pop.querySelector('.fm-keys-body')).innerHTML = keysListHtml();
    pop.hidden = false;
    btn.setAttribute('aria-expanded', 'true');
    /** @type {HTMLElement} */ (pop.querySelector('.fm-keys-close')).focus();
  };
  /** @param {boolean} [refocus] focus back on the button (not when a click outside took it elsewhere) */
  const hide = (refocus = true) => {
    if (!isOpen()) return;
    pop.hidden = true;
    btn.setAttribute('aria-expanded', 'false');
    if (refocus) btn.focus();
  };
  btn.addEventListener('click', () => (isOpen() ? hide() : show()));
  pop.querySelector('.fm-keys-close')?.addEventListener('click', () => hide());
  // Esc closes the panel only, not Settings behind it
  const onKey = (/** @type {KeyboardEvent} */ e) => {
    if (e.key !== 'Escape' || !isOpen()) return;
    e.preventDefault();
    e.stopPropagation();
    hide();
  };
  pop.addEventListener('keydown', onKey);
  btn.addEventListener('keydown', onKey);
  page.addEventListener('pointerdown', (e) => {
    const at = /** @type {Node} */ (e.target);
    if (isOpen() && !pop.contains(at) && !btn.contains(at)) hide(false);
  });
  pop.addEventListener('focusout', (e) => {
    const to = /** @type {Node | null} */ (e.relatedTarget);
    if (to && !pop.contains(to) && to !== btn) hide(false);
  });
}
