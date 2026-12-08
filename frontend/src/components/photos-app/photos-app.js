// Photos: an app of its own (in the dock, and "Photos" in File Explorer's sidebar). It reads Kib's
// photo index, never a drive: the timeline (justified rows, Years · Months · Days, a date scrubber:
// timeline.js), On this day, places and things, a map, people
// (off until an administrator turns it on), shared family albums and search. Timeline and Folders
// share one switch: Folders walks the folders Photos reads (folders.js). A photo opens in the
// picture viewer; one on a sleeping drive asks first.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { KibotoEventBus } from '../../event-bus.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import { worldMapPointsSvg } from '../image-viewer/world-map.js';
import { coverUrl, photosApi, errorText } from './api.js';
import {
  asleepNoteHtml,
  asleepState,
  daysHtml,
  emptyHtml,
  flatten,
  mergeDays,
  openPhoto,
  paintTiles,
  tileHtml,
} from './grid.js';
import { renderFolders, switchHtml } from './folders.js';
import { renderPeople } from './people.js';
import { renderShared } from './shared-albums.js';
import { renderTimeline, stopTimeline } from './timeline.js';
import '../../styles/photos-app-lazy.css';
import { signedUrl } from '../../signed-url.js';

const WIN_ID = 'photos-window';
const DOCK_ID = 'photos';
export const VIEWS = ['timeline', 'onthisday', 'places', 'things', 'map', 'same', 'people', 'shared'];
/** Views with no sidebar item of their own: Folders sits under Timeline, behind the switch. */
const SHOWN_UNDER = /** @type {Record<string, string>} */ ({ folders: 'timeline' });
const known = (/** @type {string|undefined} */ v) => Boolean(v && (VIEWS.includes(v) || v in SHOWN_UNDER));

/** The state of the open window. */
export const S = {
  view: 'timeline',
  /** @type {any} */ overview: null,
  /** @type {any} the person's own photo settings (For me), from the overview */ prefs: null,
  /** @type {any} */ albums: null,
  /** @type {{title: string, chosen: Set<string>, done: (paths: string[]) => void, items?: any[]}|null} */ pick: null,
  folder: '', // the folder the Folders view showed last ("" for the top), kept in the person's settings
  started: false, // the first open follows the person's "Start with" (Timeline or Folders)
  seq: 0, // the view drawn last: a slower, older one that answers after it is dropped
  opens: 0, // openPhotos calls: a later one takes over from an earlier one still loading the overview
  /** @type {{view: string, then?: () => void, blind: boolean}|null} the view drawn last, and whether without the overview */
  drawn: null,
};

/** A new view starts drawing: anything still loading for an older one is dropped when it answers. */
export const turn = () => ++S.seq;
/** Whether the view that took turn `n` is still the one shown. */
export const isCurrent = (/** @type {number} */ n) => n === S.seq;

/** Each view's icon in the sidebar (from the shared icon sprite, as Settings' sidebar has them). */
const NAV_ICONS = /** @type {Record<string, string>} */ ({
  timeline: 'image',
  onthisday: 'calendar',
  places: 'map-pin',
  things: 'tag',
  map: 'map',
  same: 'files', // Photos that look the same (D3)
  people: 'users',
  shared: 'folders',
});

function navLabel(/** @type {string} */ view) {
  const words = {
    timeline: () => t('photos.nav_timeline', 'Timeline'),
    onthisday: () => t('photos.nav_onthisday', 'On this day'),
    places: () => t('photos.nav_places', 'Places'),
    things: () => t('photos.nav_things', 'Things'),
    map: () => t('photos.nav_map', 'Map'),
    same: () => t('fsp.look_alike', 'Photos that look the same'),
    people: () => t('photos.nav_people', 'People'),
    shared: () => t('photos.nav_shared', 'Shared albums'),
  };
  return /** @type {Record<string, () => string>} */ (words)[view]?.() || view;
}

