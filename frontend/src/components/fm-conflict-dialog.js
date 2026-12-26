/**
 * The one question when items have the same names as items already in the folder, for a copy, a
 * move and an upload alike (filesui-b; filescv-b: the board FilesShare's "already there" dialog).
 * One clash at a time: "3 of the files are already in Holidays", what is being brought and from where,
 * then two tick cards — "Keep the one in Holidays" and "Keep the new one" — each with its picture
 * (only one the browser has, or one the server makes from an awake drive), size, date and
 * Newer/Larger. The ticks map onto the three answers there have always been: the one there only =
 * Skip, the new one only = Replace, both = Keep both (the new one gets a free name, said under the
 * cards). The buttons give the same answers directly; the one the ticks point at is the main one.
 * Merge stays for two folders. "Do the same for the other N". A real dialog: it has a name, keeps
 * the keyboard inside, closes with Esc (or ✕: nothing is brought) and gives the focus back.
 */
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { formatBytes } from './fm-helpers.js';
import { filesChoices } from './fm-view-prefs.js';
import { kindIcon, kindOf, relativeDate } from './fm-kinds.js';
import { thumbKind, thumbUrl } from './viewer-kit.js';
import { wherePath } from './fm-breadcrumbs.js';
import { kindsWords } from './fm-details.js';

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
 * the browser has): no request is made for it.
 * @param {string} path
 */
