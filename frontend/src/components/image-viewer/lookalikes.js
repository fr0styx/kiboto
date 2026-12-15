/**
 * Look-alikes review: photos in this folder that look nearly the same, one group at a time. The
 * best one (most pixels, then largest file, unless the server suggests another) is chosen to
 * keep; "Keep this one" moves the others to the Recycle Bin, with Undo.
 */
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatBytes } from '../../format.js';
import { getLookalikes, screenUrl } from './photo-api.js';
import { moveToBin, offerBinUndo } from './actions.js';
import { createPanel, statusHtml } from './panel.js';
import { IV_ICONS } from './icons.js';

/** @typedef {{path: string, name: string, size?: number, width?: number, height?: number, mtime?: any, raws?: string[]}} LPhoto */
/** @typedef {{members: LPhoto[], keeper: string}} LGroup */

/** The one to keep: the server's choice, else the most pixels, else the largest file, else the first. */
export function suggestKeeper(/** @type {LPhoto[]} */ members, /** @type {string|undefined} */ suggested) {
  if (suggested && members.some((m) => m.path === suggested)) return suggested;
  const score = (/** @type {LPhoto} */ m) => [(m.width || 0) * (m.height || 0), m.size || 0];
  let best = members[0];
  for (const m of members.slice(1)) {
    const [a, b] = score(m);
    const [c, d] = score(best);
    if (a > c || (a === c && b > d)) best = m;
  }
  return best ? best.path : '';
}

/** Reads the server's groups: {groups: [...]} or a list; each group a list of paths or {members, keeper}. */
export function normaliseGroups(/** @type {any} */ res) {
  const raw = Array.isArray(res) ? res : res && Array.isArray(res.groups) ? res.groups : [];
  /** @type {LGroup[]} */
  const out = [];
  for (const g of raw) {
    const list = Array.isArray(g)
      ? g
      : g && Array.isArray(g.members)
        ? g.members
        : g && Array.isArray(g.paths)
          ? g.paths
          : [];
    const members = list
      .map((/** @type {any} */ m) => (typeof m === 'string' ? { path: m } : m))
      .filter((/** @type {any} */ m) => m && typeof m.path === 'string')
      .map((/** @type {any} */ m) => ({ ...m, name: m.name || m.path.split('/').pop() }));
    if (members.length < 2) continue;
    out.push({ members, keeper: suggestKeeper(members, g && (g.keeper || g.suggested || g.best)) });
  }
  return out;
}

function groupHtml(/** @type {LGroup} */ g, /** @type {number} */ at, /** @type {number} */ total) {
  const cards = g.members
    .map((m, n) => {
      const keep = m.path === g.keeper;
      const facts = [m.width && m.height ? `${m.width} × ${m.height}` : '', m.size ? formatBytes(m.size) : '']
        .filter(Boolean)
        .join(' · ');
      return `<label class="iv-la-card${keep ? ' is-keep' : ''}">
        <input type="radio" name="iv-la-keep" value="${n}"${keep ? ' checked' : ''} />
        <img src="${escapeHtml(screenUrl(m, 480))}" alt="${escapeHtml(m.name)}" loading="lazy" decoding="async" />
        <span class="iv-la-name">${escapeHtml(m.name)}</span>
        <span class="iv-la-facts">${escapeHtml(facts)}</span>
        <span class="iv-la-keep">${escapeHtml(keep ? t('iv.la_keep_this', 'Keep this one') : t('iv.la_to_bin', 'To the Recycle Bin'))}</span>
      </label>`;
    })
    .join('');
  return `<p class="iv-la-count">${escapeHtml(t('iv.la_group', 'Group {n} of {total}', { n: at + 1, total }))}</p>
    <fieldset class="iv-la-grid"><legend class="sr-only">${escapeHtml(t('iv.la_choose', 'Choose the photo to keep'))}</legend>${cards}</fieldset>
    <div class="iv-la-actions">
      <button type="button" class="btn-pill-toggle" data-la="prev"${at === 0 ? ' disabled' : ''}>${escapeHtml(t('iv.la_prev', 'Previous group'))}</button>
      <button type="button" class="btn-pill-toggle" data-la="skip">${escapeHtml(t('iv.la_skip', 'Keep all, next group'))}</button>
      <button type="button" class="btn-pill-toggle is-primary" data-la="keep">${IV_ICONS.check}<span>${escapeHtml(t('iv.la_keep_btn', 'Keep the chosen one, move {n} to the Recycle Bin', { n: g.members.length - 1 }))}</span></button>
    </div>`;
}

