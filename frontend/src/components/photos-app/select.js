// Photos' selection: the Select button (or a tile's circle, Ctrl/⌘-click, a long press on a phone)
// starts it; a click then ticks a photo, Shift-click ticks the range from the last one, a day's circle
// ticks the day, and Escape (or ✕) leaves. A bar at the bottom says how many and offers what Photos
// can already do with several photos: add them to a shared album, mark them as favourites, a share
// link (one photo, as File Explorer makes it), download, and move to the Recycle Bin. The server
// checks each of them as it always does; a photo on a sleeping drive asks first where the file is
// touched (favourite, download, delete, share link), because that wakes the drive.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showConfirmToast, showDangerConfirm, showToast } from '../../toast.js';
import { downloadUrl, errorText, photosApi } from './api.js';
import { tvWords } from './later-words.js';
import { askPairDelete, pathsFor } from './raw-pair.js';

/**
 * @typedef {import('./grid.js').Photo} Photo
 * @typedef {{overview: () => any, changed: () => void, refresh: (why: string) => void, openShared: () => void}} Hooks
 */

/** What is selected now: `chosen` is null while not selecting; `photos` keeps each ticked photo. */
export const SEL = {
  /** @type {Set<string>|null} */ chosen: null,
  /** @type {Map<string, Photo>} */ photos: new Map(),
  anchor: '', // the photo a Shift-click ticks from
};

/** @type {Hooks} */
let hooks = { overview: () => null, changed: () => {}, refresh: (_why) => {}, openShared: () => {} };

/** What the bar and the views call back (photos-app.js). */
export function useHooks(/** @type {Partial<Hooks>} */ h) {
  hooks = { ...hooks, ...h };
}

/** The overview and the redraw, for the viewer (viewer.js): what this person may do, and the view
 *  drawn again after the viewer changed photos. */
export const appHooks = () => ({ overview: hooks.overview, refresh: hooks.refresh });

export const selecting = () => SEL.chosen !== null;

/** Starts selecting (nothing ticked yet). */
export function startSelect() {
  if (SEL.chosen) return;
  SEL.chosen = new Set();
  SEL.photos = new Map();
  SEL.anchor = '';
  hooks.changed();
}

/** Leaves selecting: every tick goes. */
export function stopSelect() {
  if (!SEL.chosen) return;
  SEL.chosen = null;
  SEL.photos = new Map();
  SEL.anchor = '';
  hooks.changed();
}

/** Ticks (or unticks) these photos. */
export function mark(/** @type {Photo[]} */ list, /** @type {boolean} */ on) {
  if (!SEL.chosen) return;
  for (const p of list) {
    if (on) {
      SEL.chosen.add(p.path);
      SEL.photos.set(p.path, p);
    } else {
      SEL.chosen.delete(p.path);
      SEL.photos.delete(p.path);
    }
  }
  hooks.changed();
}

/**
 * A click on photo i of `list` while selecting (or one that starts it: Ctrl/⌘, the tile's circle,
 * a long press). Returns whether the click was a selection, not an open.
 * @param {Photo[]} list @param {number} i @param {{shiftKey?: boolean, ctrlKey?: boolean, metaKey?: boolean}} e
 */
export function chooseClick(list, i, e, start = false) {
  const p = list[i];
  if (!p) return false;
  if (!SEL.chosen) {
    if (!start && !e.ctrlKey && !e.metaKey) return false;
    startSelect();
  }
  const chosen = /** @type {Set<string>} */ (SEL.chosen);
  const from = e.shiftKey && SEL.anchor ? list.findIndex((x) => x.path === SEL.anchor) : -1;
  if (from >= 0) {
    mark(list.slice(Math.min(from, i), Math.max(from, i) + 1), true);
    return true;
  }
  mark([p], !chosen.has(p.path));
  SEL.anchor = p.path;
  return true;
}

