/**
 * Files' Home page (filesui-a), where a new window starts: what the person pinned, what they opened
 * lately, the folders shared with them and the places with their free space. It is drawn from what
 * the server already holds in memory (the pinned list, the recent list, the places with their last
 * reading): nothing on this page wakes a drive. A sleeping place says so before it is clicked.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { formatBytes } from '../format.js';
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

/** A pinned folder: its picture, its name, where it is and who can open it (the board's tile). */
function pinTile(f, i) {
  const who = whoShort(f.path);
  const lock = who && onlyYou(f.path);
  return html`<button type="button" class="fm-home-tile fm-pin-tile" data-home-path="${f.path}" data-tint="${i % 5}"${raw(f.available === false ? ' disabled' : '')}>
      <span class="fm-pin-icon">${homeIcon('folder', 20)}</span>
      <span class="fm-home-text"><span class="fm-home-name">${f.name}</span>
        <span class="fm-home-sub">${wherePath(parentOf(f.path))}</span>
        ${who ? html`<span class="fm-home-sub fm-pin-who">${homeIcon(lock ? 'lock' : 'people', 12)}${who}</span>` : ''}${raw(asleepMark(f))}</span>
      <span class="fm-pin-remove" data-pin-remove="${f.path}" role="button" tabindex="-1" aria-label="${t('fm.fav_remove', 'Remove from favorites')}: ${f.name}">✕</span>
    </button>`;
}

/** A recent file as a card: a picture where one can be had without waking a drive, else its kind. */
function recentCard(r) {
  const kind = kindOf(r);
  const asleep = asleepAt(r.path);
  const always = filesChoices().thumbs === 'always'; // the person lets a picture wake its drive
  const pic = !r.is_dir && thumbKind(r.name) && wantsPicture(r) && (always || !asleep);
  const icon = html`<span class="fm-rec-kind fm-kind-${kind}">${raw(kindIcon(kind, 30))}</span>`;
  const preview = pic
    ? html`<img src="${thumbUrl(r.path, null, always)}" class="fm-rec-img" loading="lazy" decoding="async" alt="" data-img-fallback="hide-show-next:flex" /><span class="fm-rec-icon fm-start-hidden">${icon}</span>`
    : html`<span class="fm-rec-icon">${icon}${asleep && thumbKind(r.name) ? html`<span class="fm-rec-wait">${t('fmhome.pic_wakes', 'Picture comes when its drive wakes')}</span>` : ''}</span>`;
  const when = [relativeDate(r.mtime), folderLabel(parentOf(r.path))].filter(Boolean).join(' · ');
  return html`<button type="button" class="fm-home-tile fm-rec-card" data-home-path="${r.path}" data-home-recent title="${actionWord(r._recent)}">
      <span class="fm-rec-pic" data-kind="${kind}">${preview}</span>
      <span class="fm-home-text"><span class="fm-home-name">${r.name}</span><span class="fm-home-sub">${when}</span></span>
    </button>`;
}

/** The phone's four kinds (the board FilesPhone): a search of everything known of that kind, from the
 *  index only (no drive wakes), and the Downloads folder where the NAS has one. No counts: nothing
 *  counts the index by kind yet, and a number is never made up. */
