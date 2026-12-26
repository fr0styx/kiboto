// Photos: an app of its own (in the dock, and "Photos" in File Explorer's sidebar). It reads Kib's
// photo index, never a drive. The sidebar (nav.js) has search, the Library (the timeline: justified
// rows, Years · Months · Days, a date scrubber, a row of Memories on top: timeline.js, memories.js)
// and the Collections: Memories, People (off until an administrator turns it on), Places, Things,
// Map, Albums, Shared albums, Look-alikes, Folders (folders.js) and Favourites. On a phone they are
// tabs at the bottom: Library · Collections · Search. Photos can be selected to add to an album,
// mark, share, download or move to the bin (select.js). A photo opens in the picture viewer; one on
// a sleeping drive asks first.
import { html } from '../../html.js';
import { setStateHooks, peekPendingAppState, applyPendingAppState } from '../dock/app-state-registry.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { KibotoEventBus } from '../../event-bus.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import { pageBackByButton } from '../page-back.js';
import { PAGE, coverUrl, photosApi, errorText } from './api.js';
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
import { renderFolders } from './folders.js';
import { renderPeople } from './people.js';
import { albumCounts, renderAlbums } from './albums.js';
import { Z, current as currentTimeline, renderTimeline, stopTimeline } from './timeline.js';
import { renderFavourites, renderMemories, renderTiles, statusHtml } from './collections.js';
import { bindCards, dayPhotos, loadMemoriesRaw, memoriesFrom, monthsOf, rowHtml } from './memories.js';
import {
  ALIASES,
  COLLECTIONS,
  LIBRARY,
  PHONE_VIEWS,
  fitLayout,
  hiddenViews as hiddenFor,
  label as navLabel,
  navHtml,
  paintCounts,
  tabOf,
  tabsHtml,
} from './nav.js';
import { tvButtonHtml } from './later-words.js';
import {
  SEL,
  chooseClick,
  chooseDay,
  drawBar,
  playOnTv,
  selecting,
  startSelect,
  stopSelect,
  useHooks,
} from './select.js';
import { watchMoving } from './moving.js';
import '../../styles/photos-app-lazy.css';
import { signedUrl } from '../../signed-url.js';
/** @type {typeof import('../../app-swr.js') | null} */
let _swrMod = null;
const _swrPromise = import('../../app-swr.js')
  .then((m) => {
    _swrMod = m;
    return m;
  })
  .catch(() => null);
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('photos');
await _swrPromise;

let _memoriesStale = false;
const swrRead = (/** @type {string} */ key) => _swrMod?.readSwr?.(key) ?? null;
const swrWrite = (/** @type {string} */ key, /** @type {any} */ data) => {
  if (data !== undefined) _swrMod?.writeSwr?.(key, data);
};
const swrSame = (/** @type {any} */ a, /** @type {any} */ b) => (_swrMod?.isSwrSame ? _swrMod.isSwrSame(a, b) : false);

function memSig(/** @type {any[]|null} */ list) {
  return (list || []).map((m) => `${m.key}|${m.title}|${m.sub}|${m.cover}|${m.edge}|${m.count}`).join('\n');
}

function hydrateMemories(/** @type {any} */ cached, /** @type {any} */ monthsRes) {
  if (!cached) return null;
  if (Array.isArray(cached)) {
    return cached.map((m) =>
      typeof m?.load === 'function'
        ? m
        : { ...m, load: (/** @type {number} */ o) => photosApi.memoryPhotos(String(m.key || ''), o) }
    );
  }
  if (typeof cached === 'object') {
    return memoriesFrom(cached.otd ?? null, monthsOf(monthsRes), cached.more || []);
  }
  return null;
}

const WIN_ID = 'photos-window';
const DOCK_ID = 'photos';
/** The sidebar's views: the Library, then the Collections. */
export const VIEWS = [LIBRARY, ...COLLECTIONS];
const known = (/** @type {string|undefined} */ v) =>
  Boolean(v && (VIEWS.includes(v) || v in ALIASES || PHONE_VIEWS.includes(v)));
/** A view asked for by an older name (Timeline, On this day) is the one that took it in. */
const resolve = (/** @type {string} */ v) => ALIASES[v] || v;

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
  /** @type {Promise<any>|null} the places and things (one answer for their views and the counts) */
  albumsP: null,
  /** @type {Record<string, number|undefined>} the counts beside the collections */
  counts: {},
  /** @type {number|null} how many things Kib named (none: Things leaves the list) */
  things: null,
  /** @type {any[]|null} the memories over the Library (null: not read yet) */
  memories: null,
  /** @type {any[]|null} the timeline's months, as the Library read them */
  months: null,
  /** @type {any[]} the photos of the grid shown (not the timeline's), in their data-i order */
  items: [],
};

/** A new view starts drawing: anything still loading for an older one is dropped when it answers. */
export const turn = () => ++S.seq;
/** Whether the view that took turn `n` is still the one shown. */
export const isCurrent = (/** @type {number} */ n) => n === S.seq;

/** The window's markup: the sidebar on the left (tabs at the bottom on a phone), the view on the right. */
export function windowHtml() {
  const ctl = (
    /** @type {string} */ act,
    /** @type {string} */ cls,
    /** @type {string} */ key,
    /** @type {string} */ words
  ) =>
    html`<button type="button" class="win-btn ${cls}" data-paw="${act}" title="${t(key, words)}" aria-label="${t(key, words)}"></button>`;
  return html`<div id="${WIN_ID}" class="os-window pa-window" role="dialog" aria-labelledby="pa-title" data-phone-head="1">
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
      <nav class="pa-nav" data-i18n-aria-label="photos.title" aria-label="${t('photos.title', 'Photos')}">${navHtml()}</nav>
      <main class="pa-main" tabindex="-1">
        <div class="pa-pickbar" data-pa-pickbar hidden></div>
        <div class="pa-tools" data-pa-tools hidden></div>
        <div class="pa-stage" data-pa-stage>
          <div class="pa-view" data-pa-view></div>
          <div class="pa-mbar" data-pa-mbar aria-hidden="true" hidden></div>
          <div class="pa-scrub-host" data-pa-scrub hidden></div>
        </div>
        <div class="pa-selbar" data-pa-selbar role="toolbar" data-i18n-aria-label="phb.sel_bar" aria-label="${t('phb.sel_bar', 'Selected photos')}" hidden></div>
      </main>
    </div>
    ${tabsHtml()}
  </div>`;
}

