/**
 * Files' Home page (filesui-a), where a new window starts: what the person pinned, what they opened
 * lately, the folders shared with them and the places with their free space. It is drawn from what
 * the server already holds in memory (the pinned list, the recent list, the places with their last
 * reading): nothing on this page wakes a drive. A sleeping place says so before it is clicked.
 */
import { api } from '../api.js';
import { isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { formatBytes, formatNumber } from '../format.js';
import { addFavorite, favorites, loadFavorites, removeFavorite } from './fm-favorites.js';
import { actionWord, loadRecent, placeNote } from './fm-recent.js';
import { FM_HOME, asleepAt, asleepMark, getPlaces, setPlaces } from './fm-places.js';
import { kindIcon, kindOf, relativeDate } from './fm-kinds.js';
import { folderLabel, wherePath } from './fm-breadcrumbs.js';
import { thumbKind, thumbUrl } from './viewer-kit.js';
import { filesChoices, wantsPicture } from './fm-view-prefs.js';
import { onlyYou, whoShort } from './fm-who.js';
import { sideIcon } from './fm-icons.js';
import { watchSideScroll } from '../side-scroll.js';
import { noFilters, renderFilterBar, showFilterBar } from './fm-search-panel.js';

const RECENT_SHOWN = 8;
const PINS_SHOWN = 10;
const HOLD_MS = 500; // a finger held this long on a recent file selects it (the board FilesPhone)
const KINDS_TTL_MS = 60000;

/** The main pane of a window (the left one in split view). */
function mainPane(fm) {
  return /** @type {HTMLElement | null} */ (fm.viewport?.closest('.fm-main-pane') || null);
}

/** A line picture by its name (fm-icons.js). */
export function homeIcon(name, size = 18) {
  return raw(sideIcon(name, size));
}

/** The folder a path is in. */
function parentOf(path) {
  const p = String(path || '').replace(/\/+$/, '');
  return p.slice(0, p.lastIndexOf('/')) || '/';
}

/** A section with its title, a note beside it and, at its right, an action. */
function section(cls, title, note, body, action = '') {
  return html`<section class="fm-home-section ${cls}" aria-label="${title}">
      <div class="fm-home-shead"><h3 class="fm-home-title">${title}</h3>${note ? html`<span class="fm-home-title-note">${note}</span>` : ''}${action ? html`<span class="fm-home-act">${action}</span>` : ''}</div>
      ${body}
    </section>`;
}

/**
 * A pinned folder: its picture, its name, where it is and who can open it (the board's tile). Edit's ✕
 * is its own button beside the tile, over its corner (A11-UX-21): reached by Tab, and it removes a pin
 * whose folder is gone, whose tile is disabled.
 */
function pinTile(f, i) {
  const who = whoShort(f.path);
  const lock = who && onlyYou(f.path);
  return html`<div class="fm-pin-item"><button type="button" class="fm-home-tile fm-pin-tile" data-home-path="${f.path}" data-tint="${i % 5}"${raw(f.available === false ? ' disabled' : '')}>
      <span class="fm-pin-icon">${homeIcon('folder', 20)}</span>
      <span class="fm-home-text"><span class="fm-home-name">${f.name}</span>
        <span class="fm-home-sub">${wherePath(parentOf(f.path))}</span>
        ${who ? html`<span class="fm-home-sub fm-pin-who">${homeIcon(lock ? 'lock' : 'people', 12)}${who}</span>` : ''}${raw(asleepMark(f))}</span>
    </button><button type="button" class="fm-pin-remove" data-pin-remove="${f.path}" aria-label="${t('fm.fav_remove', 'Remove from favorites')}: ${f.name}">✕</button></div>`;
}

/** "0:48", "12:34", "1:02:05": a video's length as a player shows it ('' when it is not known). */
export function clockText(secs) {
  const all = Math.round(Number(secs) || 0);
  if (all <= 0) return '';
  const two = (n) => String(n).padStart(2, '0');
  const h = Math.floor(all / 3600);
  const m = Math.floor((all % 3600) / 60);
  return h ? `${h}:${two(m)}:${two(all % 60)}` : `${m}:${two(all % 60)}`;
}

/**
 * A recent file as a card: a picture where one can be had without waking a drive, else its kind; a
 * video's length where the server knew it; and its tick, beside the card (never inside a button),
 * which shows on hover or focus as in a folder and always on a phone (filescv-f).
 * @param {any} r
 * @param {boolean} [chosen] selected now
 */
function recentCard(r, chosen = false) {
  const kind = kindOf(r);
  const asleep = asleepAt(r.path);
  const always = filesChoices().thumbs === 'always'; // the person lets a picture wake its drive
  const pic = !r.is_dir && thumbKind(r.name) && wantsPicture(r) && (always || !asleep);
  const icon = html`<span class="fm-rec-kind fm-kind-${kind}">${raw(kindIcon(kind, 30))}</span>`;
  const preview = pic
    ? html`<img src="${thumbUrl(r.path, null, always)}" class="fm-rec-img" loading="lazy" decoding="async" alt="" data-img-fallback="hide-show-next:flex" /><span class="fm-rec-icon fm-start-hidden">${icon}</span>`
    : html`<span class="fm-rec-icon">${icon}${asleep && thumbKind(r.name) ? html`<span class="fm-rec-wait">${t('fmhome.pic_wakes', 'Picture comes when its drive wakes')}</span>` : ''}</span>`;
  const when = [relativeDate(r.mtime), folderLabel(parentOf(r.path))].filter(Boolean).join(' · ');
  const length = r.is_dir ? '' : clockText(r.secs);
  return html`<div class="fm-rec-item${chosen ? ' is-chosen' : ''}" data-rec-item="${r.path}">
      <button type="button" class="fm-home-tile fm-rec-card" data-home-path="${r.path}" data-home-recent title="${actionWord(r._recent)}">
        <span class="fm-rec-pic" data-kind="${kind}">${preview}${length ? html`<span class="fm-rec-len">${length}</span>` : ''}</span>
        <span class="fm-home-text"><span class="fm-home-name">${r.name}</span><span class="fm-home-sub">${when}${length ? html`<span class="fm-rec-len-sub"> · ${length}</span>` : ''}</span></span>
      </button>
      <label class="fm-rec-tick-hit"><input type="checkbox" class="fm-checkbox fm-rec-tick" data-rec-tick="${r.path}"${raw(chosen ? ' checked' : '')} aria-label="${t('fmw.select_named', 'Select {name}', { name: r.name })}" title="${t('ui.select_item', 'Select item')}" data-i18n-title="ui.select_item" /></label>
    </div>`;
}

/** The phone's four kinds (the board FilesPhone): a search of everything known of that kind, from the
 *  index only (no drive wakes), and the Downloads folder where the NAS has one. Each kind says how
 *  many of its files the person may open (GET /api/fs/kinds, the index only, filescv-f); no number
 *  while the server has none (no index, or a folder not read yet): a number is never made up. */
function kindTiles(places, counts) {
  const tile = (kind, icon, label) => {
    const n = counts?.[kind];
    const many =
      typeof n === 'number' && n >= 0 ? html`<span class="fm-home-sub fm-kind-count">${formatNumber(n)}</span>` : '';
    return html`<button type="button" class="fm-home-tile fm-kind-tile" data-home-kind="${kind}"><span class="fm-kind-tile-icon">${raw(sideIcon(icon, 18))}</span><span class="fm-home-text"><span class="fm-home-name">${label}</span>${many}</span></button>`;
  };
  const dl = (places?.special || []).find((s) => s.icon === 'downloads');
  return html`<section class="fm-home-section fm-home-kinds" aria-label="${t('fmphone.kinds', 'Find by kind')}" data-i18n-aria-label="fmphone.kinds">
      <div class="fm-kind-grid">
        ${tile('photo', 'photo', t('space.kind_photo', 'Photos'))}${tile('video', 'film', t('space.kind_video', 'Videos'))}${tile('document', 'doc', t('space.kind_document', 'Documents'))}
        ${dl ? html`<button type="button" class="fm-home-tile fm-kind-tile" data-home-path="${dl.path}"><span class="fm-kind-tile-icon">${raw(sideIcon('download', 18))}</span><span class="fm-home-text"><span class="fm-home-name">${t('catalog.cat_downloads', 'Downloads')}</span></span></button>` : ''}
      </div>
    </section>`;
}

/** A folder shared with the person: who may do what there, in plain words. */
function sharedRow(s) {
  const level = s.level === 'write' ? t('fmhome.can_change', 'Can change') : t('fmhome.can_look', 'Can only look');
  return html`<button type="button" class="fm-home-tile fm-shared-row" data-home-path="${s.path}">
      <span class="fm-shared-avatar" aria-hidden="true">${String(s.name || '?')
        .slice(0, 1)
        .toUpperCase()}</span>
      <span class="fm-home-name">${s.name}</span><span class="fm-home-sub">${wherePath(parentOf(s.path))}</span>
      <span class="fm-shared-level">${level}</span>
    </button>`;
}

/** A place's state as the board says it: Awake, Asleep, Plugged in, Online. */
function placeState(place, kind) {
  if (kind === 'remote')
    return place.state === 'connected'
      ? html`<span class="fm-store-state fm-store-ok">${t('fmhome.online', 'Online')}</span>`
      : html`<span class="fm-store-state">${t('fmhome.not_connected', 'Not connected')}</span>`;
  if (place.asleep)
    return html`<span class="fm-store-state is-asleep">${homeIcon('moon', 12)}${t('fmhome.asleep', 'Asleep')}</span>`;
  if (kind === 'usb') return html`<span class="fm-store-state">${t('fmhome.plugged_in', 'Plugged in')}</span>`;
  return html`<span class="fm-store-state fm-store-ok">${t('fmhome.awake', 'Awake')}</span>`;
}

/** A storage card: its picture, name, state, a bar of what is used and the free space, from the last reading. */
function storeCard(place, name, icon, kind) {
  const s = place?.space;
  const known = s && typeof s.free === 'number' && Number(s.total) > 0;
  const used = known ? Math.min(100, Math.max(0, Math.round((1 - s.free / s.total) * 100))) : 0;
  const words = known
    ? t('fmhome.free_of', '{free} free of {total}', { free: formatBytes(s.free), total: formatBytes(s.total) })
    : kind === 'remote'
      ? ''
      : t('fmhome.not_read', 'Free space not read yet');
  const tail = place.asleep ? t('fmhome.opens_soon', 'opens in a few seconds') : '';
  return html`<button type="button" class="fm-home-tile fm-store-card" data-home-path="${place.path}"${raw(kind === 'remote' && place.state !== 'connected' ? ' data-home-cloud' : '')}>
      <span class="fm-store-top"><span class="fm-store-icon">${homeIcon(icon, 16)}</span><span class="fm-home-name">${name}</span>${placeState(place, kind)}</span>
      ${known ? html`<span class="fm-store-bar"><span class="fm-store-fill" data-pct="${String(Math.round(used / 5) * 5)}"></span></span>` : ''}
      <span class="fm-home-sub">${[words, tail].filter(Boolean).join(' · ')}</span>
    </button>`;
}

/** The storage column: My files, the shared folders, the other pools and disks, the cloud folders. */
function storageCards(places) {
  if (!places) return [];
  return [
    places.home ? storeCard(places.home, t('fmhome.my_files', 'My files'), 'person', 'local') : '',
    places.array ? storeCard(places.array, t('fm.place_shares', 'Shared folders'), 'drive', 'local') : '',
    ...(places.pools || []).map((p) =>
      storeCard(p, p.name, p.type === 'disk' ? 'usb' : 'drive', p.type === 'disk' ? 'usb' : 'local')
    ),
    ...(places.remotes || []).map((r) => storeCard(r, r.name, 'cloud', 'remote')),
  ].filter(Boolean);
}

/** Whether the page is a phone's (the board FilesPhone). */
function onPhone() {
  return document.body.classList.contains('phone-shell') || document.body.classList.contains('mobile-mode');
}

/** The note beside Recent: the board's sentence, shorter on a phone (the board FilesPhone). */
function memoryNote() {
  return onPhone()
    ? t('fmphone.from_memory', 'From memory · wakes no drive')
    : t('fmhome.from_memory', 'From Kiboto’s memory. Nothing on this page wakes a drive.');
}

/**
 * The page's markup from what is known now (the board FilesHome): Pinned, Recent and Shared with me
 * on the left, Storage on the right.
 * @param {{ places: any, pinned: any[], recent: any[] | null, kinds?: any, chosen?: Set<string> }} data
 */
export function homeHtml({ places, pinned, recent, kinds = null, chosen = new Set() }) {
  const pins = pinned.slice(0, PINS_SHOWN).map(pinTile);
  const recents =
    recent === null
      ? html`<p class="fm-home-empty" role="status">${t('fmhome.loading', 'Loading…')}</p>`
      : recent.length
        ? html`<div class="fm-home-row fm-rec-grid">${recent.slice(0, RECENT_SHOWN).map((r) => recentCard(r, chosen.has(r.path)))}</div>`
        : html`<p class="fm-home-empty">${t('fmrec.empty', 'Nothing yet: files you open, upload or change show up here.')}</p>`;
  const shared = (places?.shared || []).map(sharedRow);
  const edit = pinned.length
    ? html`<button type="button" class="fm-home-link" data-pins-edit aria-pressed="false">${t('fmhome.edit', 'Edit')}</button>`
    : '';
  const seeAll = html`<button type="button" class="fm-home-link" data-recent-all>${t('fmhome.see_all', 'See all')}</button>`;
  // a phone has no right-click and no dragging: its words point at a folder's ··· button (FilesPhone)
  const phone = onPhone();
  const pinnedPart = section(
    'fm-home-pinned',
    t('fmside.pinned', 'Pinned'),
    phone ? '' : t('fmhome.pin_hint', 'Drag a folder here, or right-click › Pin'),
    pins.length
      ? html`<div class="fm-home-row fm-pin-grid">${pins}</div>`
      : html`<p class="fm-home-empty fm-pin-drop">${
          phone
            ? t('fmhome.no_pins_touch', 'Pin a folder with its ··· button to find it here.')
            : t('fmhome.no_pins', 'Pin a folder from its right-click menu to find it here.')
        }</p>`,
    edit
  );
  return html`${kindTiles(places, kinds)}${pinnedPart}
    <div class="fm-home-main">
      ${section('fm-home-recent', t('fmrec.recent', 'Recent'), html`${homeIcon('moon', 12)}${memoryNote()}`, recents, seeAll)}
      ${shared.length ? section('fm-home-shared', t('fmhome.shared_with_me', 'Shared with me'), t('fmhome.shared_note', 'Folders people at home opened to you'), html`<div class="fm-shared-list">${shared}</div>`) : ''}
    </div>
    <aside class="fm-home-side">
      ${section('fm-home-storage', t('fmside.storage', 'Storage'), t('fmhome.last_reading', 'Free space from the last reading'), html`<div class="fm-store-list">${storageCards(places)}</div>`)}
    </aside>`;
}

/** The recent files Home shows are what the selection bar acts on (filescv-f): Select all, Download,
 *  Move and the rest find the chosen items in the window's list, as in a folder. */
function recentInList(fm) {
  if (fm._homeItems && !fm.isSearching) fm.fileList = fm._homeItems;
}

/** Puts a recent file into the selection or takes it out. */
function choose(fm, path, on) {
  recentInList(fm);
  if (on) fm.selectedPaths.add(path);
  else fm.selectedPaths.delete(path);
  fm.lastSelectedIndex = fm.fileList.findIndex((f) => f.path === path);
  fm.updateSelectionToolbar?.();
}

/**
 * Home's ticks follow the selection, wherever it changed (the bar's ✕, Select all, Esc); and the bar
 * offers Move, Bin and Share only when the person may change every file chosen, as in a folder they
 * may only read (each item's `can_write` from GET /api/fs/recent).
 * @param {any} fm
 */
export function markChosen(fm) {
  const box = mainPane(fm)?.querySelector(':scope > .fm-home');
  const chosen = fm.selectedPaths;
  if (box) {
    box.classList.toggle('fm-home-choosing', chosen.size > 0);
    for (const item of box.querySelectorAll('[data-rec-item]')) {
      const on = chosen.has(/** @type {HTMLElement} */ (item).dataset.recItem || '');
      item.classList.toggle('is-chosen', on);
      const tick = /** @type {HTMLInputElement | null} */ (item.querySelector('.fm-rec-tick'));
      if (tick) tick.checked = on;
    }
  }
  const items = (fm._homeItems || []).filter((f) => chosen.has(f.path));
  fm.canWrite = items.some((f) => f.can_write === false) ? false : null;
}

/** A finger held on a recent file selects it (the board FilesPhone); moving it scrolls instead. */
function holdToChoose(fm, box) {
  let timer = 0;
  let start = { x: 0, y: 0 };
  const stop = () => clearTimeout(timer);
  box.addEventListener('pointerdown', (e) => {
    fm._homePointer = e.pointerType;
    stop();
    const item = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest?.('[data-rec-item]'));
    if (!item || e.pointerType !== 'touch' || /** @type {HTMLElement} */ (e.target).closest('.fm-rec-tick-hit')) return;
    start = { x: e.clientX, y: e.clientY };
    timer = window.setTimeout(() => {
      fm._homeHeld = true; // the click that ends this press neither opens nor undoes it
      choose(fm, item.dataset.recItem || '', true);
    }, HOLD_MS);
  });
  box.addEventListener('pointermove', (e) => {
    if (Math.abs(e.clientX - start.x) > 10 || Math.abs(e.clientY - start.y) > 10) stop();
  });
  for (const type of ['pointerup', 'pointercancel']) box.addEventListener(type, stop);
  // a phone's own menu for the held finger would cover the selection
  box.addEventListener('contextmenu', (e) => {
    if (fm._homePointer === 'touch' && /** @type {HTMLElement} */ (e.target).closest?.('[data-rec-item]'))
      e.preventDefault();
  });
}