/** A day's circle: ticks every photo of the day, or unticks them when all were ticked. */
export function chooseDay(/** @type {Photo[]} */ items) {
  if (!items.length) return;
  if (!SEL.chosen) startSelect();
  const all = items.every((p) => SEL.chosen?.has(p.path));
  mark(items, !all);
}

const act = (
  /** @type {string} */ id,
  /** @type {string} */ ic,
  /** @type {string} */ words,
  /** @type {string} */ why
) =>
  html`<button type="button" class="pa-sel-act" data-sel-act="${id}" title="${why || words}" ${why ? 'disabled' : ''}><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${ic}" /></svg><span>${words}</span></button>`;

/** The bar's markup for `n` photos ticked, with the actions this person has. */
export function barHtml(/** @type {number} */ n, /** @type {any} */ ov) {
  const none = n ? '' : t('phb.sel_none', 'Select photos first.');
  const guest = ov?.can_album === false;
  const one = n === 1 ? '' : t('phb.sel_link_one', 'A share link is made for one photo at a time.');
  return html`<span class="pa-sel-count" role="status" aria-live="polite">${t('phb.sel_count', '{n} selected', { n })}</span>
    <div class="pa-sel-acts">
      ${guest ? '' : act('album', 'plus', t('phb.sel_album', 'Add to album'), none)}
      ${guest ? '' : act('fav', 'star', t('phb.sel_fav', 'Favourite'), none)}
      ${ov?.can_link ? act('link', 'link', t('phb.sel_link', 'Share link'), none || one) : ''}
      ${ov?.cast ? act('tv', 'tv', tvWords(), none) : ''}
      ${act('download', 'download', t('phb.sel_download', 'Download'), none)}
      ${guest ? '' : act('bin', 'trash-2', t('phb.sel_bin', 'Move to Trash'), none)}
    </div>
    <div class="pa-sel-menu" role="menu" data-sel-menu hidden></div>
    <button type="button" class="pa-icon-btn pa-sel-close" data-sel-close data-i18n-title="phb.sel_leave" data-i18n-aria-label="phb.sel_leave" title="${t('phb.sel_leave', 'Leave selection')}"
      aria-label="${t('phb.sel_leave', 'Leave selection')}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-x" /></svg></button>`;
}

/** Builds the mobile bottom-sheet actions for the currently selected photos (SVG #zi-* icons). */
export async function openSelectActionsSheet(/** @type {HTMLElement} */ bar) {
  const list = ticked();
  if (!list.length) return;
  const ov = hooks.overview() || {};
  const guest = ov.can_album === false;
  const n = list.length;
  /** @type {Array<{id: string, label: string, iconHref: string, destructive?: boolean, onClick: () => void}>} */
  const items = [];
  if (!guest) {
    items.push({
      id: 'album',
      label: t('phb.sel_album', 'Add to album'),
      iconHref: '/zi-sprite.svg#zi-plus',
      onClick: () => runAction('album', bar),
    });
    items.push({
      id: 'fav',
      label: t('phb.sel_fav', 'Favourite'),
      iconHref: '/zi-sprite.svg#zi-star',
      onClick: () => runAction('fav', bar),
    });
  }
  if (ov.can_link && n === 1) {
    items.push({
      id: 'link',
      label: t('phb.sel_link', 'Share link'),
      iconHref: '/zi-sprite.svg#zi-link',
      onClick: () => runAction('link', bar),
    });
  }
  if (ov.cast) {
    items.push({
      id: 'tv',
      label: tvWords(),
      iconHref: '/zi-sprite.svg#zi-tv',
      onClick: () => runAction('tv', bar),
    });
  }
  items.push({
    id: 'download',
    label: t('phb.sel_download', 'Download'),
    iconHref: '/zi-sprite.svg#zi-download',
    onClick: () => runAction('download', bar),
  });
  if (!guest) {
    items.push({
      id: 'bin',
      label: t('phb.sel_bin', 'Move to Trash'),
      iconHref: '/zi-sprite.svg#zi-trash-2',
      destructive: true,
      onClick: () => runAction('bin', bar),
    });
  }
  const { openMobileSheet } = await import('../../mobile-sheet.js');
  openMobileSheet({
    title: t('phb.sel_count', '{n} selected', { n }),
    items,
  });
}