const $ = (/** @type {string} */ sel) => /** @type {HTMLElement|null} */ (document.querySelector(`#${WIN_ID} ${sel}`));

/** @type {any} cast-slides.js once imported */
let _castMod = null;
/** @type {ResizeObserver | null} */
let _winResizeObserver = null;
/** @type {HTMLElement | null} */
let _winResizeTarget = null;
let _winResizeRaf = 0;
let _winLastW = 0;

function detachWindowResizeObserver() {
  if (_winResizeRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(_winResizeRaf);
  _winResizeRaf = 0;
  _winResizeObserver?.disconnect();
  _winResizeObserver = null;
  _winResizeTarget = null;
}

function attachWindowResizeObserver(/** @type {HTMLElement} */ w) {
  if (typeof ResizeObserver === 'undefined') return;
  if (_winResizeObserver && _winResizeTarget === w) return;
  if (_winResizeObserver) detachWindowResizeObserver();
  _winResizeTarget = w;
  _winLastW = w.clientWidth || 0;
  const apply = () => {
    _winResizeRaf = 0;
    if (!w.isConnected) {
      detachWindowResizeObserver();
      return;
    }
    if (!w.classList.contains('open')) return;
    const was = w.classList.contains('pa-is-tabs');
    fitLayout(w);
    if (was !== w.classList.contains('pa-is-tabs')) markNav(S.view);
  };
  _winResizeObserver = new ResizeObserver(() => {
    if (!w.isConnected) {
      detachWindowResizeObserver();
      return;
    }
    if (!w.classList.contains('open')) return;
    const cw = w.clientWidth || 0;
    if (cw === _winLastW) return;
    _winLastW = cw;
    if (_winResizeRaf) return;
    if (typeof requestAnimationFrame === 'function') _winResizeRaf = requestAnimationFrame(apply);
    else apply();
  });
  _winResizeObserver.observe(w);
}

function syncPhoneHeader(titleOverride = '') {
  if (!document.body.classList.contains('phone-shell')) return;
  const win = document.getElementById(WIN_ID);
  if (!win || !win.classList.contains('open')) return;
  const ps = /** @type {any} */ (globalThis).kibotoPhoneShell;
  if (!ps?.setHeader) return;
  const inSettings = Boolean(win.querySelector('[data-pa-settings]'));
  const hasDetailBack = Boolean(
    Array.from(win.querySelectorAll('[data-pa-back], [data-sa-back], [data-fa-back], [data-map-back]')).find(
      (el) => !el.closest('[hidden]') && !(/** @type {HTMLButtonElement} */ (el).disabled)
    )
  );
  const domTitle = hasDetailBack ? win.querySelector('.pa-title')?.textContent?.trim() || '' : '';
  const title = inSettings
    ? t('phs.title', 'Photo settings')
    : titleOverride || domTitle || (S.view !== LIBRARY ? navLabel(S.view) : t('photos.title', 'Photos'));
  const primaryAction =
    !inSettings && !S.pick
      ? {
          label: selecting() ? t('common.done', 'Done') : t('phb.select', 'Select'),
          onClick: () => (selecting() ? stopSelect() : startSelect()),
        }
      : null;
  ps.setHeader({
    pageId: WIN_ID,
    title,
    ...(inSettings || hasDetailBack ? { onBack: () => /** @type {any} */ (win).pageBack?.() } : {}),
    ...(primaryAction ? { primaryAction } : {}),
  });
}

function hide(/** @type {HTMLElement} */ win, /** @type {string} */ how, fromDock = false) {
  /** @type {any} */ (win)._paViewerClose?.();
  win.querySelectorAll('.kb-phone-fullscreen').forEach((el) => el.classList.remove('kb-phone-fullscreen'));
  if (!document.querySelector('.kb-phone-fullscreen')) {
    document.body.classList.remove('kb-phone-fs-open');
  }
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(WIN_ID);
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  if (how === 'close') {
    ++S.opens;
    detachWindowResizeObserver();
    S.pick = null; // a choice left half-made ends with the window, and so does its bar
    drawPickBar();
    _castMod?.forget();
    KibotoEventBus.emit?.('photos:close');
  }
  const dm = /** @type {any} */ (window).DockManager;
  if (!dm) return;
  if (how === 'close') {
    if (fromDock || (typeof dm.unregister === 'function' && dm.windows?.[DOCK_ID]?.onClose)) {
      dm.unregister?.(DOCK_ID);
    } else {
      dm.closeWindow?.(DOCK_ID);
    }
  } else {
    dm.minimize?.(DOCK_ID);
  }
}

KibotoEventBus.on?.('auth:logout', () => {
  _castMod?.forget();
  const win = document.getElementById(WIN_ID);
  if (win?.classList.contains('open')) hide(win, 'close', true);
});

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
  w.querySelectorAll('[data-pa-tab]').forEach((b) =>
    b.addEventListener('click', () => setView(/** @type {HTMLElement} */ (b).dataset.paTab || LIBRARY))
  );
  w.querySelector('[data-pa-search-open]')?.addEventListener('click', () => setView('search'));
  w.querySelector('[data-pa-search]')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const q = /** @type {HTMLInputElement} */ (w.querySelector('[data-pa-search] input')).value.trim();
    if (q) search(q);
  });
  watchMoving(w); // a moving picture plays in its tile on hover or focus (computers only)
  w.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !selecting()) return;
    e.stopPropagation(); // Escape leaves choosing, not the window
    stopSelect();
  });
  // the sidebar keeps its icons only in a narrow window, and gives way to tabs on a phone
  attachWindowResizeObserver(w);
  fitLayout(w);
  useHooks({
    overview: () => S.overview,
    changed: selectionChanged,
    refresh: (why) => {
      loadCounts(true);
      if (why === 'bin' || S.view === 'favourites') setView(S.view); // the photos shown changed
    },
    openShared: () => setView('shared'),
  });
  makeDraggable(w, w.querySelector('.os-window-header'), DOCK_ID);
  w.addEventListener('mousedown', () => bringToFront(w));
  // the phone's own Back: RAW Adjust -> Info drawer -> Photo Viewer -> Settings -> Collection/Album detail
  pageBackByButton(w, '[data-pa-back], [data-sa-back], [data-fa-back], [data-map-back]', () => {
    const raCancel = /** @type {HTMLElement | null} */ (w.querySelector('.pa-ra-back [data-ra-act="cancel"]'));
    if (raCancel) {
      raCancel.click();
      return true;
    }
    if (typeof (/** @type {any} */ (w)._paViewerPageBack) === 'function') {
      if (/** @type {any} */ (w)._paViewerPageBack()) return true;
    }
    const setClose = /** @type {HTMLElement | null} */ (w.querySelector('[data-pa-settings] [data-set-close]'));
    if (setClose) {
      setClose.click();
      return true;
    }
    const back = Array.from(w.querySelectorAll('[data-pa-back], [data-sa-back], [data-fa-back], [data-map-back]')).find(
      (el) => !el.closest('[hidden]') && !(/** @type {HTMLButtonElement} */ (el).disabled)
    );
    if (back) {
      /** @type {HTMLElement} */ (back).click();
      return true;
    }
    return false;
  });
  return w;
}

