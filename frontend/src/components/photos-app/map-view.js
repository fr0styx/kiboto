// Map (the board PhotosMap): where the person's photos were taken, drawn on this NAS. The land is
// Natural Earth's 1:50m outline (public domain, frontend/public/map/), fetched from Kiboto itself
// only when Map opens: no map service is ever asked. Places are photo pins (the newest small
// picture the index has, a count and a name); places close together on screen join into one pin
// and split as the map zooms in. The map pans (drag, arrow keys) and zooms (wheel, + and −);
// places off the screen show as a pill at its edge. On the right, the places as a list (most
// photos or A to Z, a search, grouped by country from the offline place names); the place picked
// is lit on both sides and its photos show in a strip under the map with "Show all". From a folder
// in Folders, the same map shows only that folder's photos (and those of the folders below it),
// read with the same rights, with a way back to the folder.
import { formatDate, formatNumber } from '../../format.js';
import { html } from '../../html.js';
import { getLanguage, t } from '../../i18n.js';
import { coverUrl, errorText, photosApi, thumbUrl } from './api.js';
import { folderMapNone, folderMapTitle } from './folder-map-words.js';
import { emptyHtml, flatten, openPhoto } from './grid.js';
import { label } from './nav.js';

export const OUTLINE_URL = '/map/land-50m.json';
const WORLD = 25600; // the map's own units across the whole world (Web Mercator, 0 … WORLD)
const MAX_LAT = 85;
const JOIN_PX = 60; // pins closer than this on screen join into one
const MAX_ZOOM = 512; // times the whole world's width
const STRIP = 8; // photos in the strip under the map
const photos = (/** @type {number} */ n) => t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n });
const placesText = (/** @type {number} */ n) =>
  t('phmap.n_places', '{n, plural, one {# place} other {# places}}', { n });

/** [x, y] in the map's units for a longitude and latitude (Web Mercator). */
export function project(/** @type {number} */ lon, /** @type {number} */ lat) {
  const phi = (Math.max(-MAX_LAT, Math.min(MAX_LAT, lat)) * Math.PI) / 180;
  const x = ((lon + 180) / 360) * WORLD;
  const y = ((1 - Math.log(Math.tan(Math.PI / 4 + phi / 2)) / Math.PI) / 2) * WORLD;
  return [x, y];
}

/** The outline file ({rings: [[lon0, lat0, dlon, dlat, …] in hundredths of a degree]}) as an SVG path. */
export function outlinePath(/** @type {any} */ data) {
  const parts = [];
  for (const ring of data?.rings || []) {
    if (!Array.isArray(ring) || ring.length < 6) continue;
    let lon = 0;
    let lat = 0;
    const pts = [];
    for (let i = 0; i + 1 < ring.length; i += 2) {
      lon += ring[i];
      lat += ring[i + 1];
      const [x, y] = project(lon / 100, lat / 100);
      pts.push(`${Math.round(x * 10) / 10} ${Math.round(y * 10) / 10}`);
    }
    parts.push(`M${pts.join('L')}Z`);
  }
  return parts.join('');
}

/** @type {Promise<string>|null} */ let outlineP = null;

/** The land's path, fetched once per page from Kiboto itself (an empty sea when it can't be read). */
export function loadOutline(fetcher = globalThis.fetch) {
  if (!outlineP)
    outlineP = Promise.resolve()
      .then(() => fetcher(OUTLINE_URL, { credentials: 'same-origin' }))
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status)); // asked again next time, as when offline
        return r.json();
      })
      .then((data) => outlinePath(data))
      .catch(() => {
        outlineP = null; // asked again next time
        return '';
      });
  return outlineP;
}

/** The lines of latitude and longitude every 15 degrees. */
function graticule() {
  const d = [];
  for (let lon = -180; lon <= 180; lon += 15) {
    const [x] = project(lon, 0);
    d.push(`M${Math.round(x)} 0V${WORLD}`);
  }
  for (let lat = -75; lat <= 75; lat += 15) {
    const [, y] = project(0, lat);
    d.push(`M0 ${Math.round(y)}H${WORLD}`);
  }
  return d.join('');
}

/**
 * Joins places closer than JOIN_PX on screen into pins, the place with the most photos first.
 * @param {any[]} points with x, y in screen pixels @returns {{key: string, x: number, y: number, count: number, members: any[]}[]}
 */