/** The window's markup: the views on the left (a row of tabs on a phone), the view on the right. */
export function windowHtml() {
  const ctl = (
    /** @type {string} */ act,
    /** @type {string} */ cls,
    /** @type {string} */ key,
    /** @type {string} */ words
  ) =>
    html`<button type="button" class="win-btn ${cls}" data-paw="${act}" title="${t(key, words)}" aria-label="${t(key, words)}"></button>`;
  return html`<div id="${WIN_ID}" class="os-window pa-window" role="dialog" aria-labelledby="pa-title">
    <div class="os-window-header">
      <div class="os-window-title">
        <svg class="ic pa-ic" aria-hidden="true"><use href="#i-camera" /></svg><span id="pa-title">${t('photos.title', 'Photos')}</span>
      </div>
      <button type="button" class="pa-gear" data-pa-gear data-i18n-title="phs.title" data-i18n-aria-label="phs.title" title="${t('phs.title', 'Photo settings')}" aria-label="${t('phs.title', 'Photo settings')}">
        <svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-settings" /></svg>
      </button>
      <div class="os-window-controls">
        ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}${ctl(
          'close',
          'close-btn',
          'diagnostics.close_btn',
          'Close'
        )}
      </div>
    </div>
    <div class="pa-layout">
      <nav class="pa-nav" data-i18n-aria-label="photos.title" aria-label="${t('photos.title', 'Photos')}">
        <form class="pa-search" role="search" data-pa-search>
          <input type="search" class="pa-input" name="q" maxlength="200" placeholder="${t('photos.search', 'Search photos')}"
            data-i18n-aria-label="photos.search" aria-label="${t('photos.search', 'Search photos')}" />
        </form>
        ${VIEWS.map(
          (v) =>
            html`<button type="button" class="pa-nav-item" data-view="${v}"><svg class="zi pa-nav-ic" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${NAV_ICONS[v]}" /></svg><span>${navLabel(v)}</span></button>`
        )}
      </nav>
      <main class="pa-main" tabindex="-1">
        <div class="pa-pickbar" data-pa-pickbar hidden></div>
        <div class="pa-tools" data-pa-tools hidden></div>
        <div class="pa-stage" data-pa-stage>
          <div class="pa-view" data-pa-view></div>
          <div class="pa-mbar" data-pa-mbar aria-hidden="true" hidden></div>
          <div class="pa-scrub-host" data-pa-scrub hidden></div>
        </div>
      </main>
    </div>
  </div>`;
}

const $ = (/** @type {string} */ sel) => /** @type {HTMLElement|null} */ (document.querySelector(`#${WIN_ID} ${sel}`));

function hide(/** @type {HTMLElement} */ win, /** @type {string} */ how) {
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const dm = /** @type {any} */ (window).DockManager;
  if (dm) (how === 'close' ? dm.closeWindow : dm.minimize).call(dm, DOCK_ID);
  if (how === 'close') {
    S.pick = null; // a choice left half-made ends with the window, and so does its bar
    drawPickBar();
  }
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  document.body.insertAdjacentHTML('beforeend', windowHtml());
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const w = win;
  w.querySelector('[data-paw="min"]')?.addEventListener('click', () => hide(w, 'min'));
  w.querySelector('[data-paw="close"]')?.addEventListener('click', () => hide(w, 'close'));
  w.querySelector('[data-paw="max"]')?.addEventListener('click', () => {
    if (w.dataset.snapped === 'maximize') restoreWindowSnap(w, DOCK_ID);
    else applyWindowSnap(w, 'maximize', DOCK_ID);
  });
  w.querySelector('[data-pa-gear]')?.addEventListener('click', () => showSettings());
  w.querySelectorAll('[data-view]').forEach((b) =>
    b.addEventListener('click', () => setView(/** @type {string} */ (/** @type {HTMLElement} */ (b).dataset.view)))
  );
  w.querySelector('[data-pa-search]')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const q = /** @type {HTMLInputElement} */ (w.querySelector('[data-pa-search] input')).value.trim();
    if (q) search(q);
  });
  makeDraggable(w, w.querySelector('.os-window-header'));
  w.addEventListener('mousedown', () => bringToFront(w));
  return w;
}