/** Marks the view shown in the sidebar and the tabs; the window's first focus goes to it. */
function markNav(/** @type {string} */ shown) {
  const view = resolve(shown);
  const win = document.getElementById(WIN_ID);
  const tabs = Boolean(win?.classList.contains('pa-is-tabs'));
  const mark = (/** @type {Element} */ b, /** @type {boolean} */ on, /** @type {boolean} */ first) => {
    b.classList.toggle('is-active', on);
    // opening or restoring the window puts focus here (window-focus.js), not in the search box
    b.toggleAttribute('data-focus-first', on && first);
    if (on) b.setAttribute('aria-current', 'page');
    else b.removeAttribute('aria-current');
  };
  document
    .querySelectorAll(`#${WIN_ID} [data-view]`)
    .forEach((b) => mark(b, /** @type {HTMLElement} */ (b).dataset.view === view, !tabs));
  document
    .querySelectorAll(`#${WIN_ID} [data-pa-tab]`)
    .forEach((b) => mark(b, /** @type {HTMLElement} */ (b).dataset.paTab === tabOf(view), tabs));
}

/** Views this person can't use now leave the sidebar (nav.js says which). */
export function hiddenViews(/** @type {any} */ prefs) {
  return hiddenFor(prefs, S.overview, { things: S.things });
}

/** Puts the person's settings to work: the sidebar, and the view shown drawn again with them. */
export function applyPrefs(/** @type {any} */ prefs, redraw = true) {
  const mem = (/** @type {any} */ p) => JSON.stringify([p?.memories, p?.on_this_day, p?.skip_dates]);
  if (mem(prefs) !== mem(S.prefs)) S.memories = null; // read again with the new choice
  S.prefs = prefs;
  if (S.overview) S.overview.prefs = prefs;
  const gone = hiddenViews(prefs);
  document.querySelectorAll(`#${WIN_ID} .pa-nav [data-view]`).forEach((b) => {
    /** @type {HTMLElement} */ (b).hidden = gone.includes(/** @type {HTMLElement} */ (b).dataset.view || '');
  });
  if (!redraw) return null;
  return setView(gone.includes(S.view) || !known(S.view) ? LIBRARY : S.view);
}

/** The places and things, read once per opening (their views and the counts share the answer). */
function albumsOnce() {
  if (!S.albumsP)
    S.albumsP = photosApi.albums().then(
      (res) => {
        if (!res) S.albumsP = null;
        return res;
      },
      (err) => {
        S.albumsP = null;
        throw err;
      }
    );
  return S.albumsP;
}

/** The counts beside the collections, from answers the app already gets (places, things, shared
 *  albums, favourites; People has none, a count would read the faces for it); Things leaves the
 *  list when Kib named nothing. `again` reads the favourites again (after the selection changed them). */
export async function loadCounts(again = false) {
  const ov = S.overview;
  if (!ov) return S.counts;
  const [albums, shared, smart, fresh] = await Promise.all([
    albumsOnce().catch(() => null),
    photosApi.shared().catch(() => null),
    photosApi.smart(true).catch(() => null), // their names and people only: nothing is read for a count
    again ? photosApi.overview().catch(() => null) : null,
  ]);
  if (fresh) ov.favourites = fresh.favourites;
  S.counts = {
    places: albums?.places?.length,
    things: albums?.things?.length,
    ...albumCounts(shared?.albums && [...shared.albums, ...(smart?.albums || [])]),
    favourites: typeof ov.favourites === 'number' ? ov.favourites : undefined,
  };
  S.things = Array.isArray(albums?.things) ? albums.things.length : null;
  const win = document.getElementById(WIN_ID);
  if (win) paintCounts(win, S.counts);
  applyPrefs(S.prefs, false);
  return S.counts;
}

/** Opens Photo settings over the app; `tab` "household" for administrators, `section` scrolls to one part. */
export async function showSettings(/** @type {{tab?: string, section?: string}} */ opts = {}) {
  const win = document.getElementById(WIN_ID);
  if (!win) return null;
  const m = await import('./settings.js');
  const faces = (ctx.faces || S.overview?.faces)?.enabled; // the People view's answer is the newer one
  const res = await m.openSettings(win, {
    ...opts,
    faces: typeof faces === 'boolean' ? faces : undefined,
    reading: S.overview?.reading,
    onChange: (p) => applyPrefs(p),
    onPeople: () => setView('people'),
    onClose: () => syncPhoneHeader(),
  });
  syncPhoneHeader(t('phs.title', 'Photo settings'));
  return res;
}

const viewEl = () => /** @type {HTMLElement} */ ($('[data-pa-view]'));
const note = (/** @type {string} */ text, role = 'status') => html`<p class="pa-note" role="${role}">${text}</p>`;

/** The line for a library with no photos: Kib has read none of the person's photos yet (an
 *  administrator then gets the button that adds folders; anyone else is told whom to ask). */
export function emptyText(/** @type {any} */ ov) {
  if (ov && ov.index === false)
    return t(
      'phs.empty_unread',
      "Kib hasn't read any photos yet. Photos shows only what Kib has read, so no drive is woken. An administrator chooses the folders Photos reads in Photo settings."
    );
  return t('phs.empty', 'No photos you can open are in Photos yet. Folders shows what Kib is still reading.');
}