export function joinPins(points, px = JOIN_PX) {
  /** @type {{key: string, x: number, y: number, count: number, members: any[]}[]} */
  const pins = [];
  for (const p of [...points].sort((a, b) => b.count - a.count || String(a.key).localeCompare(String(b.key)))) {
    const near = pins.find((c) => Math.hypot(c.x - p.x, c.y - p.y) < px);
    if (near) {
      near.members.push(p);
      near.count += p.count;
    } else pins.push({ key: '', x: p.x, y: p.y, count: p.count, members: [p] });
  }
  for (const c of pins)
    c.key = c.members
      .map((m) => m.key)
      .sort()
      .join(',');
  return pins;
}

/** A pin's name: its place, or for joined places their country when they share one. */
export function pinName(/** @type {{members: any[]}} */ pin) {
  const first = pin.members[0];
  const here = first.place || t('photos.map_here', 'Here');
  if (pin.members.length === 1) return here;
  const countries = new Set(pin.members.map((m) => m.country || ''));
  return countries.size === 1 && first.country ? first.country : here;
}

/** "Jun 2024" for "2024-06". */
export function monthText(/** @type {string} */ ym) {
  const [y, m] = String(ym || '')
    .split('-')
    .map(Number);
  if (!y || !m) return '';
  return formatDate(new Date(Date.UTC(y, m - 1, 15)), { month: 'short', year: 'numeric', timeZone: 'UTC' }, '');
}

/** A place's months in the list: one or two as they are, more as the first to the last. */
export function monthsText(/** @type {any} */ p) {
  const months = p.months || [];
  if (months.length <= 2) return months.map(monthText).join(', ');
  return t('actlog.range', '{from} – {to}', {
    from: monthText(p.first || months[months.length - 1]),
    to: monthText(months[0]),
  });
}

/**
 * The places list: by country (the offline place names), most photos or A to Z; a search keeps
 * the places or countries that hold its words. No country at all: one flat list.
 * @returns {{country: string, total: number, points: any[]}[]}
 */
export function groupPlaces(/** @type {any[]} */ points, sort = 'most', q = '') {
  const want = q.trim().toLocaleLowerCase();
  const name = (/** @type {any} */ p) => p.place || t('photos.map_here', 'Here');
  const hit = (/** @type {any} */ p) => !want || `${name(p)} ${p.country || ''}`.toLocaleLowerCase().includes(want);
  const az = (/** @type {string} */ a, /** @type {string} */ b) =>
    a.localeCompare(b, undefined, { sensitivity: 'base' });
  /** @type {Map<string, any[]>} */ const by = new Map();
  const flat = !points.some((p) => p.country);
  for (const p of points.filter(hit)) {
    const k = flat ? '' : p.country || '';
    by.set(k, [...(by.get(k) || []), p]);
  }
  const groups = [...by].map(([country, list]) => ({
    country,
    total: list.reduce((n, p) => n + p.count, 0),
    points: list.sort(
      sort === 'az' ? (a, b) => az(name(a), name(b)) : (a, b) => b.count - a.count || az(name(a), name(b))
    ),
  }));
  const last = (/** @type {any} */ g) => (g.country ? 0 : 1); // "Other places" at the end
  return groups.sort(
    (a, b) =>
      last(a) - last(b) || (sort === 'az' ? az(a.country, b.country) : b.total - a.total || az(a.country, b.country))
  );
}

/**
 * What a map is limited to: a folder of the Folders view, its name, and the ways back to the folder
 * and to this map (from a place's photos). None: the whole library.
 * @typedef {{folder?: string, name?: string, back?: () => any, again?: () => any}} MapScope
 */

/** A fresh view state: zoom, centre, choice, list order and search. */
const freshKeep = () => ({ /** @type {any} */ view: null, /** @type {string[]} */ picked: [], sort: 'most', q: '' });

/** The view kept while the person looks at a place's photos and comes back (zoom, centre, choice). */
const KEEP = freshKeep();
/** The same for a map of one folder, kept apart (another folder starts afresh). */
const FOLDER_KEEP = { folder: '', ...freshKeep() };

/** The view state of a map: the library's, or the folder's (made fresh for another folder). */
function keepFor(/** @type {MapScope} */ scope) {
  if (!scope.folder) return KEEP;
  if (FOLDER_KEEP.folder !== scope.folder) Object.assign(FOLDER_KEEP, { folder: scope.folder, ...freshKeep() });
  return FOLDER_KEEP;
}

