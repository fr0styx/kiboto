// Photos' Folders view (beside Timeline, one switch): a tree of only the folders Photos reads, with
// breadcrumbs. A folder shows the folders below it as cards and its own photos by day; tiles open,
// or tick while photos are being chosen for an album, as on the timeline. Everything comes from
// Kib's index, so no drive wakes: on a sleeping drive the small copies Kib keeps show (a plain tile
// where there is none) with one notice; while Kib still reads the folder it says so, with a count.
// Read-only: nothing here moves or renames a file.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { coverUrl, errorText, photosApi } from './api.js';
import { asleepNoteHtml, daysHtml, emptyHtml, flatten, mergeDays, paintTiles } from './grid.js';

/**
 * @typedef {{main: HTMLElement, overview: any, turn: () => number, isCurrent: (n: number) => boolean,
 *   chosen: () => Set<string>|null, bindTiles: (box: HTMLElement, items: any[]) => void,
 *   switcher: (now: string) => any, bindSwitch: (box: HTMLElement) => void,
 *   remember: (path: string) => void, openSettings: (opts: any) => void}} FoldersCtx
 */

/** The Timeline | Folders switch over both views; `now` is the one shown. */
export function switchHtml(/** @type {string} */ now) {
  const btn = (/** @type {string} */ id, /** @type {string} */ words) =>
    html`<button type="button" class="btn-pill-toggle is-small${now === id ? ' active' : ''}" data-pa-mode="${id}" aria-pressed="${String(now === id)}">${words}</button>`;
  return html`<div class="pa-switch-mode" role="group" data-i18n-aria-label="phs.mode" aria-label="${t('phs.mode', 'Show photos by')}">
    ${btn('timeline', t('photos.nav_timeline', 'Timeline'))}${btn('folders', t('photos.nav_folders', 'Folders'))}
  </div>`;
}

/** The way back up: All folders, then each folder down to the one shown (not a button). */
export function crumbsHtml(/** @type {{name: string, path: string}[]} */ crumbs) {
  const all = t('phs.all_folders', 'All folders');
  const items = [{ name: all, path: '' }, ...crumbs];
  return html`<nav class="pa-crumbs" data-i18n-aria-label="phs.crumbs" aria-label="${t('phs.crumbs', 'Where you are')}"><ol>
    ${items.map((c, i) =>
      i === items.length - 1
        ? html`<li><span aria-current="page">${c.name}</span></li>`
        : html`<li><button type="button" class="pa-crumb" data-crumb="${c.path}">${c.name}</button></li>`
    )}
  </ol></nav>`;
}

/** The folders below as cards: the newest photo's small copy (a plain card without one) and a count. */
export function folderCardsHtml(/** @type {any[]} */ folders) {
  return html`<ul class="pa-cards pa-folder-cards" role="list">
    ${folders.map(
      (f) => html`<li>
        <button type="button" class="pa-card" data-folder="${f.path}">
          ${
            f.cover?.thumb
              ? html`<img class="pa-card-pic" src="${coverUrl(f.cover.file_id)}" alt="" loading="lazy" />`
              : html`<span class="pa-card-pic pa-card-blank" aria-hidden="true"></span>`
          }
          <span class="pa-card-name">${f.name}</span>
          <span class="pa-card-count">${t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: f.count })}</span>
        </button>
      </li>`
    )}
  </ul>`;
}

/** The line about the folder's state: Kib still reading it (with how many so far) or waiting for its drive. */
export function stateHtml(/** @type {any} */ res) {
  if (res.state === 'scanning')
    return html`<p class="pa-note" role="status">${t('phs.still_looking', 'Still looking through this folder. Photos found so far: {n}.', { n: res.found || 0 })}</p>`;
  if (res.state === 'waiting')
    return html`<p class="pa-note" role="status">${t('phs.waits_drive', 'Kib reads this folder again when its drive is awake. You see what it found so far.')}</p>`;
  return '';
}