/**
 * Shows a list of photos by day, a page at a time ("Show more"), with a Back button when `back`
 * names the view to go back to (or draws it: a map of one folder). Tiles open the photo, or tick it
 * while photos are being chosen. `note` is a line under the title (a smart album's rules), `tool` a
 * button beside it.
 * @param {string} title @param {(offset: number) => Promise<any>} load
 * @param {{back?: string|(() => any), asleepAll?: boolean, empty?: string, note?: string, tool?: {label: string, run: () => any}|null}} [opts]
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
        ${opts.tool ? html`<button type="button" class="btn-pill-toggle is-small pa-head-tool" data-pa-tool>${opts.tool.label}</button>` : ''}
        ${tvButtonHtml(S.overview, items.length)}
      </div>
      ${opts.note ? html`<p class="pa-note pa-list-note">${opts.note}</p>` : ''}
      ${asleepNoteHtml(items)}
      ${items.length ? daysHtml(days, 0, chosenSet()) : emptyHtml(opts.empty || t('photos.list_empty', 'No photos here.'))}
      ${next !== null ? html`<button type="button" class="btn-pill-toggle pa-more" data-pa-more>${t('photos.more', 'Show more')}</button>` : ''}`;
    paintTiles(box, items);
    syncPhoneHeader(title);
    box
      .querySelector('[data-pa-back]')
      ?.addEventListener('click', () =>
        typeof opts.back === 'function' ? opts.back() : setView(/** @type {string} */ (opts.back))
      );
    box.querySelector('[data-pa-tool]')?.addEventListener('click', () => opts.tool?.run());
    box.querySelector('[data-pa-tv]')?.addEventListener('click', async () => {
      // the whole list goes, not only the pages shown: the rest is read first (up to a slideshow's most)
      while (next !== null && flatten(days).length < 1000) await more();
      if (isCurrent(my)) draw();
      playOnTv(
        flatten(days).map((p) => p.path),
        title
      );
    });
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

/** The photos ticked now: those being chosen for an album, or the selection (null: neither). */
const chosenSet = () => (S.pick ? S.pick.chosen : SEL.chosen);

/**
 * A click on photo i of `list` that chooses rather than opens: while choosing for an album it ticks
 * that photo; otherwise the selection decides (select.js). Returns whether it chose.
 * @param {any[]} list @param {number} i @param {{shiftKey?: boolean, ctrlKey?: boolean, metaKey?: boolean}} e
 */
function choose(list, i, e, start = false) {
  if (!S.pick) return chooseClick(list, i, e, start);
  const p = list[i];
  if (!p) return true;
  if (S.pick.chosen.has(p.path)) S.pick.chosen.delete(p.path);
  else S.pick.chosen.add(p.path);
  paintChosen();
  drawPickBar();
  return true;
}

/** The ticks on the tiles shown and the days' circles follow what is chosen. */
function paintChosen() {
  currentTimeline()?.paintChosen();
  const box = $('[data-pa-view]');
  if (!box) return;
  const chosen = chosenSet();
  box.querySelectorAll('.pa-tile[data-i]:not(.pa-jtile)').forEach((el) => {
    const p = S.items[Number(/** @type {HTMLElement} */ (el).dataset.i)];
    const on = Boolean(chosen && p && chosen.has(p.path));
    el.classList.toggle('is-chosen', on);
    if (chosen) el.setAttribute('aria-pressed', String(on));
    else el.removeAttribute('aria-pressed');
  });
  box.querySelectorAll('[data-dsel-range]').forEach((el) => {
    const [a, b] = String(/** @type {HTMLElement} */ (el).dataset.dselRange).split('-').map(Number);
    const day = S.items.slice(a, b + 1);
    el.setAttribute('aria-pressed', String(Boolean(chosen && day.length && day.every((p) => chosen.has(p.path)))));
  });
}

/** The selection started, changed or ended: the window's look, the ticks, the bar and the Select button. */
function selectionChanged() {
  const win = document.getElementById(WIN_ID);
  win?.classList.toggle('pa-is-selecting', selecting());
  paintChosen();
  drawBar($('[data-pa-selbar]'));
  const btn = $('[data-pa-select]');
  if (btn) btn.setAttribute('aria-pressed', String(selecting()));
  syncPhoneHeader();
}

/** A tile opens its photo, or chooses it (Ctrl/⌘, its circle, while choosing); a day's circle chooses the day. */
function bindTiles(/** @type {HTMLElement} */ box, /** @type {any[]} */ items) {
  S.items = items;
  box.querySelectorAll('.pa-tile[data-i]').forEach((el) =>
    el.addEventListener('click', (e) => {
      const i = Number(/** @type {HTMLElement} */ (el).dataset.i);
      const circle = Boolean(/** @type {Element} */ (/** @type {MouseEvent} */ (e).target).closest?.('.pa-tcheck'));
      if (choose(items, i, /** @type {MouseEvent} */ (e), circle)) return;
      openPhoto(items, i);
    })
  );
  box.querySelectorAll('[data-dsel-range]').forEach((el) =>
    el.addEventListener('click', () => {
      const [a, b] = String(/** @type {HTMLElement} */ (el).dataset.dselRange).split('-').map(Number);
      pickDay(items.slice(a, b + 1));
    })
  );
}

/** A day's circle: the day's photos ticked (or unticked when all were), for an album or the selection. */
function pickDay(/** @type {any[]} */ day) {
  if (!S.pick) return chooseDay(day);
  const all = day.every((p) => S.pick?.chosen.has(p.path));
  for (const p of day) {
    if (all) S.pick.chosen.delete(p.path);
    else S.pick.chosen.add(p.path);
  }
  paintChosen();
  drawPickBar();
  return undefined;
}