/** The title line: Map (with Back and the folder's name when it is a map of one folder). */
function headHtml(/** @type {MapScope} */ scope) {
  if (!scope.folder) return html`${label('map')}`;
  return html`${folderMapTitle(scope.name || scope.folder)}`;
}

/** Back to the folder, for a map of one folder. */
function backHtml(/** @type {MapScope} */ scope) {
  return scope.folder
    ? html`<button type="button" class="btn-pill-toggle is-ghost is-small" data-map-back>${t('photos.back', 'Back')}</button>`
    : '';
}

/** The page's markup: toolbar, the map with its controls, the strip, the list. */
function pageHtml(/** @type {any} */ res, /** @type {MapScope} */ scope = {}) {
  const pts = res.points || [];
  const total = pts.reduce((n, /** @type {any} */ p) => n + p.count, 0);
  const KEEP = keepFor(scope);
  return html`<div class="pa-head pa-map-head">
      ${backHtml(scope)}
      <h2 class="pa-title">${headHtml(scope)} <span class="pa-al-sum">${t('phmap.sum', '{photos} in {places}', { photos: photos(total), places: placesText(pts.length) })}</span></h2>
      <span class="pa-map-promise"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-shield" /></svg><span>${t('phmap.promise', 'Drawn on this Kiboto: no map service is asked')}</span></span>
      <button type="button" class="pa-icon-btn" data-map-gear data-i18n-title="phs.title" data-i18n-aria-label="phs.title" title="${t('phs.title', 'Photo settings')}" aria-label="${t('phs.title', 'Photo settings')}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-settings" /></svg></button>
    </div>
    <div class="pa-map-page" data-pa-map>
      <div class="pa-map-left">
        <div class="pa-map-box" data-map-box tabindex="0" role="application" aria-roledescription="${t('photos.nav_map', 'Map')}"
          data-i18n-aria-label="phmap.keys" aria-label="${t('phmap.keys', 'Map of your places. Arrow keys move it; plus and minus zoom.')}">
          <svg class="pa-map-svg" aria-hidden="true" focusable="false"><g data-map-g><path class="pa-map-grid" vector-effect="non-scaling-stroke" d="${graticule()}"/><path class="pa-map-land" data-map-land vector-effect="non-scaling-stroke" d=""/></g></svg>
          <div class="pa-map-pins" data-map-pins></div>
          <div class="pa-map-edges" data-map-edges></div>
          <div class="pa-map-zoom">
            <button type="button" class="pa-map-zbtn" data-map-zoom="in" data-i18n-title="phmap.zoom_in" title="${t('phmap.zoom_in', 'Zoom in')}" data-i18n-aria-label="phmap.zoom_in" aria-label="${t('phmap.zoom_in', 'Zoom in')}">+</button>
            <button type="button" class="pa-map-zbtn" data-map-zoom="out" data-i18n-title="preview.zoom_out" title="${t('preview.zoom_out', 'Zoom out')}" data-i18n-aria-label="preview.zoom_out" aria-label="${t('preview.zoom_out', 'Zoom out')}">−</button>
          </div>
          <p class="pa-map-hint">${t('phmap.join_note', 'Close places join into one; zoom in to split them')}</p>
          <button type="button" class="pa-map-all" data-map-all>${t('phmap.show_all', 'Show all places')}</button>
        </div>
        <div class="pa-map-strip" data-map-strip></div>
      </div>
      <aside class="pa-map-list" aria-labelledby="pa-map-list-h">
        <div class="pa-map-list-head">
          <h3 class="pa-map-list-h" id="pa-map-list-h">${label('places')}</h3>
          <div class="pa-seg" role="group" data-i18n-aria-label="vsec.sort_label" aria-label="${t('vsec.sort_label', 'Sort')}">
            <button type="button" class="pa-seg-btn" data-map-sort="most" aria-pressed="${String(KEEP.sort !== 'az')}">${t('phmap.most', 'Most photos')}</button>
            <button type="button" class="pa-seg-btn" data-map-sort="az" aria-pressed="${String(KEEP.sort === 'az')}">${t('phal.sort_name', 'A to Z')}</button>
          </div>
        </div>
        <input type="search" class="pa-input pa-map-find" data-map-find maxlength="80" value="${KEEP.q}"
          placeholder="${t('phmap.find', 'Find a place')}" data-i18n-aria-label="phmap.find" aria-label="${t('phmap.find', 'Find a place')}" />
        <div class="pa-map-rows" data-map-rows></div>
      </aside>
    </div>`;
}