/** A recent file's click while choosing: a tap (or Ctrl/⌘-click) adds or takes it out; true when it did. */
function chooseByClick(fm, btn, e) {
  if (fm._homeHeld) {
    fm._homeHeld = false;
    return true;
  }
  const touch = fm._homePointer === 'touch';
  const toggle = e?.ctrlKey || e?.metaKey || (touch && fm.selectedPaths.size > 0);
  if (!toggle) return false;
  const path = String(btn.dataset.homePath || '');
  choose(fm, path, !fm.selectedPaths.has(path));
  return true;
}

/** A click on the page: a place or file opens; Edit, ✕ and See all do their part. */
function homeClick(fm, box, target, e = null) {
  const tick = /** @type {HTMLInputElement | null} */ (target.closest('[data-rec-tick]'));
  if (tick) {
    choose(fm, String(tick.dataset.recTick || ''), tick.checked);
    return;
  }
  const remove = /** @type {HTMLElement | null} */ (target.closest('[data-pin-remove]'));
  if (remove) {
    removeFavorite(String(remove.dataset.pinRemove || '')).then(() => fm.atHome && showHome(fm, true));
    return;
  }
  const kind = /** @type {HTMLElement | null} */ (target.closest('[data-home-kind]'));
  if (kind) {
    fm.pane.filters = { ...noFilters(), type: kind.dataset.homeKind || '', scope: 'everywhere' };
    renderFilterBar(fm, fm._onFilters);
    showFilterBar(fm);
    fm.liveSearch?.(0);
    return;
  }
  if (target.closest('[data-pins-edit]')) {
    const on = box.classList.toggle('fm-pins-editing');
    box.querySelector('[data-pins-edit]')?.setAttribute('aria-pressed', on ? 'true' : 'false');
    return;
  }
  if (target.closest('[data-recent-all]')) return fm.showRecent?.();
  const btn = /** @type {HTMLElement | null} */ (target.closest('[data-home-path]'));
  if (!btn || btn.hasAttribute('disabled') || box.classList.contains('fm-pins-editing')) return;
  const path = String(btn.dataset.homePath || '');
  if ('homeRecent' in btn.dataset) {
    if (!chooseByClick(fm, btn, e)) fm.showInFolder({ path });
  } else fm.loadPath(path);
}

