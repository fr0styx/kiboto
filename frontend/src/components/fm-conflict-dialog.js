/**
 * The one question when items have the same names as items already in the folder, for a copy, a
 * move and an upload alike (filesui-b; uploads had a dialog of their own). One clash at a time:
 * Existing and New side by side (size, date, and a picture when the browser has one already), then
 * Skip, Replace or Keep both (Merge for two folders), and "Do the same for the other N". A real
 * dialog: it has a name, keeps the keyboard inside, closes with Esc and gives the focus back.
 */
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { formatBytes } from './fm-helpers.js';
import { formatDateTime } from '../format.js';
import { filesChoices } from './fm-view-prefs.js';
import { kindIcon, kindOf } from './fm-kinds.js';

const ID = 'modal-fm-collision';

/**
 * One side of a clash: `source_info` / `dest_info` ({size, mtime, is_dir}) from a newer server,
 * else `source` / `dest` when they are objects, else the older flat fields (dest_size, …).
 */
export function clashSide(c, side) {
  const pick = (v) => (v && typeof v === 'object' ? v : null);
  const nested = pick(c?.[`${side}_info`]) || pick(c?.[side]);
  return {
    size: Number(nested ? nested.size : c?.[`${side}_size`]) || 0,
    mtime: Number(nested ? nested.mtime : c?.[`${side}_mtime`]) || 0,
    isDir: Boolean(nested && 'is_dir' in nested ? nested.is_dir : c?.is_dir),
  };
}

/**
 * A picture of the item at `path` only when the page shows one already (its row's thumbnail, which
 * the browser has): the dialog never asks the server for one, so no drive is woken for it.
 * @param {string} path
 */