/** The list's rows, by country. */
export function rowsHtml(/** @type {any[]} */ points, /** @type {Set<string>} */ lit, sort = 'most', q = '') {
  const groups = groupPlaces(points, sort, q);
  if (!groups.length) return html`<p class="pa-note">${t('phmap.none_found', 'No place has these words.')}</p>`;
  const flat = groups.length === 1 && !groups[0].country;
  return html`${groups.map(
    (g) => html`<section class="pa-map-group">
      ${flat ? '' : html`<h4 class="pa-map-country">${g.country || t('phmap.other', 'Other places')}</h4>`}
      <ul class="pa-map-ul" role="list">${g.points.map(
        (
          p
        ) => html`<li><button type="button" class="pa-map-row${lit.has(p.key) ? ' is-lit' : ''}" data-map-row="${p.key}" aria-pressed="${String(lit.has(p.key))}">
          ${
            p.cover?.thumb
              ? html`<img class="pa-map-thumb" src="${coverUrl(p.cover.file_id, p.cover.edge)}" alt="" loading="lazy" />`
              : html`<span class="pa-map-thumb is-plain" aria-hidden="true"></span>`
          }
          <span class="pa-map-row-text"><span class="pa-map-row-name">${p.place || t('photos.map_here', 'Here')}</span><span class="pa-map-row-when">${monthsText(p)}</span></span>
          <span class="pa-map-row-n" aria-label="${photos(p.count)}">${formatNumber(p.count)}</span>
        </button></li>`
      )}</ul>
    </section>`
  )}`;
}

/** A pin: its newest picture, the count, and a name under it when there is room. */
function pinHtml(/** @type {any} */ pin, /** @type {boolean} */ lit, /** @type {boolean} */ named) {
  const first = pin.members[0];
  const name = pinName(pin);
  // the words a screen reader says start with what the pin shows: its name, then its count
  const what =
    pin.members.length > 1
      ? `${name} · ${photos(pin.count)} · ${placesText(pin.members.length)}`
      : `${name} · ${photos(pin.count)}`;
  return html`<button type="button" class="pa-pin${lit ? ' is-lit' : ''}" data-pin="${pin.key}" aria-pressed="${String(lit)}" aria-label="${what}" title="${what}">
    ${
      first.cover?.thumb
        ? html`<img class="pa-pin-pic" src="${coverUrl(first.cover.file_id, first.cover.edge)}" alt="" />`
        : html`<span class="pa-pin-pic is-plain" aria-hidden="true"></span>`
    }
    ${named ? html`<span class="pa-pin-name" aria-hidden="true">${name}</span>` : ''}
    <span class="pa-pin-n" aria-hidden="true">${formatNumber(pin.count)}</span>
  </button>`;
}

/**
 * The view's numbers: the scale s (pixels per map unit) and the centre cx, cy (map units) that show
 * all points in a box of w × h pixels, with a margin; a single place is shown at a city's zoom.
 */
export function fitView(/** @type {any[]} */ points, /** @type {number} */ w, /** @type {number} */ h) {
  const xy = points.map((p) => project(p.lon, p.lat));
  const xs = xy.map((p) => p[0]);
  const ys = xy.map((p) => p[1]);
  const minS = w / WORLD;
  if (!xy.length) return { s: minS, cx: WORLD / 2, cy: WORLD / 2 };
  const spanX = Math.max(Math.max(...xs) - Math.min(...xs), WORLD / 400);
  const spanY = Math.max(Math.max(...ys) - Math.min(...ys), WORLD / 400);
  const s = clampScale(Math.min((w * 0.7) / spanX, (h * 0.62) / spanY), w);
  return { s, cx: (Math.max(...xs) + Math.min(...xs)) / 2, cy: (Math.max(...ys) + Math.min(...ys)) / 2 };
}

/** Puts a pin or an edge pill at x, y pixels of the map (a number that is not one leaves that side be). */
function place(/** @type {HTMLElement} */ el, /** @type {number} */ x, /** @type {number} */ y) {
  if (Number.isFinite(x)) el.style.setProperty('left', `${Math.round(x * 10) / 10}px`);
  if (Number.isFinite(y)) el.style.setProperty('top', `${Math.round(y * 10) / 10}px`);
}