/** The bar at the bottom: shown while selecting. Built once; then only its count and its buttons'
 *  state change, so the count stays one live region that screen readers follow. */
export function drawBar(/** @type {HTMLElement|null} */ bar) {
  if (!bar) return;
  bar.hidden = !SEL.chosen;
  if (!SEL.chosen) {
    bar.innerHTML = '';
    return;
  }
  const n = SEL.chosen.size;
  const isPhone = document.body.classList.contains('phone-shell');
  if (isPhone) {
    if (!bar.querySelector('[data-sel-sheet]')) {
      bar.innerHTML =
        String(html`<span class="pa-sel-count" role="status" aria-live="polite">${t('phb.sel_count', '{n} selected', { n })}</span>
        <div class="pa-sel-acts pa-sel-phone-acts">
          <button type="button" class="pa-sel-act pa-sel-sheet-btn" data-sel-sheet title="${n ? t('phb.sel_actions', 'Actions') : t('phb.sel_none', 'Select photos first.')}" ${n ? '' : 'disabled'}><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-sliders-horizontal" /></svg><span>${t('phb.sel_actions', 'Actions')}</span></button>
        </div>
        <button type="button" class="pa-icon-btn pa-sel-close" data-sel-close data-i18n-title="phb.sel_leave" data-i18n-aria-label="phb.sel_leave" title="${t('phb.sel_leave', 'Leave selection')}"
          aria-label="${t('phb.sel_leave', 'Leave selection')}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-x" /></svg></button>`);
      bar.querySelector('[data-sel-close]')?.addEventListener('click', () => stopSelect());
      bar.querySelector('[data-sel-sheet]')?.addEventListener('click', () => openSelectActionsSheet(bar));
      return;
    }
    const countEl = /** @type {HTMLElement|null} */ (bar.querySelector('.pa-sel-count'));
    if (countEl) countEl.textContent = t('phb.sel_count', '{n} selected', { n });
    const sheetBtn = /** @type {HTMLButtonElement|null} */ (bar.querySelector('[data-sel-sheet]'));
    if (sheetBtn) {
      sheetBtn.disabled = !n;
      sheetBtn.setAttribute('title', n ? t('phb.sel_actions', 'Actions') : t('phb.sel_none', 'Select photos first.'));
    }
    return;
  }
  if (!bar.querySelector('[data-sel-close]') || bar.querySelector('[data-sel-sheet]')) {
    bar.innerHTML = String(barHtml(n, hooks.overview()));
    bar.querySelector('[data-sel-close]')?.addEventListener('click', () => stopSelect());
    bar
      .querySelectorAll('[data-sel-act]')
      .forEach((b) =>
        b.addEventListener('click', () => runAction(/** @type {HTMLElement} */ (b).dataset.selAct || '', bar))
      );
    return;
  }
  const fresh = document.createElement('div');
  fresh.innerHTML = String(barHtml(n, hooks.overview()));
  /** @type {HTMLElement} */ (bar.querySelector('.pa-sel-count')).textContent =
    fresh.querySelector('.pa-sel-count')?.textContent || '';
  bar.querySelectorAll('[data-sel-act]').forEach((b) => {
    const now = /** @type {HTMLButtonElement|null} */ (
      fresh.querySelector(`[data-sel-act="${/** @type {HTMLElement} */ (b).dataset.selAct}"]`)
    );
    /** @type {HTMLButtonElement} */ (b).disabled = Boolean(now?.disabled);
    b.setAttribute('title', now?.getAttribute('title') || '');
  });
}

const ticked = () => [...SEL.photos.values()];