function markNav(/** @type {string} */ shown) {
  const view = SHOWN_UNDER[shown] || shown;
  document.querySelectorAll(`#${WIN_ID} [data-view]`).forEach((b) => {
    const on = /** @type {HTMLElement} */ (b).dataset.view === view;
    b.classList.toggle('is-active', on);
    // opening or restoring the window puts focus here (window-focus.js), not in the search box
    b.toggleAttribute('data-focus-first', on);
    if (on) b.setAttribute('aria-current', 'page');
    else b.removeAttribute('aria-current');
  });
}

/** Views the person turned off under For me leave the sidebar. */
export function hiddenViews(/** @type {any} */ prefs) {
  if (!prefs) return [];
  return [!prefs.people && 'people', !prefs.map && 'map', !prefs.on_this_day && 'onthisday'].filter(Boolean);
}

/** Puts the person's settings to work: the sidebar, and the view shown drawn again with them. */
export function applyPrefs(/** @type {any} */ prefs, redraw = true) {
  S.prefs = prefs;
  if (S.overview) S.overview.prefs = prefs;
  const gone = hiddenViews(prefs);
  document.querySelectorAll(`#${WIN_ID} .pa-nav [data-view]`).forEach((b) => {
    /** @type {HTMLElement} */ (b).hidden = gone.includes(/** @type {HTMLElement} */ (b).dataset.view || '');
  });
  if (!redraw) return null;
  return setView(gone.includes(S.view) || !known(S.view) ? 'timeline' : S.view);
}

/** Opens Photo settings over the app; `tab` "household" for administrators, `section` scrolls to one part. */
export async function showSettings(/** @type {{tab?: string, section?: string}} */ opts = {}) {
  const win = document.getElementById(WIN_ID);
  if (!win) return null;
  const m = await import('./settings.js');
  const faces = (ctx.faces || S.overview?.faces)?.enabled; // the People view's answer is the newer one
  return m.openSettings(win, {
    ...opts,
    faces: typeof faces === 'boolean' ? faces : undefined,
    onChange: (p) => applyPrefs(p),
    onPeople: () => setView('people'),
  });
}

const viewEl = () => /** @type {HTMLElement} */ ($('[data-pa-view]'));
const note = (/** @type {string} */ text, role = 'status') => html`<p class="pa-note" role="${role}">${text}</p>`;

/** The line for a library with no photos: Kib has read none of the person's photos yet. */
export function emptyText(/** @type {any} */ ov) {
  if (ov && ov.index === false)
    return t(
      'phs.empty_unread',
      "Kib hasn't read any photos yet. Photos shows only what Kib has read, so no drive is woken. An administrator chooses the folders Photos reads in Photo settings."
    );
  return t('phs.empty', 'No photos you can open are in Photos yet. Folders shows what Kib is still reading.');
}

/** The Timeline | Folders switch: it changes the view and is kept as the person's "Start with". */
function bindSwitch(/** @type {HTMLElement} */ box) {
  box.querySelectorAll('[data-pa-mode]').forEach((el) =>
    el.addEventListener('click', () => {
      const mode = /** @type {HTMLElement} */ (el).dataset.paMode || 'timeline';
      if (mode === S.view) return;
      setView(mode);
      if (S.prefs?.start === mode) return;
      if (S.prefs) S.prefs = { ...S.prefs, start: mode };
      photosApi.setMine({ start: mode }).catch(() => {}); // the view changed; only next time's start is lost
    })
  );
}

/**
 * Shows a list of photos by day, a page at a time ("Show more"), with a Back button when `back`
 * names the view to go back to. Tiles open the photo, or tick it while photos are being chosen.
 * @param {string} title @param {(offset: number) => Promise<any>} load @param {{back?: string, asleepAll?: boolean}} [opts]
 */