const clampScale = (/** @type {number} */ s, /** @type {number} */ w) =>
  Math.max(w / WORLD, Math.min(s, (w / WORLD) * MAX_ZOOM));

/**
 * Draws Map into ctx.main: the outline and the points load together. Resolves with the points.
 * @param {any} ctx
 * @param {number} [turn] the turn photos-app took before loading this module (0: take one now)
 */
export async function renderMap(ctx, turn = 0, /** @type {MapScope} */ scope = {}) {
  const my = turn || ctx.turn();
  const box = /** @type {HTMLElement} */ (ctx.main);
  box.innerHTML = String(html`<p class="pa-note" role="status">${t('photos.loading', 'Reading…')}</p>`);
  let res;
  let land;
  try {
    [res, land] = await Promise.all([photosApi.map(scope.folder || ''), loadOutline()]);
  } catch (err) {
    if (ctx.isCurrent(my)) box.innerHTML = String(html`<p class="pa-note" role="alert">${errorText(err)}</p>`);
    return null;
  }
  if (!ctx.isCurrent(my)) return null;
  const points = res?.points || [];
  if (!points.length) {
    const none = scope.folder ? folderMapNone() : t('photos.map_none', 'No photos with a location yet.');
    box.innerHTML =
      String(html`<div class="pa-head">${backHtml(scope)}<h2 class="pa-title">${headHtml(scope)}</h2></div>
      ${emptyHtml(none)}
      <p class="pa-note">${t('photos.map_note', 'The map is drawn on this Kiboto; no map service is asked.')}</p>`);
    if (scope?.name) ctx.syncPhoneHeader?.(scope.name);
    box.querySelector('[data-map-back]')?.addEventListener('click', () => scope.back?.());
    return points;
  }
  box.innerHTML = String(pageHtml(res, scope));
  /** @type {SVGPathElement} */ (box.querySelector('[data-map-land]')).setAttribute('d', land);
  startMap(ctx, box, points, my, scope);
  return points;
}

