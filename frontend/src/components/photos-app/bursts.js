// A burst's sheet (later-bursts, the PhotosBurst and PhotosBurstPhone boards): the Library shows a
// camera's quick series as one tile with a count while the person stacks bursts (Photo settings ›
// Bursts and rules); the tile opens this sheet: the burst's photos in the order taken, a big look at
// the one picked, Open it in the viewer, and Keep only this one, which moves the others to the Trash
// of their folder (Photos' own Move to Trash, asked first; they can be restored there). Nothing is
// moved without that question. Words of its own (phburst); Photos hands it what it needs.
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showDangerConfirm, showToast } from '../../toast.js';

await loadTexts('phburst');

/**
 * What Photos lends the sheet.
 * @typedef {{host: HTMLElement, coverUrl: (id: number, edge?: number) => string,
 *   openPhoto: (items: any[], i: number) => any, toBin: (paths: string[]) => Promise<any>}} Deps
 */

const icon = (/** @type {string} */ name) =>
  html`<svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${name}" /></svg>`;

/** "10:00:01": when a photo of the burst was taken (the camera's clock, to the second). */
export const timeOf = (/** @type {any} */ p) => String(p?.taken_at || '').slice(11, 19);

/** The sheet's markup for the burst's photos with photo `pick` the one picked. */
export function sheetHtml(
  /** @type {any[]} */ items,
  /** @type {number} */ pick,
  /** @type {Deps['coverUrl']} */ cover
) {
  const p = items[pick] || items[0];
  const big = p?.thumb ? cover(p.file_id, p.thumb_edge) : '';
  const others = items.length - 1;
  return html`<section class="pa-rawask pa-burst" role="dialog" aria-modal="true" aria-labelledby="pa-burst-title">
    <div class="pa-burst-head">
      <h2 class="pa-rawask-title" id="pa-burst-title">${t('phburst.title', '{n, plural, one {Burst of # photo} other {Burst of # photos}}', { n: items.length })}</h2>
      <button type="button" class="pa-icon-btn" data-burst-close title="${t('common.close', 'Close')}" aria-label="${t('common.close', 'Close')}">${icon('x')}</button>
    </div>
    <div class="pa-burst-big">${big ? html`<img src="${big}" alt="${p.name}" decoding="async" />` : html`<span class="pa-note">${p?.name || ''}</span>`}</div>
    <p class="pa-rawask-text" role="status">${t('phburst.picked', '{name} · taken {time}', { name: p?.name || '', time: timeOf(p) })}</p>
    <div class="pa-burst-strip" role="group" aria-label="${t('phburst.strip', 'Photos of the burst')}">${items.map(
      (it, i) =>
        html`<button type="button" class="pa-tile pa-burst-shot${i === pick ? ' is-chosen' : ''}" data-burst-i="${i}" aria-pressed="${String(i === pick)}" aria-label="${it.name}">${
          it.thumb ? html`<img src="${cover(it.file_id, it.thumb_edge)}" alt="" loading="lazy" decoding="async" />` : ''
        }${i === 0 ? html`<span class="pa-tile-raw">${t('phburst.first', 'First')}</span>` : ''}</button>`
    )}</div>
    <p class="pa-rawask-text">${t('phburst.keep_note', 'Keep only this one moves {n, plural, one {# other photo} other {# other photos}} to the Trash of their folder. They can be restored there.', { n: others })}</p>
    <div class="pa-rawask-btns">
      <button type="button" class="btn-pill-toggle is-ghost" data-burst-open>${t('phburst.open', 'Open')}</button>
      <button type="button" class="btn-pill-toggle is-danger" data-burst-keep${others ? '' : raw(' disabled')} title="${others ? t('phburst.keep_best', 'Keep this & bin the rest') : t('phburst.keep_none_title', 'This burst has only one photo')}">${t('phburst.keep_best', 'Keep this & bin the rest')}</button>
    </div>
  </section>`;
}

/** The paths that go when photo `pick` is kept: every other photo of the burst, never one already in a Trash. */
export const othersOf = (/** @type {any[]} */ items, /** @type {number} */ pick) =>
  items.filter((p, i) => i !== pick && p?.path && !String(p.path).includes('/.RecycleBin/')).map((p) => p.path);

/**
 * Opens a burst's sheet. Answers 'kept' (the others went to the Trash), 'open' (the viewer opened)
 * or null (closed).
 * @param {string} key the burst's key (the tile's burst.key) @param {Deps} deps
 */
export async function openBurst(key, deps) {
  /** @type {any[]} */ let items;
  try {
    items = (await api.get(`/api/photos/bursts/${encodeURIComponent(key)}`, { dedupe: false })).items || [];
  } catch (e) {
    showToast(/** @type {any} */ (e)?.message || t('phburst.gone', 'This burst is not there any more.'), 'error');
    return null;
  }
  if (!items.length) return null;
  const back = /** @type {HTMLElement|null} */ (document.activeElement);
  const wrap = document.createElement('div');
  wrap.className = 'pa-rawask-back';
  deps.host.appendChild(wrap);
  let pick = 0;
  /** @type {(v: string|null) => void} */ let resolve = () => {};
  const finished = new Promise((r) => (resolve = r));
  const done = (/** @type {string|null} */ how) => {
    wrap.remove();
    if (how !== 'open' && back?.isConnected) back.focus();
    resolve(how);
  };
  const draw = (focusShot = false) => {
    wrap.innerHTML = String(sheetHtml(items, pick, deps.coverUrl));
    wrap.querySelector('[data-burst-close]')?.addEventListener('click', () => done(null));
    wrap.querySelectorAll('[data-burst-i]').forEach((b) =>
      b.addEventListener('click', () => {
        pick = Number(/** @type {HTMLElement} */ (b).dataset.burstI);
        draw(true);
      })
    );
    wrap.querySelector('[data-burst-open]')?.addEventListener('click', () => {
      done('open');
      deps.openPhoto(items, pick);
    });
    wrap.querySelector('[data-burst-keep]')?.addEventListener('click', () => keep());
    const at = focusShot ? `[data-burst-i="${pick}"]` : '[data-burst-close]';
    /** @type {HTMLElement|null} */ (wrap.querySelector(at))?.focus();
  };
  const keep = () => {
    const paths = othersOf(items, pick);
    if (!paths.length) return;
    showDangerConfirm(
      t('phburst.ask_title', 'Keep only this one?'),
      t('phburst.ask_text', 'Photos that go to the Trash: {n}. They can be restored there.', { n: paths.length }),
      async () => {
        done('kept');
        await deps.toBin(paths);
      }
    );
  };
  wrap.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation(); // the sheet closes, not Photos behind it
      done(null);
      return;
    }
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    if (!(/** @type {Element} */ (e.target).closest('[data-burst-i]'))) return;
    pick = Math.max(0, Math.min(items.length - 1, pick + (e.key === 'ArrowRight' ? 1 : -1)));
    draw(true);
  });
  wrap.addEventListener('click', (e) => {
    if (e.target === wrap) done(null);
  });
  draw();
  return finished;
}