export async function showList(title, load, opts = {}) {
  const my = turn();
  const box = viewEl();
  box.innerHTML = note(t('photos.loading', 'Reading…'));
  /** @type {any[]} */ let days = [];
  let next = /** @type {number|null} */ (0);
  let total = 0;
  const more = async () => {
    const res = await load(next || 0);
    const asleep = opts.asleepAll || res?.state === 'asleep';
    const page = (res?.days || []).map((/** @type {any} */ d) => ({
      ...d,
      items: d.items.map((/** @type {any} */ p) => (asleep ? { ...p, asleep: true } : p)),
    }));
    days = mergeDays(days, page);
    next = res?.next_offset ?? null;
    total = res?.total ?? flatten(days).length;
  };
  try {
    await more();
  } catch (err) {
    if (isCurrent(my)) box.innerHTML = note(errorText(err), 'alert');
    return null;
  }
  if (!isCurrent(my)) return null;
  const draw = () => {
    const items = flatten(days);
    box.innerHTML = html`<div class="pa-head">
        ${opts.back ? html`<button type="button" class="btn-pill-toggle is-ghost is-small" data-pa-back>${t('photos.back', 'Back')}</button>` : ''}
        <h2 class="pa-title">${title}</h2>
        <span class="pa-count">${t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: total })}</span>
      </div>
      ${asleepNoteHtml(items)}
      ${items.length ? daysHtml(days, 0, S.pick ? S.pick.chosen : null) : emptyHtml(t('photos.list_empty', 'No photos here.'))}
      ${next !== null ? html`<button type="button" class="btn-pill-toggle pa-more" data-pa-more>${t('photos.more', 'Show more')}</button>` : ''}`;
    paintTiles(box, items);
    box.querySelector('[data-pa-back]')?.addEventListener('click', () => setView(/** @type {string} */ (opts.back)));
    const moreBtn = /** @type {HTMLButtonElement|null} */ (box.querySelector('[data-pa-more]'));
    moreBtn?.addEventListener('click', async () => {
      if (moreBtn.disabled) return; // a second press would add the same page twice
      moreBtn.disabled = true;
      try {
        await more();
      } catch (err) {
        showToast(errorText(err), 'error');
      }
      if (isCurrent(my)) draw();
    });
    bindTiles(box, items);
  };
  draw();
  return { days, next, total };
}

/** A tile opens its photo, or (while choosing) ticks it. */
function bindTiles(/** @type {HTMLElement} */ box, /** @type {any[]} */ items) {
  box.querySelectorAll('.pa-tile[data-i]').forEach((el) =>
    el.addEventListener('click', () => {
      const i = Number(/** @type {HTMLElement} */ (el).dataset.i);
      if (!S.pick) {
        openPhoto(items, i);
        return;
      }
      const p = items[i];
      if (!p) return;
      if (S.pick.chosen.has(p.path)) S.pick.chosen.delete(p.path);
      else S.pick.chosen.add(p.path);
      el.classList.toggle('is-chosen', S.pick.chosen.has(p.path));
      el.setAttribute('aria-pressed', String(S.pick.chosen.has(p.path)));
      drawPickBar();
    })
  );
}

/** The bar shown while photos are being chosen: how many, Done and Cancel. */
function drawPickBar() {
  const bar = $('[data-pa-pickbar]');
  if (!bar) return;
  bar.hidden = !S.pick;
  if (!S.pick) {
    bar.innerHTML = '';
    return;
  }
  const n = S.pick.chosen.size;
  bar.innerHTML = html`<span class="pa-pick-title">${S.pick.title}</span>
    <span class="pa-pick-count" role="status">${t('photos.chosen', '{n, plural, =0 {None chosen} one {# chosen} other {# chosen}}', { n })}</span>
    <button type="button" class="btn-pill-toggle is-primary is-small" data-pick-done${n ? '' : ' disabled'}>${t('photos.done', 'Done')}</button>
    <button type="button" class="btn-pill-toggle is-ghost is-small" data-pick-cancel>${t('photos.cancel', 'Cancel')}</button>`;
  bar.querySelector('[data-pick-done]')?.addEventListener('click', () => {
    const pick = S.pick;
    S.pick = null;
    drawPickBar();
    pick?.done([...pick.chosen]);
  });
  bar.querySelector('[data-pick-cancel]')?.addEventListener('click', () => {
    S.pick = null;
    drawPickBar();
    setView('shared');
  });
}