/** Play on TV (cast-slides.js, loaded when used): a slideshow of these photos, asked first which TV. */
export function playOnTv(/** @type {string[]} */ paths, title = '') {
  const host = document.getElementById('photos-window') || document.body;
  return import('./cast-slides.js').then((m) => m.playOnTv(paths, { title, host }));
}

/** Asks first when a ticked photo is on a sleeping drive, since the action wakes it. */
function awake(/** @type {Photo[]} */ list, /** @type {() => void} */ go) {
  const asleep = list.filter((p) => p.asleep).length;
  if (!asleep) return go();
  showConfirmToast(
    t('photos.asleep_title', 'This drive is asleep'),
    t('phb.sel_wakes', 'Photos asleep: {n}. This wakes their drive. Go on?', { n: asleep }),
    () => go(),
    null,
    { okText: t('photos.asleep_wake', 'Wake and open') }
  );
  return undefined;
}

/** One of the bar's actions on the ticked photos. */
export async function runAction(/** @type {string} */ id, /** @type {HTMLElement} */ bar) {
  const list = ticked();
  if (!list.length) return null;
  const paths = list.map((p) => p.path);
  if (id === 'album') return albumMenu(bar, paths);
  if (id === 'link') {
    const [first] = list; // the sheet reads the photo's file: asked first on a sleeping drive (A11-QA-24)
    return awake([first], () =>
      import('../file-manager.js').then((fm) => fm.openShareLinkModal(first.path, first.name))
    );
  }
  if (id === 'download') return awake(list, () => window.open(downloadUrl(paths), '_blank'));
  if (id === 'tv') return playOnTv(paths).then((show) => (show ? stopSelect() : null));
  if (id === 'fav') return awake(list, () => favourite(paths));
  if (id === 'bin' && list.some((p) => p.raw)) return binPairs(list, bar);
  if (id === 'bin')
    return showDangerConfirm(
      t('phb.sel_bin_title', 'Move to Trash?'),
      t('phb.sel_bin_text', 'Photos: {n}. They go to the Trash of their folder, where they can be restored.', {
        n: paths.length,
      }),
      () => awake(list, () => toBin(paths))
    );
  return null;
}

/** Ticked photos kept as RAW + JPEG pairs: asks which of their files go (Both by default). */
async function binPairs(/** @type {Photo[]} */ list, /** @type {HTMLElement} */ bar) {
  const host = /** @type {HTMLElement} */ (bar.closest('#photos-window') || document.body);
  const choice = await askPairDelete(list, host);
  if (choice) await awake(list, () => toBin(pathsFor(list, choice)));
  return null;
}

/** Marks the ticked photos as favourites, one after another; says how many could not be. */
export async function favourite(/** @type {string[]} */ paths) {
  let failed = 0;
  for (const p of paths) {
    try {
      await photosApi.favourite(p, true);
    } catch {
      failed += 1;
    }
  }
  const done = paths.length - failed;
  if (done) showToast(t('phb.sel_faved', 'Marked as favourites: {n}', { n: done }), 'success');
  if (failed) showToast(t('phb.sel_failed', 'Photos that could not be changed: {n}', { n: failed }), 'warn');
  stopSelect();
  hooks.refresh('fav');
}

/** Moves the ticked photos to the Recycle Bin; every refusal is counted. */
export async function toBin(/** @type {string[]} */ paths) {
  let res;
  try {
    res = await photosApi.toBin(paths);
  } catch (err) {
    showToast(errorText(err), 'error');
    return;
  }
  const results = Array.isArray(res?.results) ? res.results : [];
  const refused = results.filter((/** @type {any} */ r) => !r?.ok);
  const failed = refused.length;
  const done = results.length ? results.length - failed : paths.length;
  if (done) showToast(t('phb.sel_binned', 'Moved to Trash: {n}', { n: done }), 'success');
  // each file's rights are checked on its own: the first refusal says why, in plain words
  const first = refused[0] || null;
  const own = typeof first?.detail === 'string' ? first.detail : '';
  const why = first?.text?.msg_key ? t(first.text.msg_key, own, first.text.params || {}) : own;
  if (failed && why)
    showToast(
      t('rawp.bin_refused', 'Photos that could not be changed: {n}. {reason}', { n: failed, reason: why }),
      'warn'
    );
  else if (failed) showToast(t('phb.sel_failed', 'Photos that could not be changed: {n}', { n: failed }), 'warn');
  stopSelect();
  hooks.refresh('bin');
}