/** "Drag a folder here": what is dropped on Pinned from Files' own list is pinned, by its path. */
function pinDrop(box) {
  box.addEventListener('dragover', (e) => {
    const zone = /** @type {HTMLElement} */ (e.target).closest?.('.fm-home-pinned');
    if (!zone || !e.dataTransfer?.types?.includes('application/json')) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
    zone.classList.add('fm-pin-over');
  });
  box.addEventListener('dragleave', (e) =>
    /** @type {HTMLElement} */ (e.target).closest?.('.fm-home-pinned')?.classList.remove('fm-pin-over')
  );
  box.addEventListener('drop', async (e) => {
    const zone = /** @type {HTMLElement} */ (e.target).closest?.('.fm-home-pinned');
    if (!zone) return;
    zone.classList.remove('fm-pin-over');
    let paths;
    try {
      paths = JSON.parse(e.dataTransfer?.getData('application/json') || '{}')?.paths || [];
    } catch {
      paths = [];
    }
    e.preventDefault();
    for (const p of Array.isArray(paths) ? paths : []) if (typeof p === 'string') await addFavorite(p);
  });
}

/** Draws the page into its own box in the main pane. */
function draw(fm, data) {
  const main = mainPane(fm);
  if (!main || !fm.atHome) return null;
  let box = /** @type {HTMLElement | null} */ (main.querySelector(':scope > .fm-home'));
  if (!box) {
    box = document.createElement('div');
    box.className = 'fm-home';
    box.setAttribute('role', 'region');
    box.setAttribute('aria-label', t('fmhome.home', 'Home'));
    box.tabIndex = -1;
    box.addEventListener('click', (e) => homeClick(fm, box, /** @type {HTMLElement} */ (e.target), e));
    holdToChoose(fm, box);
    pinDrop(box);
    main.append(box);
  }
  fm._homeData = data;
  fm._homeItems = (data.recent || []).slice(0, RECENT_SHOWN);
  recentInList(fm);
  box.innerHTML = homeHtml({ ...data, chosen: fm.selectedPaths });
  box.classList.toggle('fm-home-choosing', fm.selectedPaths.size > 0);
  watchSideScroll(/** @type {HTMLElement | null} */ (box.querySelector('.fm-home-pinned .fm-home-row')));
  return box;
}