/** Choose photos from the library (the timeline); `done` gets their paths. */
export function pick(/** @type {string} */ title, /** @type {(paths: string[]) => void} */ done) {
  S.pick = { title, chosen: new Set(), done };
  drawPickBar();
  setView('timeline');
}

/** Choose among the photos given (e.g. an album's, to take some out). */
export function pickFrom(
  /** @type {any[]} */ items,
  /** @type {string} */ title,
  /** @type {(paths: string[]) => void} */ done
) {
  S.pick = { title, chosen: new Set(), done, items };
  drawPickBar();
  turn();
  const box = viewEl();
  const mark = asleepState(items).state === 'some';
  box.innerHTML = html`<div class="pa-grid">${items.map((p, i) => tileHtml(p, i, /** @type {any} */ (S.pick).chosen, mark))}</div>`;
  paintTiles(box, items);
  bindTiles(box, items);
}

/** The person's own Immich photos found by a search (the household's switch), as small pictures. */
export function immichHtml(/** @type {any[]} */ items) {
  if (!items?.length) return '';
  return html`<section class="pa-day pa-immich"><h3 class="pa-day-title">${t('phs.from_immich', 'From your Immich')}</h3>
    <div class="pa-grid">${items.map(
      (
        p
      ) => html`<a class="pa-tile" href="${p.immich_url || '#'}" target="_blank" rel="noopener" title="${p.name || ''}" aria-label="${p.name || t('phs.immich_photo', 'Immich photo')}">
        <img src="${signedUrl(p.thumbnail_url)}" alt="" loading="lazy" decoding="async" /></a>`
    )}</div></section>`;
}

async function search(/** @type {string} */ q) {
  markNav('');
  S.view = 'search';
  /** @type {any[]} */ let immich = [];
  const shown = await showList(t('photos.results', 'Photos with “{q}”', { q }), async (o) => {
    const res = await photosApi.search(q, o);
    if (!o) immich = res?.immich || [];
    return res;
  });
  if (shown && immich.length) viewEl().insertAdjacentHTML('beforeend', String(immichHtml(immich)));
  return shown;
}

/** Smart albums (places or things) as cards with their newest photo. */
export function albumCardsHtml(/** @type {any[]} */ list) {
  return html`<ul class="pa-cards" role="list">
    ${list.map(
      (a) => html`<li>
        <button type="button" class="pa-card" data-key="${a.key}" data-name="${a.name}">
          ${
            a.cover?.thumb
              ? html`<img class="pa-card-pic" src="${coverUrl(a.cover.file_id)}" alt="" loading="lazy" />`
              : html`<span class="pa-card-pic pa-card-blank" aria-hidden="true"></span>`
          }
          <span class="pa-card-name">${a.name}${a.country ? html`<small> · ${a.country}</small>` : ''}</span>
          <span class="pa-card-count">${t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: a.count })}</span>
        </button>
      </li>`
    )}
  </ul>`;
}

async function showSmart(/** @type {'places'|'things'} */ which) {
  const my = turn();
  const box = viewEl();
  box.innerHTML = note(t('photos.loading', 'Reading…'));
  try {
    S.albums = S.albums || (await photosApi.albums());
  } catch (err) {
    if (isCurrent(my)) box.innerHTML = note(errorText(err), 'alert');
    return;
  }
  if (!isCurrent(my)) return;
  const list = S.albums?.[which] || [];
  const kind = which === 'places' ? 'place' : 'thing';
  const empty =
    which === 'places'
      ? t('photos.places_none', 'No places yet: Kib finds them in photos that carry a location.')
      : t('photos.things_none', 'No things yet: Kib names what photos show as it reads them.');
  box.innerHTML = html`<div class="pa-head"><h2 class="pa-title">${navLabel(which)}</h2></div>
    ${list.length ? albumCardsHtml(list) : emptyHtml(empty)}`;
  box.querySelectorAll('[data-key]').forEach((el) =>
    el.addEventListener('click', () => {
      const d = /** @type {HTMLElement} */ (el).dataset;
      showList(d.name || '', (o) => photosApi.album(kind, d.key || '', o), { back: which });
    })
  );
}

