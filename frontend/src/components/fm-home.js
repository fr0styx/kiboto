/**
 * Files' Home page (filesui-a), where a new window starts: what the person pinned, what they opened
 * lately, the folders shared with them and the places with their free space. It is drawn from what
 * the server already holds in memory (the pinned list, the recent list, the places with their last
 * reading): nothing on this page wakes a drive. A sleeping place says so before it is clicked.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import { favorites, loadFavorites } from './fm-favorites.js';
import { actionWord, loadRecent, placeNote } from './fm-recent.js';
import { FM_HOME, asleepMark, freeText, getPlaces, setPlaces } from './fm-places.js';
import { relativeDate } from './fm-kinds.js';
import { watchSideScroll } from '../side-scroll.js';

const RECENT_SHOWN = 8;

/** The main pane of a window (the left one in split view). */
function mainPane(fm) {
  return /** @type {HTMLElement | null} */ (fm.viewport?.closest('.fm-main-pane') || null);
}

/** A button on the Home page that opens `path` (or runs `onOpen`). */
function tile(icon, name, sub, path, extra = '') {
  return `<button type="button" class="fm-home-tile" data-home-path="${escapeHtml(path)}"${extra}>
      <span class="fm-home-icon" aria-hidden="true">${icon}</span>
      <span class="fm-home-text"><span class="fm-home-name">${escapeHtml(name)}</span>${sub ? `<span class="fm-home-sub">${sub}</span>` : ''}</span>
    </button>`;
}

function section(cls, title, body, empty, note = '') {
  // the tiles sit in a row of their own: on a phone, Pinned scrolls sideways with an arrow (filesui-c)
  return `<section class="fm-home-section ${cls}" aria-label="${escapeHtml(title)}">
      <h3 class="fm-home-title">${escapeHtml(title)}</h3>${note ? `<p class="fm-home-title-note">${escapeHtml(note)}</p>` : ''}
      ${body ? `<div class="fm-home-row">${body}</div>` : `<p class="fm-home-empty">${escapeHtml(empty)}</p>`}
    </section>`;
}

/** What was done with a recent file and when: "Opened · Today, 14:02". */
function recentSub(r) {
  return escapeHtml([actionWord(r._recent), relativeDate(r.mtime)].filter(Boolean).join(' · '));
}

/** Free space and a sleep mark for a place's tile. */
function placeSub(place) {
  const free = freeText(place);
  return `${free ? escapeHtml(free) : ''}${asleepMark(place)}`;
}

/**
 * The page's markup from what is known now.
 * @param {{ places: any, pinned: any[], recent: any[] | null }} data
 */
export function homeHtml({ places, pinned, recent }) {
  const pins = pinned
    .map((f) => tile('📌', f.name, asleepMark(f), f.path, f.available === false ? ' disabled' : ''))
    .join('');
  const recents =
    recent === null
      ? `<p class="fm-home-empty" role="status">${escapeHtml(t('fmhome.loading', 'Loading…'))}</p>`
      : recent
          .slice(0, RECENT_SHOWN)
          .map((r) => tile(r.is_dir ? '📁' : '📄', r.name, recentSub(r), r.path, ' data-home-recent'))
          .join('');
  const shared = (places?.shared || []).map((s) => tile('👥', s.name, '', s.path)).join('');
  const storage = [
    places?.home ? tile('👤', t('fmhome.my_files', 'My files'), placeSub(places.home), places.home.path) : '',
    places?.array ? tile('📁', t('fm.place_shares', 'Shared folders'), placeSub(places.array), places.array.path) : '',
    ...(places?.pools || []).map((p) => tile(p.type === 'disk' ? '💽' : '⚡', p.name, placeSub(p), p.path)),
  ].join('');
  return `<div class="fm-home-head">
      <h2 class="fm-home-heading">${escapeHtml(t('fmhome.home', 'Home'))}</h2>
      <p class="fm-home-note">${escapeHtml(t('fmhome.no_wake', 'Nothing on this page wakes a drive.'))}</p>
    </div>
    ${section('fm-home-pinned', t('fmside.pinned', 'Pinned'), pins, t('fmhome.no_pins', 'Pin a folder from its right-click menu to find it here.'))}
    ${section('fm-home-recent', t('fmrec.recent', 'Recent'), recents, t('fmrec.empty', 'Nothing yet: files you open, upload or change show up here.'), t('fmphone.from_memory', 'From memory · wakes no drive'))}
    ${shared ? section('fm-home-shared', t('fmhome.shared_with_me', 'Shared with me'), shared, '') : ''}
    ${section('fm-home-storage', t('fmside.storage', 'Storage'), storage, t('fmhome.no_places', 'No storage places yet.'))}`;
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
    box.addEventListener('click', (e) => {
      const btn = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-home-path]'));
      if (!btn || btn.hasAttribute('disabled')) return;
      const path = String(btn.dataset.homePath || '');
      if ('homeRecent' in btn.dataset) fm.showInFolder({ path });
      else fm.loadPath(path);
    });
    main.append(box);
  }
  box.innerHTML = homeHtml(data);
  watchSideScroll(/** @type {HTMLElement | null} */ (box.querySelector('.fm-home-pinned > .fm-home-row')));
  return box;
}

/** Write buttons wait for a folder: there is nowhere to put a file on Home. */
function writeButtonsOff(fm) {
  const why = t('fmhome.pick_folder', 'Open a folder to add files there');
  for (const btn of [fm.uploadBtn, fm.newFolderBtn, fm.mobileFab]) {
    if (!btn) continue;
    btn.disabled = true;
    btn.setAttribute('aria-disabled', 'true');
    btn.title = why;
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
  fm.currentPath = FM_HOME; // nothing pastes, drops or uploads into a folder out of sight
  mainPane(fm)?.classList.add('fm-at-home');
  if (!isNavigatingHistory) fm.pane.visit(FM_HOME);
  fm.isSearching = false;
  fm._serverSearch = null;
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
  return draw(fm, { places: getPlaces(), pinned: pinned || [], recent: recent || [] });
}

/** Leaves Home for a folder: the list comes back. */
export function leaveHome(fm) {
  if (!fm.atHome) return;
  fm.atHome = false;
  const main = mainPane(fm);
  main?.classList.remove('fm-at-home');
  main?.querySelector(':scope > .fm-home')?.remove();
}