/** The bar shown while photos are being chosen: how many, Done and Cancel. */
function drawPickBar() {
  const bar = $('[data-pa-pickbar]');
  if (!bar) return;
  bar.hidden = !S.pick;
  if (!S.pick) {
    bar.innerHTML = '';
    syncPhoneHeader();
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
  syncPhoneHeader();
}

/** Choose photos from the library (the timeline); `done` gets their paths. */
export function pick(/** @type {string} */ title, /** @type {(paths: string[]) => void} */ done) {
  stopSelect(); // one way of choosing at a time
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
  stopSelect();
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

/** The search field of the Search tab (and of a narrow window, whose sidebar has only icons). */
function searchFormHtml(q = '') {
  return html`<form class="pa-search pa-search-full" role="search" data-pa-search-tab>
    <input type="search" class="pa-input" name="q" maxlength="200" value="${q}" placeholder="${t('photos.search', 'Search photos')}"
      data-i18n-aria-label="photos.search" aria-label="${t('photos.search', 'Search photos')}" />
  </form>`;
}

/** Puts the search field at the top of the view (only where the sidebar's own field is not shown). */
function searchField(q = '', focus = false) {
  const win = document.getElementById(WIN_ID);
  if (!win || !(win.classList.contains('pa-is-tabs') || win.classList.contains('pa-is-icons'))) return;
  const box = viewEl();
  box.insertAdjacentHTML('afterbegin', String(searchFormHtml(q)));
  const form = /** @type {HTMLFormElement} */ (box.querySelector('[data-pa-search-tab]'));
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const words = /** @type {HTMLInputElement} */ (form.elements.namedItem('q')).value.trim();
    if (words) search(words);
  });
  if (focus) /** @type {HTMLInputElement} */ (form.elements.namedItem('q')).focus();
}

/** The Search tab before anything is asked: the field, and what it finds. */
function showSearch() {
  turn();
  viewEl().innerHTML = String(
    note(t('phb.search_hint', 'Search finds photos by what Kib read in them: places, things, text and file names.'))
  );
  searchField('', true);
}

async function search(/** @type {string} */ q) {
  S.view = 'search';
  markNav('search');
  /** @type {any[]} */ let immich = [];
  const shown = await showList(t('photos.results', 'Photos with “{q}”', { q }), async (o) => {
    const res = await photosApi.search(q, o);
    if (!o) immich = res?.immich || [];
    return res;
  });
  if (shown && immich.length) viewEl().insertAdjacentHTML('beforeend', String(immichHtml(immich)));
  if (shown) searchField(q);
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
              ? html`<img class="pa-card-pic" src="${coverUrl(a.cover.file_id, a.cover.edge)}" alt="" loading="lazy" />`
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
  let albums;
  try {
    albums = await albumsOnce();
  } catch (err) {
    if (isCurrent(my)) box.innerHTML = note(errorText(err), 'alert');
    return;
  }
  if (!isCurrent(my)) return;
  const list = albums?.[which] || [];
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
  prefs: () => S.prefs,
  months: () => S.months,
  openSettings: (/** @type {any} */ opts) => showSettings(opts),
  /** the person's own choices made in a view (Albums' order): kept at once, saved for next time */
  savePrefs: (/** @type {any} */ changes) => timelineCtx.savePrefs(changes)?.catch?.(() => null),
  syncPhoneHeader: (/** @type {string} */ title) => syncPhoneHeader(title),
};

/** Opens a memory: an On this day card's photos in the viewer (Back returns to the card), a trip's
 *  month in the grid with Back to where it was opened. */
async function openMemory(/** @type {any} */ m) {
  if (m.kind === 'day') {
    const items = await dayPhotos(m);
    return items.length ? openPhoto(items, 0) : false;
  }
  const back = S.view === 'memories' ? 'memories' : LIBRARY;
  return showList(m.title, m.load, { back });
}

/** What the Library shows over its photos: the status line while Kib reads, and the Memories row. */
function headHtml() {
  const row = S.prefs?.memories === false || !S.memories ? '' : rowHtml(S.memories);
  return html`<div class="pa-lib-head" data-pa-head>${statusHtml(S.overview?.reading)}<div data-pa-memories>${row}</div></div>`;
}

/** Fills the Memories row once they are read (from the months the Library has, and On this day). */
function bindHead(/** @type {HTMLElement} */ box, /** @type {any[]} */ months) {
  S.months = months;
  const host = /** @type {HTMLElement|null} */ (box.querySelector('[data-pa-memories]'));
  if (!host || S.prefs?.memories === false) return;
  const needsRefresh = _memoriesStale;
  if (S.memories) {
    if (!host.firstElementChild) host.innerHTML = String(rowHtml(S.memories)); // turned on again
    bindCards(host, S.memories, openMemory);
    if (!needsRefresh) return;
  }
  const my = S.seq;
  const prev = S.memories;
  const memPref = JSON.stringify([S.prefs?.memories, S.prefs?.on_this_day, S.prefs?.skip_dates]);
  loadMemoriesRaw(S.prefs).then((raw) => {
    const curMemPref = JSON.stringify([S.prefs?.memories, S.prefs?.on_this_day, S.prefs?.skip_dates]);
    if (my !== S.seq || !host.isConnected || S.prefs?.memories === false || curMemPref !== memPref) return;
    swrWrite('photos:memories', raw);
    const list = memoriesFrom(raw.otd, months, raw.more);
    _memoriesStale = false;
    S.memories = list;
    if (prev && memSig(list) === memSig(prev)) return;
    if (!list.length && !prev?.length) return;
    const view = viewEl();
    const before = view.scrollTop;
    const was = host.offsetHeight;
    host.innerHTML = String(rowHtml(list));
    if (list.length) bindCards(host, list, openMemory);
    if (before > 0) view.scrollTop = before + host.offsetHeight - was; // what was shown stays where it was
  });
}