async function showMap() {
  const my = turn();
  const box = viewEl();
  box.innerHTML = note(t('photos.loading', 'Reading…'));
  let res;
  try {
    res = await photosApi.map();
  } catch (err) {
    if (isCurrent(my)) box.innerHTML = note(errorText(err), 'alert');
    return;
  }
  if (!isCurrent(my)) return;
  const points = res.points || [];
  const open = (/** @type {any} */ p) =>
    showList(p.place || t('photos.map_here', 'Here'), (o) => photosApi.album('cell', p.key, o), { back: 'map' });
  box.innerHTML = html`<div class="pa-head"><h2 class="pa-title">${navLabel('map')}</h2></div>
    ${
      points.length
        ? html`<div class="pa-map" data-pa-map></div>
          <p class="pa-note">${t('photos.map_note', 'The map is drawn on this NAS; no map service is asked.')}</p>
          <ul class="pa-places" role="list">
            ${points.map(
              (/** @type {any} */ p, /** @type {number} */ i) => html`<li>
                <button type="button" class="btn-pill-toggle is-small" data-point="${i}">
                  ${p.place || t('photos.map_here', 'Here')} · ${t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: p.count })}
                </button>
              </li>`
            )}
          </ul>`
        : emptyHtml(t('photos.map_none', 'No photos with a location yet.'))
    }`;
  const map = box.querySelector('[data-pa-map]');
  if (map) {
    map.innerHTML = worldMapPointsSvg(points);
    map.addEventListener('click', (e) => {
      const key = /** @type {Element} */ (e.target).getAttribute?.('data-key');
      const p = points.find((/** @type {any} */ x) => x.key === key);
      if (p) open(p);
    });
  }
  box
    .querySelectorAll('[data-point]')
    .forEach((el) =>
      el.addEventListener('click', () => open(points[Number(/** @type {HTMLElement} */ (el).dataset.point)]))
    );
}

async function showOnThisDay() {
  const my = turn();
  const box = viewEl();
  box.innerHTML = note(t('photos.loading', 'Reading…'));
  let res;
  try {
    res = await photosApi.onThisDay();
  } catch (err) {
    if (isCurrent(my)) box.innerHTML = note(errorText(err), 'alert');
    return;
  }
  if (!isCurrent(my)) return;
  const years = res.years || [];
  const yearAlbums = res.year_albums || [];
  const days = years.map((/** @type {any} */ y) => ({ date: '', count: y.count, items: y.items, y }));
  const items = flatten(days);
  const mark = asleepState(items).state === 'some';
  let i = 0;
  box.innerHTML = html`<div class="pa-head"><h2 class="pa-title">${navLabel('onthisday')}</h2></div>
    ${asleepNoteHtml(items)}
    ${
      years.length
        ? years.map(
            (/** @type {any} */ y) => html`<section class="pa-day">
            <h3 class="pa-day-title">
              ${t('photos.years_ago', '{n, plural, one {# year ago} other {# years ago}}', { n: y.years_ago })}
              <span class="pa-day-count">${y.year} · ${t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: y.count })}</span>
            </h3>
            <div class="pa-grid">${y.items.map((/** @type {any} */ p) => tileHtml(p, i++, null, mark))}</div>
          </section>`
          )
        : emptyHtml(
            res.skipped
              ? t('phs.otd_skipped', 'You chose to skip this day. Change it in Photo settings.')
              : t('photos.otd_none', 'No photos from this day in earlier years.')
          )
    }
    ${
      yearAlbums.length
        ? html`<h3 class="pa-day-title">${t('phs.year_albums_h', 'Years')}</h3>
          <div class="pa-places">${yearAlbums.map(
            (/** @type {any} */ y) =>
              html`<button type="button" class="btn-pill-toggle is-small" data-year="${y.year}">${y.year} · ${t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: y.count })}</button>`
          )}</div>`
        : ''
    }`;
  paintTiles(box, items);
  bindTiles(box, items);
  box.querySelectorAll('[data-year]').forEach((el) =>
    el.addEventListener('click', () => {
      const y = /** @type {HTMLElement} */ (el).dataset.year || '';
      showList(y, (o) => photosApi.album('year', y, o), { back: 'onthisday' });
    })
  );
}