/** Draws Home again from what it last showed (who can open a pinned folder arrived). */
export function redrawHome(fm) {
  return fm.atHome && fm._homeData ? draw(fm, fm._homeData) : null;
}

/** Write buttons wait for a folder: there is nowhere to put a new folder on Home. Upload puts the
 *  files into My files (filescv-a), where the person has one. */
function writeButtonsOff(fm) {
  const why = t('fmhome.pick_folder', 'Open a folder to add files there');
  const mine = Boolean(getPlaces()?.home?.path);
  for (const btn of [fm.uploadBtn, fm.newFolderBtn, fm.mobileFab]) {
    if (!btn) continue;
    const off = !(mine && btn === fm.uploadBtn);
    btn.disabled = off;
    btn.setAttribute('aria-disabled', off ? 'true' : 'false');
    btn.title = off ? why : t('fmhome.upload_mine', 'Upload into My files');
  }
}

/**
 * Shows Home in this window's pane: a place in its history like a folder, so Back returns to it.
 * @param {any} fm the window
 * @param {boolean} [isNavigatingHistory]
 */
export async function showHome(fm, isNavigatingHistory = false) {
  fm.abortController?.abort();
  fm.searchAbortController?.abort();
  clearTimeout(fm._liveTimer);
  fm.atHome = true;
  fm.windowEl?.classList.add('fm-at-home-win'); // the header shows "Home" large, with no folder menu
  fm.syncPhoneHeader?.();
  fm.currentPath = FM_HOME; // nothing pastes, drops or uploads into a folder out of sight
  mainPane(fm)?.classList.add('fm-at-home');
  if (!isNavigatingHistory) fm.pane.visit(FM_HOME);
  fm.isSearching = false;
  fm._serverSearch = null;
  if (fm.searchInput) fm.searchInput.value = '';
  fm.searchQuery = '';
  // Home searches everywhere (the index only, so no drive wakes): it has no folder to search in
  if (fm.pane) fm.pane.filters = { ...noFilters(), scope: 'everywhere' };
  fm.filterBar?.replaceChildren();
  showFilterBar(fm);
  placeNote(fm, null);
  fm.fileList = [];
  fm.pane.resetSelection();
  fm.updateSelectionToolbar?.();
  writeButtonsOff(fm);
  fm.updateNavButtons?.();
  if (fm.upBtn) fm.upBtn.disabled = true;
  if (fm.pathInput) fm.pathInput.value = '';
  if (fm.titleFolderSpan) fm.titleFolderSpan.textContent = `— ${t('fmhome.home', 'Home')}`;
  fm.renderBreadcrumbs?.();
  fm.sidebarTree?.updateActive(fm.currentPath);
  fm.canWrite = null; // what is chosen on Home says it (markChosen)
  const seq = (fm._homeSeq = (fm._homeSeq || 0) + 1);
  const cachedRecent = readSwr('fm:recent')?.data;
  const cachedKinds = onPhone() ? readSwr('fm:kinds')?.data : null;
  const data = {
    places: getPlaces(),
    pinned: favorites(),
    recent: Array.isArray(cachedRecent) ? cachedRecent.slice(0, RECENT_SHOWN) : /** @type {any[] | null} */ (null),
    kinds: cachedKinds || null,
  };
  const initialBox = draw(fm, data);
  const [roots, pinned, recent, kinds] = await Promise.all([
    api.get('/api/fs/roots', { ttlMs: 15000 }).catch(() => null),
    loadFavorites().catch(() => favorites()),
    loadRecent((url, o) => api.get(url, o), {}, RECENT_SHOWN).catch(() => []),
    // the kind tiles are a phone's: a computer's Home asks for no counts
    onPhone() ? api.get('/api/fs/kinds', { ttlMs: KINDS_TTL_MS }).catch(() => null) : null,
  ]);
  if (!fm.atHome || fm._homeSeq !== seq) return initialBox;
  if (roots && typeof roots === 'object') setPlaces(roots);
  writeSwr('fm:recent', recent || []);
  if (kinds) writeSwr('fm:kinds', kinds);
  writeButtonsOff(fm); // My files is known now: Upload goes there
  const nextData = { places: getPlaces(), pinned: pinned || [], recent: recent || [], kinds };
  if (fm._homeData && isSwrSame(fm._homeData, nextData)) return initialBox;
  return draw(fm, nextData);
}

/** Leaves Home for a folder: the list comes back. */
export function leaveHome(fm) {
  if (!fm.atHome) return;
  fm.atHome = false;
  fm._homeItems = null;
  fm.windowEl?.classList.remove('fm-at-home-win');
  const main = mainPane(fm);
  main?.classList.remove('fm-at-home');
  main?.querySelector(':scope > .fm-home')?.remove();
}