/** The map's moving parts: view, pins, edges, list, strip. */
function startMap(
  /** @type {any} */ ctx,
  /** @type {HTMLElement} */ box,
  /** @type {any[]} */ points,
  /** @type {number} */ my,
  /** @type {MapScope} */ scope = {}
) {
  const KEEP = keepFor(scope);
  const mapBox = /** @type {HTMLElement} */ (box.querySelector('[data-map-box]'));
  const g = /** @type {SVGGElement} */ (box.querySelector('[data-map-g]'));
  const pinsEl = /** @type {HTMLElement} */ (box.querySelector('[data-map-pins]'));
  const edges = /** @type {HTMLElement} */ (box.querySelector('[data-map-edges]'));
  const rows = /** @type {HTMLElement} */ (box.querySelector('[data-map-rows]'));
  const strip = /** @type {HTMLElement} */ (box.querySelector('[data-map-strip]'));
  const live = () => ctx.isCurrent(my) && box.isConnected;
  const keys = new Set(points.map((p) => p.key));
  /** @type {Set<string>} */ let lit = new Set(KEEP.picked.filter((k) => keys.has(k)));
  const size = () => ({ w: mapBox.clientWidth || 640, h: mapBox.clientHeight || 420 });
  let view = KEEP.view || fitView(points, size().w, size().h);
  /** @type {ReturnType<typeof joinPins>} */ let pins = [];
  let frame = 0;

  const screen = (/** @type {any} */ p) => {
    const { w, h } = size();
    const [x, y] = project(p.lon, p.lat);
    return { ...p, x: (x - view.cx) * view.s + w / 2, y: (y - view.cy) * view.s + h / 2 };
  };
  const draw = () => {
    frame = 0;
    if (!live()) return;
    const { w, h } = size();
    view.s = clampScale(view.s, w);
    g.setAttribute('transform', `translate(${w / 2 - view.cx * view.s} ${h / 2 - view.cy * view.s}) scale(${view.s})`);
    const onScreen = points.map(screen);
    const inside = onScreen.filter((p) => p.x >= -20 && p.x <= w + 20 && p.y >= -20 && p.y <= h + 20);
    pins = joinPins(inside);
    const named = /** @type {{x: number, y: number}[]} */ ([]);
    const focus = /** @type {HTMLElement|null} */ (document.activeElement)?.dataset?.pin || '';
    pinsEl.innerHTML = String(
      html`${pins.map((pin) => {
        const room = !named.some((n) => Math.abs(n.x - pin.x) < 84 && Math.abs(n.y - pin.y) < 34);
        if (room) named.push(pin);
        const out = pinHtml(
          pin,
          pin.members.some((m) => lit.has(m.key)),
          room
        );
        return html`<div class="pa-pin-at">${out}</div>`;
      })}`
    );
    [...pinsEl.children].forEach((el, i) => place(/** @type {HTMLElement} */ (el), pins[i].x, pins[i].y));
    if (focus) /** @type {HTMLElement|null} */ (pinsEl.querySelector(`[data-pin="${focus}"]`))?.focus();
    edges.innerHTML = String(
      edgesHtml(
        onScreen.filter((p) => !inside.includes(p)),
        w,
        h
      )
    );
    edges.querySelectorAll('[data-at]').forEach((el) => {
      const [x, y] = String(/** @type {HTMLElement} */ (el).dataset.at).split(',').map(Number);
      place(/** @type {HTMLElement} */ (el), x, y);
    });
    KEEP.view = { ...view };
  };
  const later = () => {
    if (!frame) frame = requestAnimationFrame(draw);
  };
  const zoomBy = (/** @type {number} */ f, at = { x: size().w / 2, y: size().h / 2 }) => {
    const { w, h } = size();
    const s = clampScale(view.s * f, w);
    // the point under `at` stays where it is
    const mx = view.cx + (at.x - w / 2) / view.s;
    const my2 = view.cy + (at.y - h / 2) / view.s;
    view = { s, cx: mx - (at.x - w / 2) / s, cy: my2 - (at.y - h / 2) / s };
    later();
  };
  const moveBy = (/** @type {number} */ dx, /** @type {number} */ dy) => {
    view = { ...view, cx: view.cx - dx / view.s, cy: Math.max(0, Math.min(WORLD, view.cy - dy / view.s)) };
    later();
  };
  const showRows = () => {
    rows.innerHTML = String(rowsHtml(points, lit, KEEP.sort, KEEP.q));
  };
  const pick = (/** @type {string[]} */ chosen, centre = false) => {
    lit = new Set(chosen);
    KEEP.picked = chosen;
    if (centre) {
      const at = points.filter((p) => lit.has(p.key)).map(screen);
      const { w, h } = size();
      if (at.length) moveBy(w / 2 - at[0].x, h / 2 - at[0].y);
    }
    showRows();
    later();
    stripFor(
      ctx,
      strip,
      points.filter((p) => lit.has(p.key)),
      live,
      scope
    );
  };

  mapBox.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    const pin = /** @type {HTMLElement|null} */ (el.closest('[data-pin]'));
    if (pin) return pick(String(pin.dataset.pin).split(','));
    const edge = /** @type {HTMLElement|null} */ (el.closest('[data-map-edge]'));
    if (edge) return pick([edge.dataset.mapEdge || ''], true);
    const z = /** @type {HTMLElement|null} */ (el.closest('[data-map-zoom]'));
    if (z) return zoomBy(z.dataset.mapZoom === 'in' ? 2 : 0.5);
    if (el.closest('[data-map-all]')) {
      view = fitView(points, size().w, size().h);
      return later();
    }
    return null;
  });
  mapBox.addEventListener('keydown', (e) => {
    if (e.target !== mapBox) return;
    const step = 80;
    const moves = /** @type {Record<string, () => void>} */ ({
      ArrowLeft: () => moveBy(step, 0),
      ArrowRight: () => moveBy(-step, 0),
      ArrowUp: () => moveBy(0, step),
      ArrowDown: () => moveBy(0, -step),
      '+': () => zoomBy(2),
      '=': () => zoomBy(2),
      '-': () => zoomBy(0.5),
    });
    if (!moves[e.key]) return;
    e.preventDefault();
    moves[e.key]();
  });
  mapBox.addEventListener(
    'wheel',
    (e) => {
      e.preventDefault();
      const r = mapBox.getBoundingClientRect();
      zoomBy(e.deltaY < 0 ? 1.25 : 0.8, { x: e.clientX - r.left, y: e.clientY - r.top });
    },
    { passive: false }
  );
  /** @type {{x: number, y: number, id: number}|null} */ let drag = null;
  let dragMoveRaf = 0;
  let pendingDx = 0;
  let pendingDy = 0;
  const flushDragMove = () => {
    dragMoveRaf = 0;
    if (!pendingDx && !pendingDy) return;
    const dx = pendingDx;
    const dy = pendingDy;
    pendingDx = 0;
    pendingDy = 0;
    if (live()) moveBy(dx, dy);
  };
  const stop = () => {
    if (dragMoveRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(dragMoveRaf);
      dragMoveRaf = 0;
    }
    if (pendingDx || pendingDy) flushDragMove();
    if (drag) {
      try {
        mapBox.releasePointerCapture?.(drag.id);
      } catch (_) {}
    }
    window.removeEventListener('blur', stop);
    drag = null;
    mapBox.classList.remove('is-dragging');
  };
  mapBox.addEventListener('pointerdown', (e) => {
    if (/** @type {HTMLElement} */ (e.target).closest('button, input')) return;
    drag = { x: e.clientX, y: e.clientY, id: e.pointerId };
    pendingDx = 0;
    pendingDy = 0;
    try {
      mapBox.setPointerCapture?.(e.pointerId);
    } catch (_) {}
    window.addEventListener('blur', stop);
    mapBox.classList.add('is-dragging');
  });
  mapBox.addEventListener('pointermove', (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    pendingDx += e.clientX - drag.x;
    pendingDy += e.clientY - drag.y;
    drag.x = e.clientX;
    drag.y = e.clientY;
    if (dragMoveRaf) return;
    if (typeof requestAnimationFrame === 'function') dragMoveRaf = requestAnimationFrame(flushDragMove);
    else flushDragMove();
  });
  mapBox.addEventListener('pointerup', stop);
  mapBox.addEventListener('pointercancel', stop);
  mapBox.addEventListener('lostpointercapture', stop);
  rows.addEventListener('click', (e) => {
    const row = /** @type {HTMLElement|null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-map-row]'));
    if (row) pick([row.dataset.mapRow || ''], true);
  });
  box.querySelectorAll('[data-map-sort]').forEach((b) =>
    b.addEventListener('click', () => {
      KEEP.sort = /** @type {HTMLElement} */ (b).dataset.mapSort || 'most';
      box.querySelectorAll('[data-map-sort]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      showRows();
    })
  );
  box.querySelector('[data-map-find]')?.addEventListener('input', (e) => {
    KEEP.q = /** @type {HTMLInputElement} */ (e.target).value;
    showRows();
  });
  box.querySelector('[data-map-gear]')?.addEventListener('click', () => ctx.openSettings?.({ section: 'map' }));
  if (scope?.name) ctx.syncPhoneHeader?.(scope.name);
  box.querySelector('[data-map-back]')?.addEventListener('click', () => scope.back?.());
  if (typeof ResizeObserver === 'function') {
    let lastW = mapBox.clientWidth || 0;
    let lastH = mapBox.clientHeight || 0;
    const ro = new ResizeObserver(() => {
      if (!live()) {
        ro.disconnect();
        if (frame && typeof cancelAnimationFrame === 'function') {
          cancelAnimationFrame(frame);
          frame = 0;
        }
        return;
      }
      const w = mapBox.clientWidth || 0;
      const h = mapBox.clientHeight || 0;
      if (w === lastW && h === lastH) return;
      lastW = w;
      lastH = h;
      later();
    });
    ro.observe(mapBox);
  }
  draw();
  // the first time: the pin with the most photos is picked, as on the board, so its photos show
  if (!lit.size && pins.length) lit = new Set(pins[0].members.map((m) => m.key));
  pick([...lit]);
}