/** The top level with no folder at all: what to do next (administrators can add one). */
function noFoldersHtml(/** @type {any} */ ov) {
  const admin = Boolean(ov?.is_admin);
  return emptyHtml(
    admin
      ? t('phs.no_folders_admin', 'Photos has no folders to show yet. Add the folders that hold your photos.')
      : t(
          'phs.no_folders',
          'Photos has no folders you can open yet. An administrator chooses the folders Photos reads.'
        ),
    admin
      ? html`<button type="button" class="btn-pill-toggle is-primary empty-state-action" data-pa-add-folders>${t('phs.folder_add', 'Add a folder…')}</button>`
      : ''
  );
}

/** Draws the Folders view at `path` ("" for the top) into ctx.main; `quiet`: a folder that is gone
 *  falls back to the top without a word (the one kept from last time). */
export async function renderFolders(/** @type {FoldersCtx} */ ctx, path = '', { quiet = false } = {}) {
  const my = ctx.turn();
  const box = ctx.main;
  box.scrollTop = 0; // a folder opened starts at its top
  box.innerHTML = html`<p class="pa-note">${t('photos.loading', 'Reading…')}</p>`;
  let res;
  try {
    res = await photosApi.folders(path);
  } catch (err) {
    if (!ctx.isCurrent(my)) return null;
    // a folder that is gone from Photos' list: back to the top instead of a dead end
    if (path && /** @type {any} */ (err)?.body?.error === 'not_a_photo_folder') {
      if (!quiet) showToast(errorText(err), 'warn');
      ctx.remember('');
      return renderFolders(ctx, '');
    }
    box.innerHTML = html`<p class="pa-note" role="alert">${errorText(err)}</p>`;
    return null;
  }
  if (!ctx.isCurrent(my)) return null;
  ctx.remember(res.path || '');
  const cards = res.folders || [];
  let days = res.days || [];
  let next = res.next_offset ?? null;
  const draw = () => {
    const items = flatten(days);
    const empty = !cards.length && !items.length;
    box.innerHTML = html`${ctx.switcher('folders')}
      ${res.path ? crumbsHtml(res.crumbs || []) : ''}
      <div class="pa-head"><h2 class="pa-title">${res.path ? (res.crumbs || []).at(-1)?.name || res.path : t('phs.all_folders', 'All folders')}</h2>
        ${res.path ? html`<span class="pa-count">${t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: res.total || 0 })}</span>` : ''}</div>
      ${stateHtml(res)}
      ${asleepNoteHtml(items)}
      ${cards.length ? folderCardsHtml(cards) : ''}
      ${items.length ? daysHtml(days, 0, ctx.chosen()) : ''}
      ${empty && !res.path ? noFoldersHtml(ctx.overview) : ''}
      ${empty && res.path ? emptyHtml(res.state === 'scanning' ? t('phs.none_yet', 'No photos found here yet.') : t('photos.list_empty', 'No photos here.')) : ''}
      ${next !== null ? html`<button type="button" class="btn-pill-toggle pa-more" data-pa-more>${t('photos.more', 'Show more')}</button>` : ''}`;
    paintTiles(box, items);
    ctx.bindSwitch(box);
    ctx.bindTiles(box, items);
    box
      .querySelectorAll('[data-crumb]')
      .forEach((el) =>
        el.addEventListener('click', () => renderFolders(ctx, /** @type {HTMLElement} */ (el).dataset.crumb || ''))
      );
    box
      .querySelectorAll('[data-folder]')
      .forEach((el) =>
        el.addEventListener('click', () => renderFolders(ctx, /** @type {HTMLElement} */ (el).dataset.folder || ''))
      );
    box
      .querySelector('[data-pa-add-folders]')
      ?.addEventListener('click', () => ctx.openSettings({ tab: 'household', section: 'folders' }));
    const more = /** @type {HTMLButtonElement|null} */ (box.querySelector('[data-pa-more]'));
    more?.addEventListener('click', async () => {
      if (more.disabled) return;
      more.disabled = true;
      try {
        const page = await photosApi.folders(res.path, next || 0);
        days = mergeDays(days, page.days || []);
        next = page.next_offset ?? null;
      } catch (err) {
        showToast(errorText(err), 'error');
      }
      if (ctx.isCurrent(my)) draw();
    });
  };
  draw();
  return res;
}