const ctx = {
  get main() {
    return viewEl();
  },
  get overview() {
    return S.overview;
  },
  showList,
  pick,
  pickFrom,
  turn,
  isCurrent,
  setView: (/** @type {string} */ v, /** @type {(() => void)|undefined} */ then) => setView(v, then),
  /** @type {any} face recognition as the People view last read it (people.js) */ faces: null,
  showHidden: false, // People shows the people this person hid too ("Show hidden people")
  /** the person's settings changed in a view (People's "Show again"): kept, the view redraws itself */
  applyPrefs: (/** @type {any} */ p) => applyPrefs(p, false),
};

/** What the Folders view draws with (folders.js). */
const foldersCtx = {
  get main() {
    return viewEl();
  },
  get overview() {
    return S.overview;
  },
  turn,
  isCurrent,
  chosen: () => (S.pick ? S.pick.chosen : null),
  bindTiles,
  switcher: switchHtml,
  bindSwitch,
  remember: (/** @type {string} */ path) => rememberFolder(path),
  openSettings: (/** @type {any} */ opts) => showSettings(opts),
};

/** What the Timeline draws with (timeline.js). */
const timelineCtx = {
  get main() {
    return viewEl();
  },
  get win() {
    return document.getElementById(WIN_ID);
  },
  get tools() {
    return /** @type {HTMLElement} */ ($('[data-pa-tools]'));
  },
  get stage() {
    return /** @type {HTMLElement} */ ($('[data-pa-stage]'));
  },
  get scrub() {
    return /** @type {HTMLElement} */ ($('[data-pa-scrub]'));
  },
  get bar() {
    return /** @type {HTMLElement} */ ($('[data-pa-mbar]'));
  },
  prefs: () => S.prefs,
  turn,
  isCurrent,
  chosen: () => (S.pick ? S.pick.chosen : null),
  onChosen: () => drawPickBar(),
  switcher: switchHtml,
  bindSwitch,
  /** the person's own view choices (Square tiles): kept at once, saved for next time */
  savePrefs: (/** @type {any} */ changes) => {
    if (S.prefs) S.prefs = { ...S.prefs, ...changes };
    if (S.overview) S.overview.prefs = S.prefs;
    return photosApi.setMine(changes);
  },
};

/** The folder Folders shows: kept in the person's own photo settings, so Photos opens there on any
 *  device. A failed save only loses next time's folder. */
export function rememberFolder(/** @type {string} */ path) {
  S.folder = path;
  if (!S.prefs || S.prefs.folder === path) return null;
  S.prefs = { ...S.prefs, folder: path };
  if (S.overview) S.overview.prefs = S.prefs;
  return photosApi.setMine({ folder: path }).catch(() => null);
}

