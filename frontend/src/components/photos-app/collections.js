// Photos' newer collections and the lines that say what is happening: Memories (every memory as a
// card), Albums (the year albums), Favourites (the viewer's star), the phone's Collections tiles, and
// the Library's status line while Kib reads (how many files so far; the folder for administrators)
// or while folders wait for a sleeping drive. All of it from Kib's index and what the overview says.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { errorText, photosApi } from './api.js';
import { emptyHtml } from './grid.js';
import { bindCards, cardHtml, loadMore, memoriesFrom, monthsOf } from './memories.js';
import { label, tilesHtml } from './nav.js';

/**
 * @typedef {{main: HTMLElement, overview: any, turn: () => number, isCurrent: (n: number) => boolean,
 *   setView: (v: string, then?: () => void) => any, prefs: () => any, months: () => any[]|null,
 *   showList: (title: string, load: (o: number) => Promise<any>, opts?: any) => Promise<any>}} Ctx
 */

const note = (/** @type {string} */ text, role = 'status') => html`<p class="pa-note" role="${role}">${text}</p>`;

/** The Library's status line: Kib reading now, or folders waiting for their drive (else nothing). */
export function statusHtml(/** @type {any} */ reading) {
  if (!reading) return '';
  let text = '';
  if (reading.state === 'reading')
    text = reading.folder
      ? t(
          'phb.reading_in',
          'Kib is reading photos in {folder}. Files read so far: {n}. New ones show as they are read.',
          {
            folder: reading.folder,
            n: Number(reading.files) || 0,
          }
        )
      : t('phb.reading', 'Kib is reading photos. Files read so far: {n}. New ones show as they are read.', {
          n: Number(reading.files) || 0,
        });
  else if (reading.state === 'waiting' && reading.waiting)
    text = t(
      'phb.waiting',
      'Folders waiting for their drive to wake: {n}. Kib reads them then; nothing is woken for it.',
      {
        n: Number(reading.waiting) || 0,
      }
    );
  if (!text) return '';
  return html`<p class="pa-status" role="status"><span class="pa-status-dot" aria-hidden="true"></span><span>${text}</span></p>`;
}

/** Memories: every memory as a card (the Library's row shows the same ones). */
export async function renderMemories(/** @type {Ctx} */ ctx, /** @type {(m: any) => void} */ open) {
  const my = ctx.turn();
  const box = ctx.main;
  box.innerHTML = String(note(t('photos.loading', 'Reading…')));
  const prefs = ctx.prefs();
  /** @type {any} */ let otd;
  let months = ctx.months();
  /** @type {any[]} */ let more;
  try {
    [otd, months, more] = await Promise.all([
      prefs?.on_this_day === false ? null : photosApi.onThisDay(),
      months || photosApi.months().then(monthsOf),
      loadMore(),
    ]);
  } catch (err) {
    if (ctx.isCurrent(my)) box.innerHTML = String(note(errorText(err), 'alert'));
    return null;
  }
  if (!ctx.isCurrent(my)) return null;
  const list = memoriesFrom(otd, months || [], more);
  const empty = otd?.skipped
    ? t('phs.otd_skipped', 'You chose to skip this day. Change it in Photo settings.')
    : t(
        'phb.mem_none',
        'No memories yet. They come from photos taken on this day in earlier years and from trips, as Kib reads them.'
      );
  box.innerHTML = String(html`<div class="pa-head"><h2 class="pa-title">${label('memories')}</h2></div>
    ${otd?.skipped && list.length ? note(empty) : ''}
    ${list.length ? html`<ul class="pa-mem-grid" role="list">${list.map(cardHtml)}</ul>` : emptyHtml(empty)}`);
  bindCards(box, list, open);
  return list;
}

/** Albums: the year albums (each year the person's photos were taken in), when they turned them on. */
export async function renderAlbums(/** @type {Ctx} */ ctx) {
  const my = ctx.turn();
  const box = ctx.main;
  box.innerHTML = String(note(t('photos.loading', 'Reading…')));
  let res;
  try {
    res = await photosApi.onThisDay();
  } catch (err) {
    if (ctx.isCurrent(my)) box.innerHTML = String(note(errorText(err), 'alert'));
    return null;
  }
  if (!ctx.isCurrent(my)) return null;
  const years = res?.year_albums || [];
  const count = (/** @type {number} */ n) => t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n });
  box.innerHTML = String(html`<div class="pa-head"><h2 class="pa-title">${label('albums')}</h2></div>
    ${
      years.length
        ? html`<h3 class="pa-day-title">${t('phs.year_albums_h', 'Years')}</h3>
          <div class="pa-places">${years.map(
            (/** @type {any} */ y) =>
              html`<button type="button" class="btn-pill-toggle is-small" data-year="${y.year}">${y.year} · ${count(y.count)}</button>`
          )}</div>`
        : emptyHtml(t('phb.albums_none', 'No year albums yet: they show once Kib has read photos with a date.'))
    }`);
  box.querySelectorAll('[data-year]').forEach((el) =>
    el.addEventListener('click', () => {
      const y = /** @type {HTMLElement} */ (el).dataset.year || '';
      ctx.showList(y, (o) => photosApi.album('year', y, o), { back: 'albums' });
    })
  );
  return years;
}

/** Favourites: the photos the person marked with the viewer's star. */
export function renderFavourites(/** @type {Ctx} */ ctx) {
  return ctx.showList(label('favourites'), (o) => photosApi.favourites(o), {
    empty: t(
      'phb.fav_none',
      'No favourites yet. Mark a photo with the star in the viewer, or select photos and choose Favourite.'
    ),
  });
}

/** The phone's Collections tab: a tile for each collection this person can use. */
export function renderTiles(
  /** @type {Ctx} */ ctx,
  /** @type {string[]} */ shown,
  /** @type {Record<string, number|undefined>} */ counts
) {
  ctx.turn();
  const box = ctx.main;
  box.innerHTML = String(tilesHtml(shown, counts));
  box
    .querySelectorAll('[data-open]')
    .forEach((el) =>
      el.addEventListener('click', () => ctx.setView(/** @type {HTMLElement} */ (el).dataset.open || ''))
    );
}