export function cachedThumb(path) {
  if (!path) return '';
  const esc = typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(path) : path.replace(/["\\]/g, '\\$&');
  const img = /** @type {HTMLImageElement | null} */ (document.querySelector(`[data-path="${esc}"] img[src]`));
  return img && img.complete !== false ? img.getAttribute('src') || '' : '';
}

/** Which side is newer and which is larger: 'here', 'incoming' or '' (the same, or not known). */
export function compareSides(here, incoming) {
  const pick = (a, b) => (a > b ? 'here' : b > a ? 'incoming' : '');
  return {
    newer: here.mtime && incoming.mtime ? pick(here.mtime, incoming.mtime) : '',
    larger: here.isDir || incoming.isDir ? '' : pick(here.size, incoming.size),
  };
}

/** One column of a clash: its heading, its size, its date and whether it is the newer or larger. */
function sideHtml(side, head, which, cmp, thumb = '') {
  const marks = [
    cmp.newer === which ? t('fmclash.newer', 'Newer') : '',
    cmp.larger === which ? t('fmclash.larger', 'Larger') : '',
  ].filter(Boolean);
  return html`<span class="fm-clash-side">
      <span class="fm-clash-side-head">${head}</span>
      ${thumb ? html`<img class="fm-clash-thumb" src="${thumb}" alt="" />` : ''}
      <span>${side.isDir ? t('fm.kind_folder', 'Folder') : formatBytes(side.size)}</span>
      <span>${side.mtime ? formatDateTime(side.mtime, { dateStyle: 'medium', timeStyle: 'short' }) : '–'}</span>
      ${marks.length ? html`<span class="fm-clash-mark">${marks.join(' · ')}</span>` : ''}
    </span>`;
}

/**
 * What a merge of this folder replaces, in words: the same-named files inside that the server
 * found (`replaced`: { files, more }), or '' when an older server did not say.
 * @param {any} c
 */
export function replacedText(c) {
  const r = c && c.replaced && typeof c.replaced === 'object' ? c.replaced : null;
  if (!r) return '';
  const files = Array.isArray(r.files) ? r.files.map(String) : [];
  const names = files.join(', ');
  if (!files.length)
    return r.more
      ? t('fmclash.replaced_maybe', 'Merge may replace files of the same name inside.')
      : t('fmclash.replaced_none', 'No file inside has the same name.');
  return r.more
    ? t('fmclash.replaced_more', 'Merge replaces these and more: {names}', { names })
    : t('fmclash.replaced', 'Merge replaces: {names}', { names });
}

function row(c, destDir) {
  const here = clashSide(c, 'dest');
  const incoming = clashSide(c, 'source');
  const cmp = compareSides(here, incoming);
  const replaced = here.isDir && incoming.isDir ? replacedText(c) : '';
  const herePath = destDir ? `${String(destDir).replace(/\/+$/, '')}/${c.name}` : '';
  const newThumb = c.source_thumb || (typeof c.source === 'string' ? cachedThumb(c.source) : '');
  return html`<li class="fm-clash">
      <span class="fm-clash-icon" aria-hidden="true">${raw(kindIcon(here.isDir ? 'folder' : kindOf({ name: c.name }), 20))}</span>
      <span class="fm-clash-name">${c.name}</span>
      <span class="fm-clash-sides">
        ${sideHtml(here, t('fmclash.existing', 'Existing'), 'here', cmp, cachedThumb(herePath))}
        ${sideHtml(incoming, t('fmclash.new', 'New'), 'incoming', cmp, newThumb)}
      </span>
      ${replaced ? html`<span class="fm-clash-replaced">${replaced}</span>` : ''}
    </li>`;
}

function titleOf(action) {
  if (action === 'move') return t('fmw.clash_title_move', 'Some items are already in that folder');
  if (action === 'upload') return t('fmclash.title_upload', 'This name is already used there');
  return t('fmw.clash_title_copy', 'Some names are already used there');
}

/**
 * @param {any} c the clash shown
 * @param {{ step: number, total: number, others: number, action: string, destDir: string }} o
 */
function dialogHtml(c, o) {
  const anyDir = clashSide(c, 'dest').isDir || clashSide(c, 'source').isDir;
  const upload = o.action === 'upload';
  const merge = anyDir && !upload; // an upload is one file; it merges nothing
  const replace = !(upload && clashSide(c, 'dest').isDir); // a file never replaces a folder
  const stepText = o.total > 1 ? t('fmw.clash_step', 'Item {n} of {total}', { n: o.step, total: o.total }) : '';
  return html`<div class="fm-collision-dialog glassmorphic-card" role="dialog" aria-modal="true" aria-labelledby="fm-collision-title" aria-describedby="fm-collision-desc">
      <div class="fm-clash-head">
        <h3 id="fm-collision-title" class="fm-clash-title">${titleOf(o.action)}</h3>
        <button type="button" id="fm-collision-close" class="fm-clash-x" title="${t('common.close', 'Close')}" aria-label="${t('common.close', 'Close')}" data-i18n-title="common.close" data-i18n-aria-label="common.close">✕</button>
      </div>
      <p id="fm-collision-desc" class="fm-clash-desc">${stepText ? `${stepText}. ` : ''}${t('fmw.clash_desc', 'These names are already used in the folder:')}</p>
      <ul class="fm-clash-list">${row(c, o.destDir)}</ul>
      ${merge ? html`<p class="fm-clash-merge-note">${t('fmclash.merge_note', 'Merge puts the folders together. Files with the same name inside are replaced by the incoming ones.')}</p>` : ''}
      ${
        o.others > 0
          ? html`<label class="fm-clash-all"><input type="checkbox" id="fm-collision-same" /> <span>${t('fmclash.same_rest', '{n, plural, one {Do the same for the other one} other {Do the same for the other #}}', { n: o.others })}</span></label>`
          : ''
      }
      <div class="fm-clash-actions">
        <button type="button" id="fm-collision-cancel" class="btn-pill-toggle">${t('fm.cancel', 'Cancel')}</button>
        <button type="button" id="fm-collision-skip" class="btn-pill-toggle" title="${t('fmw.clash_skip_hint', 'Leave what is there; do not bring these')}" data-i18n-title="fmw.clash_skip_hint">${t('fm.skip', 'Skip')}</button>
        <button type="button" id="fm-collision-keep-both" class="btn-pill-toggle" title="${t('fmw.clash_keep_hint', 'Bring them with a new name, like "photo (1).jpg"')}" data-i18n-title="fmw.clash_keep_hint">${t('fm.keep_both', 'Keep both')}</button>
        ${replace ? html`<button type="button" id="fm-collision-overwrite" class="btn-pill-toggle is-danger" title="${t('fmw.clash_replace_hint', 'Replace what is there')}" data-i18n-title="fmw.clash_replace_hint">${t('fm.upload_replace', 'Replace')}</button>` : ''}
        ${merge ? html`<button type="button" id="fm-collision-merge" class="btn-pill-toggle" title="${t('fmw.clash_merge_hint', 'Put the folders together; files with the same name inside are replaced')}" data-i18n-title="fmw.clash_merge_hint">${t('fm.merge', 'Merge')}</button>` : ''}
      </div>
    </div>`;
}

function trapTab(e, box) {
  const items = /** @type {HTMLElement[]} */ ([...box.querySelectorAll('button, input')]).filter((el) => !el.hidden);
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

/**
 * Asks what to do with the clashes, one at a time. Resolves { policy, policies, forRest }:
 * `policies` by item name for those answered one by one, `policy` for the rest when "Do the same
 * for the other N" was ticked (`forRest`); null when the person cancelled.
 * @param {{ conflicts: any[], action?: string, destDir?: string, rest?: number }} opts `rest`: how many
 *   more may clash after these (an upload finds its clashes one by one)
 * @returns {Promise<{ policy: string, policies: Record<string, string>, forRest: boolean } | null>}
 */
export function askConflicts({ conflicts, action = 'copy', destDir = '', rest = 0 }) {
  const list = Array.isArray(conflicts) ? conflicts : [];
  // the person chose one answer for every taken name (Files' Settings › When a name is taken, filesui-c)
  const always = filesChoices().conflict;
  if (always !== 'ask') return Promise.resolve({ policy: always, policies: {}, forRest: true });
  let modal = document.getElementById(ID);
  if (!modal) {
    modal = document.createElement('div');
    modal.id = ID;
    document.body.appendChild(modal);
  }
  const host = modal;
  const back = /** @type {HTMLElement | null} */ (document.activeElement);
  host.className = 'smart-modal-backdrop open fm-collision-layer';
  host.style.display = 'flex';
  return new Promise((resolve) => {
    /** @type {Record<string, string>} */
    const policies = {};
    let step = 1;
    const finish = (answer) => {
      host.style.display = 'none';
      host.classList.remove('open');
      host.onkeydown = null;
      host.replaceChildren();
      if (back && back.isConnected && typeof back.focus === 'function') back.focus();
      resolve(answer);
    };
    const choose = (policy) => {
      const same = Boolean(/** @type {HTMLInputElement | null} */ (host.querySelector('#fm-collision-same'))?.checked);
      if (list[step - 1]) policies[list[step - 1].name] = policy;
      if (same || step >= list.length) finish({ policy, policies, forRest: same });
      else {
        step += 1;
        draw();
      }
    };
    const draw = () => {
      const c = list[step - 1] || { name: '' };
      const others = list.length - step + Math.max(0, Number(rest) || 0);
      host.innerHTML = dialogHtml(c, { step, total: list.length, others, action, destDir });
      const box = /** @type {HTMLElement} */ (host.firstElementChild);
      const on = (sel, fn) => host.querySelector(sel)?.addEventListener('click', fn);
      on('#fm-collision-close', () => finish(null));
      on('#fm-collision-cancel', () => finish(null));
      on('#fm-collision-skip', () => choose('skip'));
      on('#fm-collision-keep-both', () => choose('keep_both'));
      on('#fm-collision-overwrite', () => choose('overwrite'));
      on('#fm-collision-merge', () => choose('merge'));
      host.onkeydown = (e) => {
        if (e.key === 'Escape') {
          e.preventDefault();
          e.stopPropagation();
          finish(null);
        } else if (e.key === 'Tab') trapTab(e, box);
      };
      /** @type {HTMLElement | null} */ (host.querySelector('#fm-collision-keep-both'))?.focus();
    };
    draw();
  });
}