/** Shows one of the views; `then` draws something else in it instead (e.g. an album). */
export function setView(/** @type {string} */ view, /** @type {(() => void)|undefined} */ then = undefined) {
  S.view = view;
  markNav(view);
  stopTimeline(); // its rail, month bar and tools belong to it alone
  turn(); // whatever an older view still loads is dropped, also when `then` draws without a turn
  S.drawn = { view, then, blind: !S.overview };
  const box = $('[data-pa-view]');
  if (box) box.scrollTop = 0; // a new view starts at its top: only the view scrolls, never the window or page
  // a choice ends with its view: any pick when another view is chosen, and always one made among
  // given photos (an album's, to take some out), whose tiles are not on any other view
  if (S.pick && (!['timeline', 'folders'].includes(view) || S.pick.items)) {
    S.pick = null;
    drawPickBar();
  }
  if (then) return then();
  const ov = S.overview;
  const libraryView = ['timeline', 'onthisday', 'places', 'things', 'map'].includes(view);
  if (libraryView && ov && !ov.photos) {
    // nothing read yet: the switch stays (Folders says what Kib is still reading), and an
    // administrator is one step from choosing folders
    const box = viewEl();
    box.innerHTML = html`${view === 'timeline' ? switchHtml('timeline') : ''}${emptyHtml(
      emptyText(ov),
      ov.is_admin
        ? html`<button type="button" class="btn-pill-toggle is-primary empty-state-action" data-pa-add-folders>${t('phs.folder_add', 'Add a folder…')}</button>`
        : ''
    )}`;
    bindSwitch(box);
    box
      .querySelector('[data-pa-add-folders]')
      ?.addEventListener('click', () => showSettings({ tab: 'household', section: 'folders' }));
    return;
  }
  const draw = {
    timeline: () => renderTimeline(timelineCtx),
    onthisday: showOnThisDay,
    places: () => showSmart('places'),
    things: () => showSmart('things'),
    map: showMap,
    same: () => import('./look-alike.js').then((m) => m.renderLookAlike(ctx)),
    people: () => renderPeople(ctx),
    shared: () => renderShared(ctx),
    // the folder kept in the settings may be gone or no longer allowed: then the top, quietly
    folders: () => renderFolders(foldersCtx, S.folder, { quiet: Boolean(S.folder) && S.folder === S.prefs?.folder }),
  };
  return /** @type {Record<string, () => any>} */ (draw)[view]?.();
}

/** Opens Photos (from the dock, or File Explorer's sidebar). `view` picks the first view. */
export async function openPhotos(
  /** @type {{view?: string, folder?: string, settings?: string, section?: string}} */ opts = {}
) {
  const win = ensureWindow();
  const asked = known(opts.view) ? /** @type {string} */ (opts.view) : opts.folder ? 'folders' : S.view;
  const fresh = !S.started && !opts.view && !opts.folder; // the first open goes by "Start with"
  markNav(known(asked) ? asked : 'timeline'); // focus lands on it as the window opens
  const dm = /** @type {any} */ (window).DockManager;
  if (dm) {
    if (!dm.windows?.[DOCK_ID]) dm.register(DOCK_ID, win, '#i-camera', t('photos.title', 'Photos'));
    dm.restore(DOCK_ID);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  KibotoEventBus.emit('window:open', { id: WIN_ID });
  S.albums = null;
  const my = turn();
  const open = ++S.opens;
  ctx.faces = null; // the overview read now is the newer word on face recognition
  try {
    S.overview = await photosApi.overview();
  } catch (err) {
    S.overview = null;
    if (isCurrent(my)) viewEl().innerHTML = note(errorText(err), 'alert');
    return win;
  }
  if (open !== S.opens) return win; // Photos was opened again meanwhile: that call draws
  if (!isCurrent(my)) {
    // a view was picked while the overview loaded: it stays, drawn again now with what the person
    // may do (it drew without it: kids saw rename buttons, guests "New album", no empty-library note)
    const d = S.drawn;
    if (d?.blind) await setView(d.view, d.then);
    return win;
  }
  if (opts.folder) S.folder = opts.folder;
  else if (!S.started) S.folder = S.overview?.prefs?.folder || ''; // where this person left Folders, on any device
  applyPrefs(S.overview?.prefs || null, false);
  S.started = true;
  const first = fresh && S.prefs?.start === 'folders' ? 'folders' : asked;
  const gone = hiddenViews(S.prefs);
  await setView(known(first) && !gone.includes(first) ? first : 'timeline');
  if (opts.settings) await showSettings({ tab: opts.settings, section: opts.section });
  return win;
}