export function cachedThumb(path) {
  if (!path) return '';
  const esc = typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(path) : path.replace(/["\\]/g, '\\$&');
  const img = /** @type {HTMLImageElement | null} */ (document.querySelector(`[data-path="${esc}"] img[src]`));
  return img && img.complete !== false ? img.getAttribute('src') || '' : '';
}

/**
 * The picture of one side: the one the page has, else the thumbnail of a photo or a video, which
 * the server makes only from an awake drive (it answers 409 for a sleeping one, and the card keeps
 * its icon). Never the file itself (a GIF or SVG would be read whole), never a folder.
 * @param {string} path
 * @param {{ isDir: boolean, mtime: number }} side
 */
export function sidePicture(path, side) {
  if (!path || side.isDir) return '';
  const cached = cachedThumb(path);
  if (cached) return cached;
  const kind = thumbKind(path.split('/').pop() || '');
  return kind === 'image' || kind === 'video' ? thumbUrl(path, side.mtime || null) : '';
}

/** Which side is newer and which is larger: 'here', 'incoming' or '' (the same, or not known). */
export function compareSides(here, incoming) {
  const pick = (a, b) => (a > b ? 'here' : b > a ? 'incoming' : '');
  return {
    newer: here.mtime && incoming.mtime ? pick(here.mtime, incoming.mtime) : '',
    larger: here.isDir || incoming.isDir ? '' : pick(here.size, incoming.size),
  };
}

/** The folder's own name ("Holidays"), as Files shows it (a place's name for a place). */
export function folderName(dir) {
  const words = String(wherePath(String(dir || '').replace(/\/+$/, '') || '/'));
  if (words.startsWith('/')) return words.split('/').filter(Boolean).pop() || '/'; // a place Files doesn't name
  return words.split(' › ').pop() || words;
}

/**
 * The name the new one gets when both are kept: "IMG_2042 (2).HEIC" for an upload, "a (1).txt" for
 * a copy or a move (the server's own two ways), skipping names the page shows in that folder.
 * @param {string} name
 * @param {string} destDir
 * @param {string} action
 * @param {boolean} [isDir]
 */
export function keptName(name, destDir, action, isDir = false) {
  const dot = isDir ? -1 : name.lastIndexOf('.');
  const stem = dot > 0 ? name.slice(0, dot) : name;
  const ext = dot > 0 ? name.slice(dot) : '';
  const dir = String(destDir || '').replace(/\/+$/, '');
  const shown = (n) => {
    if (!dir) return false;
    const p = `${dir}/${n}`;
    const esc = typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(p) : p.replace(/["\\]/g, '\\$&');
    return Boolean(document.querySelector(`[data-path="${esc}"]`));
  };
  let n = action === 'upload' ? 2 : 1;
  while (n < 1000 && shown(`${stem} (${n})${ext}`)) n += 1;
  return `${stem} (${n})${ext}`;
}

/** One tick card: "Keep the one in Holidays" / "Keep the new one", its picture, size, date and marks. */
function cardHtml(o) {
  const marks = [
    o.cmp.newer === o.which ? t('fmclash.is_newer', 'Newer') : '',
    o.cmp.larger === o.which ? t('fmclash.larger', 'Larger') : '',
  ].filter(Boolean);
  const side = o.side;
  return html`<label class="fm-clash-side fm-clash-card${raw(o.on ? ' is-on' : '')}${raw(o.fixed ? ' is-fixed' : '')}" data-side="${o.which}">
      <span class="fm-clash-card-head">
        <input type="checkbox" class="fm-clash-tick" id="fm-collision-tick-${o.which}"${raw(o.on ? ' checked' : '')}${raw(o.fixed ? ' disabled' : '')} />
        <span class="fm-clash-side-head">${o.head}</span>
      </span>
      <span class="fm-clash-pic" aria-hidden="true">
        ${o.pic ? html`<img class="fm-clash-thumb" src="${o.pic}" alt="" decoding="async" />` : ''}
        <span class="fm-clash-icon"${raw(o.pic ? ' hidden' : '')}>${raw(kindIcon(side.isDir ? 'folder' : kindOf({ name: o.name }), 28))}</span>
      </span>
      <span class="fm-clash-facts">
        <span class="fm-clash-size">${side.isDir ? t('fm.kind_folder', 'Folder') : formatBytes(side.size)}</span>
        <span class="fm-clash-when">${side.mtime ? t('fmclash.changed', 'Changed {when}', { when: relativeDate(side.mtime) }) : '–'}</span>
        ${marks.length ? html`<span class="fm-clash-mark">${marks.join(' · ')}</span>` : ''}
      </span>
    </label>`;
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

/** "3 of the files are already in Holidays" (or items, when a folder is among them; or the one name). */
export function titleOf(list, folder) {
  if (list.length === 1)
    return t('fmclash.one_there', '“{name}” is already in {folder}', { name: list[0]?.name || '', folder });
  const files = list.every((c) => !clashSide(c, 'dest').isDir && !clashSide(c, 'source').isDir);
  return files
    ? t('fmclash.files_there', '{n} of the files are already in {folder}', { n: list.length, folder })
    : t('fmclash.items_there', '{n} of the items are already in {folder}', { n: list.length, folder });
}

/**
 * "Copying 12 photos from Phone uploads." for a copy or a move with its items known; '' otherwise.
 * An item is a folder when its clash says so (the rest are counted by their names).
 * @param {string} action
 * @param {string[]} sources
 * @param {any[]} [list] the clashes
 */
export function doingText(action, sources, list = []) {
  const items = (sources || []).map((p) => {
    const path = String(p || '').replace(/\/+$/, '');
    const name = path.split('/').pop() || path;
    const c = list.find((x) => x?.name === name || x?.source === p);
    return { name, is_dir: c ? clashSide(c, 'source').isDir : /\/$/.test(String(p || '')) };
  });
  if (!items.length || (action !== 'copy' && action !== 'move')) return '';
  const first = String(sources[0] || '').replace(/\/+$/, '');
  const from = folderName(first.slice(0, first.lastIndexOf('/')) || '/');
  const what = kindsWords(items);
  return action === 'move'
    ? t('fmclash.moving', 'Moving {what} from {from}.', { what, from })
    : t('fmclash.copying', 'Copying {what} from {from}.', { what, from });
}

/** What the ticks say: the one there only = skip, the new one only = replace, both = keep both. */
export function tickAnswer(here, incoming) {
  if (here && incoming) return 'keep_both';
  return incoming ? 'overwrite' : 'skip';
}

const BUTTON_OF = {
  skip: 'fm-collision-skip',
  overwrite: 'fm-collision-overwrite',
  keep_both: 'fm-collision-keep-both',
};

/**
 * @param {any} c the clash shown
 * @param {{ step: number, list: any[], others: number, action: string, destDir: string, sources: string[] }} o
 */
function dialogHtml(c, o) {
  const here = clashSide(c, 'dest');
  const incoming = clashSide(c, 'source');
  const cmp = compareSides(here, incoming);
  const upload = o.action === 'upload';
  const merge = (here.isDir || incoming.isDir) && !upload; // an upload is one file; it merges nothing
  const replace = !(upload && here.isDir); // a file never replaces a folder
  const folder = folderName(o.destDir);
  const dir = String(o.destDir || '').replace(/\/+$/, '');
  const total = o.list.length;
  const step =
    total > 1
      ? here.isDir || incoming.isDir
        ? t('fmw.clash_step', 'Item {n} of {total}', { n: o.step, total })
        : t('fmclash.file_of', 'File {n} of {total}', { n: o.step, total })
      : '';
  const doing = doingText(o.action, o.sources, o.list);
  const newName = keptName(c.name, o.destDir, o.action, here.isDir && incoming.isDir);
  const newPic = c.source_thumb || (typeof c.source === 'string' ? sidePicture(c.source, incoming) : '');
  const replaced = here.isDir && incoming.isDir ? replacedText(c) : '';
  const both = t('fmclash.both', 'Tick both to keep both. The new one is then called {name}.', {
    name: String(html`<b class="fmx-strong">${newName}</b>`),
  });
  return html`<div class="fm-collision-dialog glassmorphic-card" role="dialog" aria-modal="true" aria-labelledby="fm-collision-title" aria-describedby="fm-collision-desc">
      <div class="fm-clash-head">
        <span class="fm-clash-head-words">
          <h3 id="fm-collision-title" class="fm-clash-title">${titleOf(o.list, folder)}</h3>
          <p id="fm-collision-desc" class="fm-clash-desc">${doing ? `${doing} ` : ''}${step ? html`${step}: <b class="fmx-strong">${c.name}</b>` : ''}</p>
        </span>
        <button type="button" id="fm-collision-close" class="fm-clash-x" title="${t('common.close', 'Close')}" aria-label="${t('common.close', 'Close')}" data-i18n-title="common.close" data-i18n-aria-label="common.close">✕</button>
      </div>
      <div class="fm-clash-sides">
        ${cardHtml({ which: 'here', head: t('fmclash.keep_here', 'Keep the one in {folder}', { folder }), side: here, cmp, name: c.name, on: true, fixed: !replace, pic: sidePicture(dir ? `${dir}/${c.name}` : '', here) })}
        ${cardHtml({ which: 'incoming', head: t('fmclash.keep_new', 'Keep the new one'), side: incoming, cmp, name: c.name, on: true, fixed: false, pic: newPic })}
      </div>
      <p class="fm-clash-both">${raw(both)}</p>
      ${replaced ? html`<p class="fm-clash-replaced">${replaced}</p>` : ''}
      ${merge ? html`<p class="fm-clash-merge-note">${t('fmclash.merge_note', 'Merge puts the folders together. Files with the same name inside are replaced by the incoming ones.')}</p>` : ''}
      ${
        o.others > 0
          ? html`<label class="fm-clash-all"><input type="checkbox" id="fm-collision-same" /> <span>${t('fmclash.same_rest', '{n, plural, one {Do the same for the other one} other {Do the same for the other #}}', { n: o.others })}</span></label>`
          : ''
      }
      <div class="fm-clash-actions">
        <button type="button" id="fm-collision-skip" class="btn-pill-toggle fm-clash-quiet" title="${t('fmw.clash_skip_hint', 'Leave what is there; do not bring these')}" data-i18n-title="fmw.clash_skip_hint">${t('fm.skip', 'Skip')}</button>
        <span class="fm-head-gap"></span>
        ${replace ? html`<button type="button" id="fm-collision-overwrite" class="btn-pill-toggle" title="${t('fmw.clash_replace_hint', 'Replace what is there')}" data-i18n-title="fmw.clash_replace_hint">${t('fm.upload_replace', 'Replace')}</button>` : ''}
        ${merge ? html`<button type="button" id="fm-collision-merge" class="btn-pill-toggle" title="${t('fmw.clash_merge_hint', 'Put the folders together; files with the same name inside are replaced')}" data-i18n-title="fmw.clash_merge_hint">${t('fm.merge', 'Merge')}</button>` : ''}
        <button type="button" id="fm-collision-keep-both" class="btn-pill-toggle" title="${t('fmw.clash_keep_hint', 'Bring them with a new name, like "photo (1).jpg"')}" data-i18n-title="fmw.clash_keep_hint">${t('fm.keep_both', 'Keep both')}</button>
      </div>
    </div>`;
}

/**
 * The ticks of the two cards: one is always ticked (unticking the last one ticks the other: one of
 * the two is always kept), and the button they point at is the main one.
 * @param {HTMLElement} box
 */
function wireTicks(box) {
  const tick = (side) => /** @type {HTMLInputElement | null} */ (box.querySelector(`#fm-collision-tick-${side}`));
  const here = tick('here');
  const incoming = tick('incoming');
  if (!here || !incoming) return;
  const show = () => {
    for (const el of [here, incoming]) el.closest('.fm-clash-card')?.classList.toggle('is-on', el.checked);
    const main = BUTTON_OF[tickAnswer(here.checked, incoming.checked)];
    for (const b of box.querySelectorAll('.fm-clash-actions button')) b.classList.toggle('is-primary', b.id === main);
  };
  for (const [el, other] of [
    [here, incoming],
    [incoming, here],
  ])
    el.addEventListener('change', () => {
      if (!el.checked && !other.checked) {
        if (other.disabled) el.checked = true;
        else other.checked = true;
      }
      show();
    });
  for (const img of box.querySelectorAll('.fm-clash-thumb'))
    img.addEventListener('error', () => {
      // a sleeping drive (409) or no picture: the card keeps its icon
      /** @type {HTMLElement | null} */ (img.nextElementSibling)?.removeAttribute('hidden');
      img.remove();
    });
  show();
}

function trapTab(e, box) {
  const items = /** @type {HTMLElement[]} */ ([...box.querySelectorAll('button, input')]).filter(
    (el) => !el.hidden && !(/** @type {HTMLInputElement} */ (el).disabled)
  );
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
 * for the other N" was ticked (`forRest`); null when the person closed it (nothing is brought).
 * @param {{ conflicts: any[], action?: string, destDir?: string, rest?: number, sources?: string[] }} opts
 *   `rest`: how many more may clash after these (an upload finds its clashes one by one);
 *   `sources`: everything being copied or moved, for "Copying 12 photos from Phone uploads."
 * @returns {Promise<{ policy: string, policies: Record<string, string>, forRest: boolean } | null>}
 */
export function askConflicts({ conflicts, action = 'copy', destDir = '', rest = 0, sources = [] }) {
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
      host.innerHTML = dialogHtml(c, { step, list, others, action, destDir, sources });
      const box = /** @type {HTMLElement} */ (host.firstElementChild);
      const on = (sel, fn) => host.querySelector(sel)?.addEventListener('click', fn);
      on('#fm-collision-close', () => finish(null));
      on('#fm-collision-skip', () => choose('skip'));
      on('#fm-collision-keep-both', () => choose('keep_both'));
      on('#fm-collision-overwrite', () => choose('overwrite'));
      on('#fm-collision-merge', () => choose('merge'));
      wireTicks(box);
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