/** The albums the ticked photos can go to (the person's shared albums), as a small menu. */
async function albumMenu(/** @type {HTMLElement} */ bar, /** @type {string[]} */ paths) {
  const isPhone = document.body.classList.contains('phone-shell');
  const menu = /** @type {HTMLElement|null} */ (bar.querySelector('[data-sel-menu]'));
  if (!isPhone && menu && !menu.hidden) {
    menu.hidden = true;
    return null;
  }
  /** @type {any[]} */ let albums;
  try {
    albums = (await photosApi.shared())?.albums || [];
  } catch (err) {
    showToast(errorText(err), 'error');
    return null;
  }
  if (isPhone || !menu) {
    const { openMobileSheet } = await import('../../mobile-sheet.js');
    const items = albums.length
      ? albums.map((/** @type {any} */ a) => ({
          id: String(a.id),
          label: a.title,
          iconHref: '/zi-sprite.svg#zi-image',
          onClick: async () => {
            try {
              const res = await photosApi.addToShared(String(a.id), paths);
              const n = res?.added?.length || 0;
              showToast(t('photos.added', '{n, plural, one {# photo added} other {# photos added}}', { n }), 'success');
              const skipped = res?.skipped?.length || 0;
              if (skipped)
                showToast(
                  t('phb.sel_skipped', 'Photos not added (already there, or not yours to add): {n}', { n: skipped }),
                  'warn'
                );
              stopSelect();
            } catch (err) {
              showToast(errorText(err), 'error');
            }
          },
        }))
      : [
          {
            id: 'shared',
            label: t('photos.nav_shared', 'Shared albums'),
            subtitle: t('phb.sel_no_albums', 'No shared albums yet. Make one in Shared albums first.'),
            iconHref: '/zi-sprite.svg#zi-plus',
            onClick: () => {
              stopSelect();
              hooks.openShared();
            },
          },
        ];
    openMobileSheet({ title: t('phb.sel_album', 'Add to album'), items });
    return albums;
  }
  menu.innerHTML = String(
    albums.length
      ? html`${albums.map(
          (/** @type {any} */ a) =>
            html`<button type="button" class="pa-vmenu-item" role="menuitem" data-album="${a.id}">${a.title}</button>`
        )}`
      : html`<p class="pa-note">${t('phb.sel_no_albums', 'No shared albums yet. Make one in Shared albums first.')}</p>
          <button type="button" class="pa-vmenu-item" role="menuitem" data-album-new>${t('photos.nav_shared', 'Shared albums')}</button>`
  );
  menu.hidden = false;
  /** @type {HTMLElement|null} */ (menu.querySelector('[role="menuitem"]'))?.focus();
  menu.querySelector('[data-album-new]')?.addEventListener('click', () => {
    stopSelect();
    hooks.openShared();
  });
  menu.querySelectorAll('[data-album]').forEach((b) =>
    b.addEventListener('click', async () => {
      menu.hidden = true;
      try {
        const res = await photosApi.addToShared(/** @type {HTMLElement} */ (b).dataset.album || '', paths);
        const n = res?.added?.length || 0;
        showToast(t('photos.added', '{n, plural, one {# photo added} other {# photos added}}', { n }), 'success');
        const skipped = res?.skipped?.length || 0;
        if (skipped)
          showToast(
            t('phb.sel_skipped', 'Photos not added (already there, or not yours to add): {n}', { n: skipped }),
            'warn'
          );
        stopSelect();
      } catch (err) {
        showToast(errorText(err), 'error');
      }
    })
  );
  return albums;
}