function kindTiles(places) {
  const tile = (kind, icon, label) =>
    html`<button type="button" class="fm-home-tile fm-kind-tile" data-home-kind="${kind}"><span class="fm-kind-tile-icon">${raw(sideIcon(icon, 18))}</span><span class="fm-home-name">${label}</span></button>`;
  const dl = (places?.special || []).find((s) => s.icon === 'downloads');
  return html`<section class="fm-home-section fm-home-kinds" aria-label="${t('fmphone.kinds', 'Find by kind')}" data-i18n-aria-label="fmphone.kinds">
      <div class="fm-kind-grid">
        ${tile('photo', 'photo', t('space.kind_photo', 'Photos'))}${tile('video', 'film', t('space.kind_video', 'Videos'))}${tile('document', 'doc', t('space.kind_document', 'Documents'))}
        ${dl ? html`<button type="button" class="fm-home-tile fm-kind-tile" data-home-path="${dl.path}"><span class="fm-kind-tile-icon">${raw(sideIcon('download', 18))}</span><span class="fm-home-name">${t('catalog.cat_downloads', 'Downloads')}</span></button>` : ''}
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

/** The note beside Recent: the board's sentence, shorter on a phone (the board FilesPhone). */
function memoryNote() {
  const phone = document.body.classList.contains('phone-shell') || document.body.classList.contains('mobile-mode');
  return phone
    ? t('fmphone.from_memory', 'From memory · wakes no drive')
    : t('fmhome.from_memory', 'From Kiboto’s memory. Nothing on this page wakes a drive.');
}

/**
 * The page's markup from what is known now (the board FilesHome): Pinned, Recent and Shared with me
 * on the left, Storage on the right.
 * @param {{ places: any, pinned: any[], recent: any[] | null }} data
 */
export function homeHtml({ places, pinned, recent }) {
  const pins = pinned.slice(0, PINS_SHOWN).map(pinTile);
  const recents =
    recent === null
      ? html`<p class="fm-home-empty" role="status">${t('fmhome.loading', 'Loading…')}</p>`
      : recent.length
        ? html`<div class="fm-home-row fm-rec-grid">${recent.slice(0, RECENT_SHOWN).map(recentCard)}</div>`
        : html`<p class="fm-home-empty">${t('fmrec.empty', 'Nothing yet: files you open, upload or change show up here.')}</p>`;
  const shared = (places?.shared || []).map(sharedRow);
  const edit = pinned.length
    ? html`<button type="button" class="fm-home-link" data-pins-edit aria-pressed="false">${t('fmhome.edit', 'Edit')}</button>`
    : '';
  const seeAll = html`<button type="button" class="fm-home-link" data-recent-all>${t('fmhome.see_all', 'See all')}</button>`;
  const pinnedPart = section(
    'fm-home-pinned',
    t('fmside.pinned', 'Pinned'),
    t('fmhome.pin_hint', 'Drag a folder here, or right-click › Pin'),
    pins.length
      ? html`<div class="fm-home-row fm-pin-grid">${pins}</div>`
      : html`<p class="fm-home-empty fm-pin-drop">${t('fmhome.no_pins', 'Pin a folder from its right-click menu to find it here.')}</p>`,
    edit
  );
  return html`${kindTiles(places)}${pinnedPart}
    <div class="fm-home-main">
      ${section('fm-home-recent', t('fmrec.recent', 'Recent'), html`${homeIcon('moon', 12)}${memoryNote()}`, recents, seeAll)}
      ${shared.length ? section('fm-home-shared', t('fmhome.shared_with_me', 'Shared with me'), t('fmhome.shared_note', 'Folders people at home opened to you'), html`<div class="fm-shared-list">${shared}</div>`) : ''}
    </div>
    <aside class="fm-home-side">
      ${section('fm-home-storage', t('fmside.storage', 'Storage'), t('fmhome.last_reading', 'Free space from the last reading'), html`<div class="fm-store-list">${storageCards(places)}</div>`)}
    </aside>`;
}

/** A click on the page: a place or file opens; Edit, ✕ and See all do their part. */
function homeClick(fm, box, target) {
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
  if ('homeRecent' in btn.dataset) fm.showInFolder({ path });
  else fm.loadPath(path);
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
    box.addEventListener('click', (e) => homeClick(fm, box, /** @type {HTMLElement} */ (e.target)));
    pinDrop(box);
    main.append(box);
  }
  fm._homeData = data;
  box.innerHTML = homeHtml(data);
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
  const data = { places: getPlaces(), pinned: favorites(), recent: /** @type {any[] | null} */ (null) };
  draw(fm, data);
  const [roots, pinned, recent] = await Promise.all([
    api.get('/api/fs/roots', { ttlMs: 15000 }).catch(() => null),
    loadFavorites().catch(() => favorites()),
    loadRecent((url, o) => api.get(url, o), {}, RECENT_SHOWN).catch(() => []),
  ]);
  if (roots && typeof roots === 'object') setPlaces(roots);
  if (fm.atHome) writeButtonsOff(fm); // My files is known now: Upload goes there
  return draw(fm, { places: getPlaces(), pinned: pinned || [], recent: recent || [] });
}

/** Leaves Home for a folder: the list comes back. */
export function leaveHome(fm) {
  if (!fm.atHome) return;
  fm.atHome = false;
  fm.windowEl?.classList.remove('fm-at-home-win');
  const main = mainPane(fm);
  main?.classList.remove('fm-at-home');
  main?.querySelector(':scope > .fm-home')?.remove();
}