/** Pills at the map's edges for places off the screen: on each side, the one with the most photos. */
export function edgesHtml(/** @type {any[]} */ off, /** @type {number} */ w, /** @type {number} */ h) {
  /** @type {Record<string, any>} */ const side = {};
  for (const p of off) {
    const s = p.x < 0 ? 'left' : p.x > w ? 'right' : p.y < 0 ? 'top' : 'bottom';
    if (!side[s] || p.count > side[s].count) side[s] = p;
  }
  const arrow = /** @type {Record<string, string>} */ ({ left: '‹', right: '›', top: '↑', bottom: '↓' });
  return html`${Object.entries(side).map(([s, p]) => {
    // where along its edge (the other side of the pill is the edge itself, in the style sheet)
    const at =
      s === 'left' || s === 'right'
        ? `NaN,${Math.round(Math.max(36, Math.min(h - 36, p.y)))}`
        : `${Math.round(Math.max(80, Math.min(w - 80, p.x)))},NaN`;
    const name = p.place || t('photos.map_here', 'Here');
    return html`<button type="button" class="pa-map-edge is-${s}" data-at="${at}" data-map-edge="${p.key}"
      aria-label="${name} · ${photos(p.count)}"><span aria-hidden="true">${arrow[s]}</span> ${name} · ${formatNumber(p.count)}</button>`;
  })}`;
}