/** The Library's own tools beside the zoom: Select, and Show Memories in the view options. */
function libraryTools(/** @type {HTMLElement} */ tools) {
  const words = t('phb.select', 'Select');
  // a phone (the PhotosPhone board): "Library" big at the start of the row, Photo settings beside
  // Select (the window's title bar, which holds its gear, is not drawn there)
  tools.insertAdjacentHTML(
    'afterbegin',
    String(html`<h2 class="pa-tools-title" aria-hidden="true">${navLabel(LIBRARY)}</h2>`)
  );
  tools
    .querySelector('.pa-vopts')
    ?.insertAdjacentHTML(
      'afterend',
      String(
        html`<button type="button" class="pa-icon-btn pa-tools-gear" data-pa-tools-gear data-i18n-title="phs.title" data-i18n-aria-label="phs.title" title="${t('phs.title', 'Photo settings')}" aria-label="${t('phs.title', 'Photo settings')}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-settings" /></svg></button>`
      )
    );
  tools.querySelector('[data-pa-tools-gear]')?.addEventListener('click', () => showSettings());
  tools
    .querySelector('.pa-vopts')
    ?.insertAdjacentHTML(
      'beforebegin',
      String(
        html`<button type="button" class="pa-sel-btn" data-pa-select aria-pressed="${String(selecting())}"${S.pick ? ' hidden' : ''}>${words}</button>`
      )
    );
  tools
    .querySelector('[data-pa-select]')
    ?.addEventListener('click', () => (selecting() ? stopSelect() : startSelect()));
  const on = S.prefs?.memories !== false;
  tools
    .querySelector('[data-pa-vmenu]')
    ?.insertAdjacentHTML(
      'beforeend',
      String(
        html`<button type="button" class="pa-vmenu-item" role="menuitemcheckbox" data-pa-memset aria-checked="${String(on)}"><span class="pa-vmenu-check" aria-hidden="true"></span><span>${t('phb.show_memories', 'Show Memories')}</span></button>`
      )
    );
  tools.querySelector('[data-pa-memset]')?.addEventListener('click', (e) => {
    const now = S.prefs?.memories === false;
    /** @type {HTMLElement} */ (e.currentTarget).setAttribute('aria-checked', String(now));
    timelineCtx.savePrefs({ memories: now })?.catch?.(() => {}); // only next time's choice is lost
    const host = $('[data-pa-memories]');
    if (!host) return;
    host.innerHTML = '';
    if (now) bindHead(viewEl(), S.months || []);
  });
}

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
  chosen: chosenSet,
  bindTiles,
  remember: (/** @type {string} */ path) => rememberFolder(path),
  openSettings: (/** @type {any} */ opts) => showSettings(opts),
  openMap: (/** @type {string} */ folder, /** @type {string} */ name) => showFolderMap(folder, name),
};

/** Map, limited to one folder of the Folders view (its photos and the folders below it); Back
 *  returns to the folder. The folder stays the Folders view's own. */
export function showFolderMap(/** @type {string} */ folder, /** @type {string} */ name) {
  return setView('folders', () => {
    const my = ctx.turn();
    const scope = { folder, name, back: () => setView('folders'), again: () => showFolderMap(folder, name) };
    return import('./map-view.js').then((m) => (isCurrent(my) ? m.renderMap(ctx, my, scope) : null));
  });
}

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
  chosen: chosenSet,
  choose,
  chooseDay: pickDay,
  head: headHtml,
  bindHead,
  onTools: libraryTools,
  onMonths: (/** @type {any} */ res) => swrWrite('photos:months', res),
  onFirstPage: (/** @type {any} */ res) => swrWrite('photos:timeline:0', res),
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
export function setView(/** @type {string} */ asked, /** @type {(() => void)|undefined} */ then = undefined) {
  const view = resolve(asked);
  if (view !== S.view) stopSelect(); // a selection belongs to the view it was made in
  S.view = view;
  markNav(view);
  syncPhoneHeader();
  stopTimeline(); // its rail, month bar and tools belong to it alone
  turn(); // whatever an older view still loads is dropped, also when `then` draws without a turn
  S.drawn = { view, then, blind: !S.overview };
  const box = $('[data-pa-view]');
  if (box) box.scrollTop = 0; // a new view starts at its top: only the view scrolls, never the window or page
  // a choice ends with its view: any pick when another view is chosen, and always one made among
  // given photos (an album's, to take some out), whose tiles are not on any other view
  if (S.pick && (![LIBRARY, 'folders'].includes(view) || S.pick.items)) {
    S.pick = null;
    drawPickBar();
  }
  if (then) return then();
  const ov = S.overview;
  if ([LIBRARY, 'memories', 'places', 'things', 'map', 'albums'].includes(view) && ov && !ov.photos)
    return drawEmptyLibrary(ov);
  const draw = {
    timeline: () => renderTimeline(timelineCtx),
    memories: () => renderMemories(ctx, openMemory),
    places: () => showSmart('places'),
    things: () => showSmart('things'),
    map: () => {
      const my = ctx.turn(); // now: a view picked while the module loads wins
      return import('./map-view.js').then((m) => (isCurrent(my) ? m.renderMap(ctx, my) : null));
    },
    albums: () => renderAlbums(ctx),
    same: () => import('./look-alike.js').then((m) => m.renderLookAlike(ctx)),
    people: () => renderPeople(ctx),
    shared: () => renderAlbums(ctx, { only: 'shared' }),
    favourites: () => renderFavourites(ctx),
    // the folder kept in the settings may be gone or no longer allowed: then the top, quietly
    folders: () => renderFolders(foldersCtx, S.folder, { quiet: Boolean(S.folder) && S.folder === S.prefs?.folder }),
    collections: () =>
      renderTiles(
        ctx,
        VIEWS.filter((v) => v !== LIBRARY && !hiddenViews(S.prefs).includes(v)),
        S.counts
      ),
    search: showSearch,
  };
  return /** @type {Record<string, () => any>} */ (draw)[view]?.();
}

/** Nothing read yet: what Kib is doing, why it is empty, and the next step (administrators add
 *  folders; anyone else is told to ask one). Folders, in the sidebar, says what Kib still reads. */
function drawEmptyLibrary(/** @type {any} */ ov) {
  const box = viewEl();
  // anyone may bring their own photos home from Google or Apple (filescv-e), into a folder they may write
  const bring = html`<button type="button" class="btn-pill-toggle empty-state-action" data-pa-bring-home>${t('phi.title', 'Bring photos home')}</button>`;
  box.innerHTML = html`${statusHtml(ov.reading)}${emptyHtml(
    emptyText(ov),
    ov.is_admin
      ? html`<div class="pa-empty-acts"><button type="button" class="btn-pill-toggle is-primary empty-state-action" data-pa-add-folders>${t('phs.folder_add', 'Add a folder…')}</button>${bring}</div>`
      : html`<p class="pa-note">${t('phb.ask_admin', 'Ask an administrator to add the folders that hold your photos.')}</p>${bring}`
  )}`;
  box
    .querySelector('[data-pa-add-folders]')
    ?.addEventListener('click', () => showSettings({ tab: 'household', section: 'folders' }));
  box
    .querySelector('[data-pa-bring-home]')
    ?.addEventListener('click', () => import('../photo-import.js').then((m) => m.openBringHome()));
}