/**
 * @param {{body: HTMLElement, folder: string, item: {path: string}, onClose: () => void,
 *   removed: (paths: string[]) => void, restored: () => void}} ctx
 */
export async function openLookalikes(ctx) {
  const panel = createPanel(ctx.body, t('iv.lookalikes', 'Look-alikes in this folder'), {
    onClose: ctx.onClose,
    cls: 'iv-lookalikes',
  });
  panel.content.innerHTML = statusHtml(t('iv.la_loading', 'Looking for photos that look the same…'));
  let res;
  try {
    res = await getLookalikes(ctx.folder);
  } catch (err) {
    panel.content.innerHTML = statusHtml(
      t('iv.la_failed', "The look-alikes couldn't load: {error}", { error: /** @type {any} */ (err)?.message || '' })
    );
    return panel;
  }
  if (panel.closed) return panel;
  if (res === null) {
    panel.content.innerHTML = statusHtml(t('iv.la_unavailable', "This server can't find look-alikes yet."));
    return panel;
  }
  const groups = normaliseGroups(res);
  // photos the server hasn't looked at yet (their small copies are being made): said, not hidden
  const waiting = Number(res && res.pending) || 0;
  const note = waiting
    ? `<p class="iv-note">${escapeHtml(t('iv.la_pending', "{n, plural, one {# photo here isn't looked at yet} other {# photos here aren't looked at yet}}. Open this again in a while.", { n: waiting }))}</p>`
    : '';
  // the group with the photo being looked at comes first
  const mine = groups.findIndex((g) => g.members.some((m) => m.path === ctx.item.path));
  if (mine > 0) groups.unshift(...groups.splice(mine, 1));
  let at = 0;
  const draw = () => {
    if (at >= groups.length) {
      panel.content.innerHTML =
        statusHtml(
          groups.length ? t('iv.la_done', 'All groups looked at.') : t('iv.la_none', 'No look-alikes in this folder.')
        ) + note;
      return;
    }
    panel.content.innerHTML = groupHtml(groups[at], at, groups.length) + note;
    /** @type {HTMLElement|null} */ (panel.content.querySelector('input[checked]'))?.focus({ preventScroll: true });
  };
  panel.content.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    if (input.name !== 'iv-la-keep') return;
    const g = groups[at];
    g.keeper = g.members[Number(input.value)].path;
    draw();
  });
  panel.content.addEventListener('click', async (e) => {
    const b = /** @type {HTMLButtonElement|null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-la]'));
    if (!b) return;
    const act = b.dataset.la;
    if (act === 'prev') at = Math.max(0, at - 1);
    else if (act === 'skip') at += 1;
    else if (act === 'keep') {
      const g = groups[at];
      // a RAW + JPEG pair is one photo: its RAW files go with the JPEG, never half of it (A11-QA-12)
      const rest = g.members.filter((m) => m.path !== g.keeper).flatMap((m) => [m.path, ...(m.raws || [])]);
      b.disabled = true;
      const ids = await moveToBin(rest);
      if (ids.length) {
        KibotoEventBus.emit('fm:refresh');
        ctx.removed(rest);
        offerBinUndo(ids, () => {
          KibotoEventBus.emit('fm:refresh');
          ctx.restored();
        });
      }
      at += 1;
    }
    draw();
  });
  draw();
  return panel;
}