/** The strip under the map: the place picked, its months, and its first photos with Show all. */
async function stripFor(
  /** @type {any} */ ctx,
  /** @type {HTMLElement} */ strip,
  /** @type {any[]} */ chosen,
  /** @type {() => boolean} */ live,
  /** @type {MapScope} */ scope = {}
) {
  if (!chosen.length) {
    strip.innerHTML = '';
    return null;
  }
  const keys = chosen.map((p) => p.key).join(',');
  strip.dataset.keys = keys;
  const total = chosen.reduce((n, p) => n + p.count, 0);
  const names = chosen.map((p) => p.place || t('photos.map_here', 'Here'));
  const title = pinName({ members: [...chosen].sort((a, b) => b.count - a.count) });
  const months = chosen.flatMap((p) => p.months || []).sort();
  const firsts = chosen
    .map((p) => p.first || '')
    .filter(Boolean)
    .sort();
  const span = months.length
    ? t('fmdet.range', '{from} to {to}', {
        from: monthText(firsts[0] || months[0]),
        to: monthText(months[months.length - 1]),
      })
    : '';
  const list = new Intl.ListFormat(getLanguage(), { type: 'conjunction' }).format(names.slice(0, 3));
  const line = [chosen.length > 1 ? list : '', photos(total), span].filter(Boolean).join(' · ');
  const folder = scope.folder || '';
  const showAll = () =>
    ctx.showList(title, (/** @type {number} */ o) => photosApi.album('cell', keys, o, folder), {
      back: folder ? () => scope.again?.() : 'map',
    });
  strip.innerHTML = String(html`<div class="pa-map-strip-head">
      <h3 class="pa-map-strip-h">${title}</h3><span class="pa-map-strip-line">${line}</span>
      <button type="button" class="btn-pill-toggle is-small pa-map-strip-all" data-map-show-all>${t('phmap.show_n', 'Show all {n}', { n: formatNumber(total) })}</button>
    </div><div class="pa-map-photos" data-map-photos></div>`);
  strip.querySelector('[data-map-show-all]')?.addEventListener('click', showAll);
  let res;
  try {
    res = await photosApi.album('cell', keys, 0, folder);
  } catch {
    return null; // the strip stays without photos; Show all still opens them
  }
  if (!live() || strip.dataset.keys !== keys) return null;
  const items = flatten(res?.days || []).slice(0, STRIP);
  const host = /** @type {HTMLElement} */ (strip.querySelector('[data-map-photos]'));
  host.innerHTML = String(
    html`${items.map((p, i) => {
      const src = thumbUrl(p);
      const { width = 0, height = 0 } = /** @type {any} */ (p);
      const ratio = width && height ? Math.max(0.5, Math.min(2, width / height)) : 1.4;
      return html`<button type="button" class="pa-map-ph" data-i="${i}" data-ratio="${Math.round(ratio * 100) / 100}" aria-label="${p.name}">${src ? html`<img src="${src}" alt="" loading="lazy" />` : ''}</button>`;
    })}`
  );
  // each photo in its own shape, the row filled (a width share as wide as the photo is)
  host.querySelectorAll('[data-ratio]').forEach((el) => {
    const r = String(/** @type {HTMLElement} */ (el).dataset.ratio);
    /** @type {HTMLElement} */ (el).style.setProperty('flex-grow', r);
    /** @type {HTMLElement} */ (el).style.setProperty('aspect-ratio', r);
  });
  host.addEventListener('click', (e) => {
    const b = /** @type {HTMLElement|null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-i]'));
    if (b) openPhoto(items, Number(b.dataset.i));
  });
  return items;
}