function applyOverviewSetup(/** @type {HTMLElement} */ win, /** @type {any} */ ov, /** @type {any} */ opts) {
  if (opts.folder) S.folder = opts.folder;
  else if (!S.started) S.folder = ov?.prefs?.folder || ''; // where this person left Folders, on any device
  applyPrefs(ov?.prefs || null, false);
  // a slideshow of this person's still on a TV gets its bar back (cast-slides.js, only while casting is on)
  if (ov?.cast)
    import('./cast-slides.js').then((m) => {
      _castMod = m;
      m.resume(win);
    });
  S.started = true;
}

function patchStatusLine(/** @type {any} */ reading) {
  const head = $('[data-pa-head]');
  if (!head) return;
  const tmp = document.createElement('div');
  tmp.innerHTML = String(statusHtml(reading));
  const oldStatus = head.querySelector('.pa-status');
  const newStatus = tmp.firstElementChild;
  if (oldStatus && newStatus) oldStatus.replaceWith(newStatus);
  else if (oldStatus) oldStatus.remove();
  else if (newStatus) head.insertBefore(newStatus, head.querySelector('[data-pa-memories]'));
}

async function openWarmTimeline(
  /** @type {HTMLElement} */ win,
  /** @type {any} */ opts,
  /** @type {number} */ open,
  /** @type {boolean} */ fresh,
  /** @type {any} */ swrOv,
  /** @type {any} */ swrMonths,
  /** @type {any} */ swrFirstPage,
  /** @type {any} */ swrMem
) {
  S.overview = swrOv;
  if (opts.folder) S.folder = opts.folder;
  else if (!S.started) S.folder = swrOv?.prefs?.folder || '';
  applyPrefs(swrOv?.prefs || null, false);
  if (swrMem && swrOv?.prefs?.memories !== false) {
    S.memories = hydrateMemories(swrMem, swrMonths);
    _memoriesStale = true;
  } else {
    S.memories = null;
    _memoriesStale = false;
  }
  const firstCount = Number(swrMonths?.months?.[0]?.count) || 0;
  const zoom =
    Z.zoom || (swrOv?.prefs?.group === 'year' ? 'years' : swrOv?.prefs?.group === 'month' ? 'months' : 'days');
  const overviewP = photosApi.overview();
  const monthsP = photosApi.months();
  const firstPageP =
    firstCount > 0 && zoom === 'days' ? photosApi.timeline(0, Math.min(PAGE, firstCount), 'day') : null;
  setView(LIBRARY, () =>
    renderTimeline(timelineCtx, {
      monthsRes: swrMonths,
      firstPageRes: swrFirstPage,
      firstPagePromise: !swrFirstPage ? firstPageP : null,
    })
  );
  const tlTurn = S.seq;
  const [ovRes, monthsRes, firstRes] = await Promise.allSettled([
    overviewP,
    monthsP,
    firstPageP ?? Promise.resolve(null),
  ]);
  if (open !== S.opens) return win;
  if (ovRes.status === 'rejected') {
    const err = ovRes.reason;
    if (err?.status === 403) _swrMod?.invalidateSwrPrefix?.('photos:');
    if (err?.status === 401 || err?.status === 403) {
      S.overview = null;
      stopTimeline();
      turn();
      viewEl().innerHTML = note(errorText(err), 'alert');
    } else {
      showToast(errorText(err), 'warn');
    }
    return win;
  }
  const ov = ovRes.value;
  S.overview = ov;
  swrWrite('photos:overview', ov);
  if (!isCurrent(tlTurn)) {
    applyOverviewSetup(win, ov, opts);
    const d = S.drawn;
    if (d?.blind) await setView(d.view, d.then);
    return win;
  }
  const prevReading = JSON.stringify(swrOv?.reading || null);
  const prevMemPref = JSON.stringify([S.prefs?.memories, S.prefs?.on_this_day, S.prefs?.skip_dates]);
  const prevOrder = S.prefs?.order;
  const prevSquare = Boolean(S.prefs?.square);
  applyOverviewSetup(win, ov, opts);
  const memPrefChanged = prevMemPref !== JSON.stringify([S.prefs?.memories, S.prefs?.on_this_day, S.prefs?.skip_dates]);
  loadCounts();
  if (fresh && S.prefs?.start === 'folders') {
    const gone = hiddenViews(S.prefs);
    await setView(gone.includes('folders') ? LIBRARY : 'folders');
    return win;
  }
  if (ov && !ov.photos) {
    stopTimeline();
    drawEmptyLibrary(ov);
    return win;
  }
  const freshMonths = monthsRes.status === 'fulfilled' && monthsRes.value ? monthsRes.value : null;
  const freshFirst = firstRes.status === 'fulfilled' && firstRes.value ? firstRes.value : null;
  const newFirstCount = Number(freshMonths?.months?.[0]?.count) || 0;
  const firstTruncated = Boolean(freshMonths && firstCount > 0 && firstCount < Math.min(PAGE, newFirstCount));
  const usableFreshFirst = !firstTruncated && freshFirst ? freshFirst : null;
  if (freshMonths) swrWrite('photos:months', freshMonths);
  if (usableFreshFirst) swrWrite('photos:timeline:0', usableFreshFirst);
  const monthsChanged = Boolean(freshMonths && !swrSame(swrMonths, freshMonths));
  const firstChanged = Boolean(swrFirstPage && usableFreshFirst && !swrSame(swrFirstPage, usableFreshFirst));
  if (monthsChanged || firstChanged || prevOrder !== S.prefs?.order) {
    const prevScroll = viewEl()?.scrollTop || 0;
    if (memPrefChanged) {
      S.memories = null;
      _memoriesStale = false;
    } else if (monthsChanged) {
      _memoriesStale = true;
    }
    await renderTimeline(timelineCtx, {
      monthsRes: freshMonths || swrMonths,
      firstPageRes: firstTruncated ? null : usableFreshFirst || (monthsChanged ? null : swrFirstPage),
      preserveScroll: prevScroll,
    });
  } else {
    if (prevReading !== JSON.stringify(ov?.reading || null)) patchStatusLine(ov?.reading);
    if (memPrefChanged) {
      _memoriesStale = false;
      const host = $('[data-pa-memories]');
      if (host) {
        host.innerHTML = '';
        if (S.prefs?.memories !== false) bindHead(viewEl(), S.months || []);
      }
    }
    if (prevSquare !== Boolean(S.prefs?.square)) {
      const cur = currentTimeline();
      if (cur) {
        cur.square = Boolean(S.prefs?.square);
        cur.relayoutAll();
      }
    }
  }
  return win;
}

/** Opens Photos (from the dock, or File Explorer's sidebar). `view` picks the first view; `person`
 *  (with its `name`) opens that person's photos from People (a contact linked to them in Contacts). */
export async function openPhotos(
  /** @type {{view?: string, folder?: string, settings?: string, section?: string, person?: number, name?: string}} */ opts = {}
) {
  const win = ensureWindow();
  const asked = known(opts.view) ? resolve(/** @type {string} */ (opts.view)) : opts.folder ? 'folders' : S.view;
  const fresh = !S.started && !opts.view && !opts.folder; // the first open goes by "Start with"
  markNav(known(asked) ? asked : LIBRARY); // focus lands on it as the window opens
  const dm = /** @type {any} */ (window).DockManager;
  if (dm) {
    if (!dm.windows?.[DOCK_ID]?.el) dm.register(DOCK_ID, win, '#i-camera', t('photos.title', 'Photos'));
    if (dm.windows?.[DOCK_ID]) dm.windows[DOCK_ID].onClose = () => hide(win, 'close', true);
    dm.restore(DOCK_ID);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  attachWindowResizeObserver(win);
  fitLayout(win);
  bringToFront(win);
  KibotoEventBus.emit('window:open', { id: WIN_ID });
  syncPhoneHeader();
  S.albumsP = null;
  S.things = null;
  const my = turn();
  const open = ++S.opens;
  ctx.faces = null; // the overview read now is the newer word on face recognition
  const hasPending = !opts.view && !opts.folder && !opts.settings && Boolean(peekPendingAppState(DOCK_ID));
  const swrOv = swrRead('photos:overview')?.data ?? null;
  const swrMonths = swrRead('photos:months')?.data ?? null;
  const swrFirstPage = swrRead('photos:timeline:0')?.data ?? null;
  const swrMem = swrRead('photos:memories')?.data ?? null;
  const canSwrTimeline =
    Boolean(swrOv && swrMonths) &&
    asked === LIBRARY &&
    !opts.folder &&
    !opts.settings &&
    !opts.person &&
    !hasPending &&
    !(fresh && swrOv?.prefs?.start === 'folders') &&
    (swrOv?.photos ?? 1) > 0;
  if (canSwrTimeline) {
    return openWarmTimeline(win, opts, open, fresh, swrOv, swrMonths, swrFirstPage, swrMem);
  }
  S.memories = null; // read again: a new day, new photos
  _memoriesStale = false;
  const mayOpenTimeline = asked === LIBRARY && !opts.folder && !opts.settings && !opts.person && !hasPending;
  const overviewP = photosApi.overview();
  const monthsP = mayOpenTimeline ? photosApi.months() : null;
  const [ovRes, monthsRes] = await Promise.allSettled([overviewP, monthsP ?? Promise.resolve(null)]);
  if (ovRes.status === 'rejected') {
    if (ovRes.reason?.status === 403) _swrMod?.invalidateSwrPrefix?.('photos:');
    S.overview = null;
    if (isCurrent(my)) viewEl().innerHTML = note(errorText(ovRes.reason), 'alert');
    return win;
  }
  const ov = ovRes.value;
  S.overview = ov;
  swrWrite('photos:overview', ov);
  if (open !== S.opens) return win; // Photos was opened again meanwhile: that call draws
  if (!isCurrent(my)) {
    // a view was picked while the overview loaded: it stays, drawn again now with what the person
    // may do (it drew without it: kids saw rename buttons, guests "New album", no empty-library note)
    const d = S.drawn;
    if (d?.blind) await setView(d.view, d.then);
    return win;
  }
  applyOverviewSetup(win, ov, opts);
  const first = fresh && S.prefs?.start === 'folders' ? 'folders' : asked;
  const gone = hiddenViews(S.prefs);
  const target = known(first) && !gone.includes(first) ? first : LIBRARY;
  loadCounts(); // in the background: the sidebar's counts, and whether Things has any
  if (hasPending) {
    await applyPendingAppState(DOCK_ID);
  } else if (target === LIBRARY && (!ov || ov.photos) && !opts.settings && !opts.person && monthsP) {
    if (monthsRes.status === 'rejected') {
      setView(LIBRARY, () => {
        viewEl().innerHTML = String(
          html`${headHtml()}<p class="pa-note" role="alert">${errorText(monthsRes.reason)}</p>`
        );
      });
    } else {
      const mData = monthsRes.value || { months: [] };
      if (monthsRes.value) swrWrite('photos:months', monthsRes.value);
      await setView(LIBRARY, () => renderTimeline(timelineCtx, { monthsRes: mData }));
    }
  } else {
    await setView(target);
    if (opts.settings) await showSettings({ tab: opts.settings, section: opts.section });
    const pid = Number(opts.person) || 0;
    if (pid)
      await showList(opts.name || t('photos.unnamed', 'Unnamed'), (o) => photosApi.person(pid, o), { back: 'people' });
  }
  return win;
}
setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    view: String(S.view || LIBRARY),
    folder: String(S.folder || ''),
  }),
  restoreState: async (snap) => {
    if (!snap || typeof snap !== 'object') return;
    // Restore library/folder navigation state only; never auto-open lightbox on a sleeping disk.
    if (typeof snap.folder === 'string') S.folder = snap.folder;
    const nextView = typeof snap.view === 'string' && known(snap.view) ? resolve(snap.view) : LIBRARY;
    if (document.getElementById(WIN_ID)?.classList?.contains('open') && S.started) {
      await setView(nextView);
    } else {
      S.view = nextView;
    }
  },
});
