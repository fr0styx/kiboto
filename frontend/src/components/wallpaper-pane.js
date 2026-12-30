/**
 * Kiboto Visual Wallpaper Gallery: thumbnail grid, 1-click live preview, drag-and-drop
 * upload, rename and delete, and the readability and glass sliders. Loaded when Mission Control's
 * wallpaper pane opens or an image is dropped (NUX-15); wallpapers.js keeps what the first paint needs.
 *
 * Each person picks their own wallpaper (3 Dec): the choice is one of their desktop settings, so it
 * follows their account; "Household default" goes back to the admin's choice for everyone. Pictures a
 * person adds are their own; an admin may add pictures to everyone's set and choose the household default.
 */
import { MOTION_KEY, readWallpaperMotion, VALID_MOTIONS } from './wallpaper-motion.js';
import { api } from '../api.js';
import { signedUrl } from '../signed-url.js';
import { KibotoEventBus } from '../event-bus.js';
import { html, raw } from '../html.js';
import { showToast, showPromptToast, showConfirmToast, showDangerConfirm } from '../toast.js';
import { escapeHtml } from '../utils.js';
import { getLanguage, loadTexts, t } from '../i18n.js';
import { rememberCurrentWallpaper, sanitizePublicWallpaperChoice } from '../look.js';
import {
  LOGIN_BG_KEY,
  storeChoice,
  applyGlassSettings,
  applyWallpaperChoice,
  applyWallpaperReadability,
  blurFromPosition,
  knownWallpapers,
  liveWallpaperId,
  loadWallpapers,
  readChoice,
  resolveWallpaper,
  setWallpaper,
} from './wallpapers.js';
import { BUILTIN_WALLPAPERS, presetWallpaperById, presetWallpaperUrl } from './wallpaper-presets.js';

await loadTexts('wallpane');

/** The card of the picture shown is marked, whoever changed it. */
function _updateGalleryActiveState(choice) {
  const cards = document.querySelectorAll('.wallpaper-card');
  cards.forEach((card) => {
    const isThisActive = (card.getAttribute('data-choice') || '') === (choice || '');
    if (isThisActive) {
      card.classList.add('active');
      const badge = card.querySelector('.wallpaper-card-active-indicator');
      if (badge) badge.style.display = 'flex';
    } else {
      card.classList.remove('active');
      const badge = card.querySelector('.wallpaper-card-active-indicator');
      if (badge) badge.style.display = 'none';
    }
  });
}
KibotoEventBus.on('wallpaper:set', (e) => {
  _updateGalleryActiveState(readChoice());
  syncWallpaperMotionUI(e?.url);
});
KibotoEventBus.on('desktop-prefs:applied', (d) => {
  const keys = d?.keys || [];
  if (keys.includes(MOTION_KEY)) {
    syncWallpaperMotionUI();
    if (document.querySelector('.kb-live-wp')) import('./wallpaper-live.js').then((m) => m.syncLiveWallpaperState());
  }
  if (keys.includes(LOGIN_BG_KEY)) {
    syncLoginBgSelect(_view.files || []);
  }
});

let _wallpapersInitialized = false;
let _view = {}; // the last list drawn: shared set, own pictures, household default, rights
KibotoEventBus.on('desktop-prefs:owner-changed', () => {
  // Forget even the old list while the next account's request is pending or unavailable.
  _view = {};
  _drawn = '';
  document.getElementById('wallpaper-gallery-grid')?.replaceChildren();
  document.getElementById('wallpaper-select')?.replaceChildren();
  const count = document.getElementById('wallpaper-count-badge');
  if (count) count.textContent = '';
  const shared = /** @type {HTMLInputElement|null} */ (document.getElementById('wallpaper-upload-shared'));
  if (shared) shared.checked = false;
  syncUploadControls({});
});

/**
 * The person's own wallpaper: '' the household default, 'none' the theme gradient, 'shared:NAME' or
 * 'mine:NAME' a picture. Shown at once and kept with their account.
 */
export function chooseWallpaper(choice) {
  storeChoice(choice || '');
  applyWallpaperChoice(_view, { force: true });
  const selectDropdown = /** @type {HTMLSelectElement} */ (document.getElementById('wallpaper-select'));
  if (selectDropdown) selectDropdown.value = (choice || '').startsWith('shared:') ? choice.slice(7) : '';
  if (!choice) {
    showToast(t('wpown.toast_default', 'Your desktop follows the household default again'), 'info');
  } else if (choice === 'none') {
    showToast(t('toast.theme_gradient_restored', 'Theme gradient restored'), 'info');
  } else if (choice.startsWith('preset:')) {
    const wp = presetWallpaperById(choice.slice(7));
    const filename = wp ? t(wp.nameKey, wp.fallbackName) : choice.slice(7);
    showToast(t('toast.active_wallpaper', 'Active wallpaper: {filename}', { filename }), 'success');
  } else {
    const filename = choice.slice(choice.indexOf(':') + 1);
    showToast(t('toast.active_wallpaper', 'Active wallpaper: {filename}', { filename }), 'success');
  }
}

/** A picture of everyone's set as the person's own wallpaper; nothing is the theme gradient. */
export function selectWallpaper(filename) {
  chooseWallpaper(filename ? `shared:${filename}` : 'none');
}

/** The household default: what everyone sees who has not picked their own (admins only). */
export async function setHouseholdDefault(filename) {
  try {
    await api.post('/api/wallpapers/select', { filename: filename || null });
    const preset =
      filename && String(filename).startsWith('preset:') ? presetWallpaperById(String(filename).slice(7)) : null;
    const label = preset ? t(preset.nameKey, preset.fallbackName) : filename;
    showToast(
      label
        ? t('wpown.toast_household', 'Household default: {name}', { name: label })
        : t('wpown.toast_household_gradient', 'The household default is now the theme gradient'),
      'success'
    );
    await loadWallpapers({ force: true });
  } catch (err) {
    showToast(t('toast.failed_to_save_wallpaper_setting', 'Failed to save wallpaper setting'), 'error');
  }
}

/** A renamed or deleted picture the person had chosen: their choice follows it (or goes back to the default). */
function followChoice(was, now) {
  if (readChoice() === was) storeChoice(now);
}

export async function renameWallpaper(oldName, own = false) {
  if (!oldName) return;
  showPromptToast(
    t('wp.rename_title', 'Rename wallpaper'),
    t('wp.rename_msg', 'Enter a new name for {name}:', { name: `<strong>${escapeHtml(oldName)}</strong>` }),
    oldName,
    async (newName) => {
      newName = (newName || '').trim();
      if (!newName || newName === oldName) return;
      try {
        const data = await api.post('/api/wallpapers/rename', {
          old_name: oldName,
          new_name: newName,
          ...(own ? { own: true } : {}),
        });
        if (data.success) {
          showToast(
            t('toast.wallpaper_renamed_to', 'Wallpaper renamed to {new_name}', { new_name: data.new_name }),
            'success'
          );
          const kind = own ? 'mine' : 'shared';
          followChoice(`${kind}:${oldName}`, `${kind}:${data.new_name}`);
          await loadWallpapers({ force: true });
        } else {
          showToast(
            t('toast.rename_failed', 'Rename failed: {error}', {
              error: data.error || t('toast.unknown_error', 'Unknown error'),
            }),
            'error'
          );
        }
      } catch (err) {
        showToast(t('toast.rename_request_failed', 'Rename request failed: {error}', { error: err.message }), 'error');
      }
    },
    null,
    { okText: t('wp.rename', 'Rename'), cancelText: t('common.cancel', 'Cancel') }
  );
}

export async function deleteWallpaper(filename, own = false) {
  if (!filename) return;
  showConfirmToast(
    t('wp.delete_title', 'Delete wallpaper'),
    t('wp.delete_msg', 'Delete the wallpaper {name}? This can’t be undone.', {
      name: `<strong>${escapeHtml(filename)}</strong>`,
    }),
    async () => {
      try {
        await api.delete(`/api/wallpapers/${encodeURIComponent(filename)}${own ? '?own=true' : ''}`);
        followChoice(`${own ? 'mine' : 'shared'}:${filename}`, '');
        showToast(t('toast.wallpaper_deleted', 'Wallpaper deleted'), 'success');
        await loadWallpapers({ force: true });
      } catch (err) {
        showToast(t('toast.delete_failed', 'Delete failed: {error}', { error: err.message }), 'error');
      }
    },
    null,
    { okText: t('mgmt.wallpaper_delete', 'Delete'), cancelText: t('common.cancel', 'Cancel') }
  );
}

const ICON_CHECK = raw('<path d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/>');
const ICON_RENAME = raw('<path d="M12 20h9M16.5 3.5a2.121 2.121 0 013 3L7 19l-4 1 1-4L16.5 3.5z"/>');
const ICON_DELETE = raw('<path d="M3 6h18M19 6v14a2 2 0 01-2 2H7a2 2 0 01-2-2V6m3 0V4a2 2 0 012-2h4a2 2 0 012 2v2"/>');

function actionButton(cls, label, icon) {
  return html`<button type="button" class="wallpaper-action-btn ${cls}" title="${label}" aria-label="${label}">
    <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2">${icon}</svg>
  </button>`;
}

/**
 * One card of the gallery.
 * @param {{choice: string, category?: string, file?: string, title: string, label: string, thumb?: string, full?: string,
 *   badge?: string, liveBadge?: string, actions?: Array<[string, Function]>, current: string}} c
 */
function makeCard(c) {
  const on = c.choice === c.current;
  const card = document.createElement('div');
  card.className = `wallpaper-card ${on ? 'active' : ''}`;
  card.setAttribute('data-choice', c.choice);
  card.setAttribute('data-cat', c.category || '');
  card.setAttribute('data-filename', c.file || '');
  card.setAttribute('title', c.title);
  const labels = {
    'rename-btn': t('ui.rename_image', 'Rename image'),
    'delete-btn': t('ui.delete_image', 'Delete image'),
  };
  const icons = { 'rename-btn': ICON_RENAME, 'delete-btn': ICON_DELETE };
  const actions = c.actions || [];
  const preview = c.thumb
    ? html`<img class="wallpaper-card-thumb" src="${c.thumb.startsWith('/api/wallpapers/mine/') ? signedUrl(c.thumb) : c.thumb}" alt="${c.label}" loading="lazy" decoding="async" data-img-fallback="${c.full || c.thumb}">`
    : html`<div class="wallpaper-gradient-preview"></div>`;
  // the card's own button ("use this") lies over the card; Rename and Delete sit beside it, not inside it
  card.innerHTML = html`
    <button type="button" class="wallpaper-card-pick" aria-label="${c.label}" aria-pressed="${on ? 'true' : 'false'}"></button>
    <div class="wallpaper-card-thumb-wrap ${c.thumb ? '' : 'default-gradient-thumb'}">
      ${preview}
      <div class="wallpaper-card-active-indicator" style="display:${on ? 'flex' : 'none'};">
        <svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor">${ICON_CHECK}</svg>
        <span>${t('wp.in_use', 'In use')}</span>
      </div>
      ${c.badge ? html`<span class="wallpaper-card-household-badge">${c.badge}</span>` : ''}
      ${c.liveBadge ? html`<span class="wallpaper-card-live-badge">${c.liveBadge}</span>` : ''}
      ${actions.length ? html`<div class="wallpaper-card-actions">${actions.map(([cls]) => actionButton(cls, labels[cls], icons[cls]))}</div>` : ''}
    </div>
    <div class="wallpaper-card-footer">
      <span class="wallpaper-card-title" title="${c.label}">${c.label}</span>
    </div>`;
  const pick = () => chooseWallpaper(c.choice);
  card.addEventListener('click', (e) => {
    if (/** @type {HTMLElement} */ (e.target).closest('.wallpaper-action-btn')) return;
    pick();
  });
  for (const [cls, run] of actions) {
    card.querySelector(`.${cls}`)?.addEventListener('click', (e) => {
      e.stopPropagation();
      run();
    });
  }
  return card;
}

function heading(text) {
  const el = document.createElement('div');
  el.className = 'wallpaper-gallery-heading';
  el.setAttribute('role', 'heading');
  el.setAttribute('aria-level', '3');
  el.textContent = text;
  return el;
}

/** The cards: the household default, the theme gradient, everyone's pictures, then the person's own. */
function galleryCards(files, v, current) {
  const manage = Boolean(v.can_manage);
  const household = v.household !== undefined ? v.household : v.active;
  const homeBadge = t('wpown.household', 'Household default');
  // each picture's own version: its addresses stay the same until it changes (cached for good)
  const at = (n) => (n ? `?v=${n}` : '');
  const ver = (f) => at(v.versions?.[f] ?? v.version);
  const mineVer = (f) => at(v.mine_versions?.[f] ?? v.mine_version);
  const thumbUrl = (url) => (url.endsWith('.webp') ? url.replace('/wallpapers/', '/wallpapers/thumbs/') : url);
  const householdThumb = !household
    ? ''
    : String(household).startsWith('preset:')
      ? presetWallpaperUrl(String(household).slice(7))
      : `/api/wallpapers/thumb/${encodeURIComponent(household)}${ver(household)}`;
  const out = [
    makeCard({
      choice: '',
      category: 'default',
      title: manage
        ? t('wpown.household_hint', 'Everyone who has not picked their own picture sees the household default.')
        : t('wpown.use_household', 'Use the household default'),
      label: homeBadge,
      thumb: thumbUrl(householdThumb),
      full: householdThumb,
      current,
    }),
    makeCard({
      choice: 'none',
      category: 'gradient',
      title: t('wp.default_title', 'Use the theme gradient'),
      label: t('wp.theme_gradient', 'Theme gradient'),
      badge: manage && !household ? homeBadge : '',
      current,
    }),
  ];
  for (const wp of BUILTIN_WALLPAPERS) {
    const label = t(wp.nameKey, wp.fallbackName);
    const url = `/wallpapers/${wp.file}`;
    const choice = `preset:${wp.id}`;
    out.push(
      makeCard({
        choice,
        category: wp.category,
        file: wp.file,
        title: t('wp.set_title', 'Use {name} as the wallpaper', { name: label }),
        label,
        thumb: thumbUrl(url),
        full: url,
        badge: manage && household === choice ? homeBadge : '',
        liveBadge: wp.animated ? t('mw.wp_live', 'Live') : '',
        current,
      })
    );
  }
  for (const f of files) {
    const actions = manage
      ? [
          ['rename-btn', () => renameWallpaper(f)],
          ['delete-btn', () => deleteWallpaper(f)],
        ]
      : [];
    out.push(
      makeCard({
        choice: `shared:${f}`,
        file: f,
        title: t('wp.set_title', 'Use {name} as the wallpaper', { name: f }),
        label: f,
        thumb: `/api/wallpapers/thumb/${encodeURIComponent(f)}${ver(f)}`,
        full: `/api/wallpapers/download/${encodeURIComponent(f)}${ver(f)}`,
        badge: manage && f === household ? homeBadge : '',
        actions: /** @type {Array<[string, Function]>} */ (actions),
        current,
      })
    );
  }
  const mine = v.mine || [];
  if (mine.length) out.push(heading(t('wpown.mine_heading', 'Your own pictures')));
  for (const f of mine) {
    out.push(
      makeCard({
        choice: `mine:${f}`,
        file: f,
        title: t('wp.set_title', 'Use {name} as the wallpaper', { name: f }),
        label: f,
        thumb: `/api/wallpapers/mine/thumb/${encodeURIComponent(f)}${mineVer(f)}`,
        full: `/api/wallpapers/mine/${encodeURIComponent(f)}${mineVer(f)}`,
        actions: [
          ['rename-btn', () => renameWallpaper(f, true)],
          ['delete-btn', () => deleteWallpaper(f, true)],
        ],
        current,
      })
    );
  }
  return out;
}

let _drawn = ''; // what the gallery shows: the same list again is not drawn again (its pictures would blink)

export function renderWallpaperGallery(files, active, version, view = {}) {
  _view = { files, active, version, ...view };
  const galleryEl = document.getElementById('wallpaper-gallery-grid');
  const drawn = JSON.stringify([_view, readChoice(), _activeCategory, getLanguage()]);
  if (galleryEl && drawn === _drawn && galleryEl.querySelector('.wallpaper-card')) return;
  _drawn = drawn;
  const countBadge = document.getElementById('wallpaper-count-badge');
  const cards = galleryCards(files, _view, readChoice());
  if (countBadge) {
    countBadge.textContent = t('wp.count', '{n, plural, one {# background} other {# backgrounds}}', {
      n: cards.filter((c) => c.classList.contains('wallpaper-card')).length,
    });
  }
  if (!galleryEl) return;
  galleryEl.replaceChildren(...cards);
  filterGalleryByCategory(_activeCategory);
}

let _activeCategory = 'all';

export function filterGalleryByCategory(cat = 'all') {
  _activeCategory = cat;
  document.querySelectorAll('.wallpaper-cat-pill').forEach((pill) => {
    pill.classList.toggle('active', (pill.dataset.cat || pill.dataset.category) === cat);
  });
  const cards = document.querySelectorAll('.wallpaper-card');
  let visibleCount = 0;
  cards.forEach((card) => {
    const cardCat = card.getAttribute('data-cat') || '';
    const fn = (card.getAttribute('data-filename') || '').toLowerCase();
    let isMatch = true;
    if (cat === 'all') {
      isMatch = true;
    } else if (cardCat) {
      isMatch = cardCat === cat;
    } else if (cat === 'gradient') {
      isMatch = !fn || fn.includes('gradient');
    } else if (cat === 'scenic') {
      isMatch =
        fn.includes('nature') ||
        fn.includes('mountain') ||
        fn.includes('fjord') ||
        fn.includes('landscape') ||
        fn.includes('sea') ||
        fn.includes('lake') ||
        fn.includes('sunset') ||
        fn.includes('aurora') ||
        fn.includes('forest');
    } else if (cat === 'cyber') {
      isMatch =
        fn.includes('cyber') ||
        fn.includes('matrix') ||
        fn.includes('neon') ||
        fn.includes('tokyo') ||
        fn.includes('synth') ||
        fn.includes('future') ||
        fn.includes('amethyst');
    } else if (cat === 'oled') {
      isMatch =
        fn.includes('oled') ||
        fn.includes('dark') ||
        fn.includes('black') ||
        fn.includes('space') ||
        fn.includes('star');
    } else if (cat === 'live') {
      isMatch = false;
    }
    card.style.display = isMatch ? 'flex' : 'none';
    if (isMatch) visibleCount++;
  });
  const countBadge = document.getElementById('wallpaper-count-badge');
  if (countBadge) {
    countBadge.textContent = t('wp.count', '{n, plural, one {# background} other {# backgrounds}}', {
      n: visibleCount,
    });
  }
}

/** Upload and "Add to everyone's pictures": shown to those who may use them. */
function syncUploadControls(v) {
  const uploadBtn = document.getElementById('wallpaper-upload-btn');
  if (uploadBtn) uploadBtn.hidden = v.can_upload === false;
  const actions = document.querySelector('.wallpaper-toolbar-actions');
  let box = document.getElementById('wallpaper-upload-shared-wrap');
  if (!box && actions && v.can_manage) {
    box = document.createElement('label');
    box.id = 'wallpaper-upload-shared-wrap';
    box.className = 'wallpaper-upload-shared kb-switch-inline';
    const text = document.createElement('span');
    text.textContent = t('wpown.upload_shared', 'Add to everyone’s pictures');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.setAttribute('role', 'switch');
    input.className = 'sth-switch';
    input.id = 'wallpaper-upload-shared';
    box.append(text, input);
    actions.insertBefore(box, actions.firstChild);
  }
  if (box) box.hidden = !v.can_manage;
}

export function showWallpaperList(files, active, version, view = {}) {
  const choice = readChoice();
  const selectDropdown = /** @type {HTMLSelectElement} */ (document.getElementById('wallpaper-select'));
  if (selectDropdown) {
    selectDropdown.replaceChildren(new Option(t('wp.theme_gradient', 'Theme gradient'), ''));
    files.forEach((f) => {
      const opt = document.createElement('option');
      opt.value = f;
      opt.textContent = f;
      selectDropdown.appendChild(opt);
    });
    const pic = resolveWallpaper(choice, { files, active, version, ...view });
    selectDropdown.value = pic && !pic.own ? pic.name : '';
  }
  syncUploadControls(view);
  syncLoginBgSelect(files);
  renderWallpaperGallery(files, active, version, view);
}

if (typeof window !== 'undefined') {
  window.selectWallpaper = selectWallpaper;
}

/** Whether the admin ticked "Add to everyone's pictures" (an upload is the person's own otherwise). */
function uploadToShared() {
  const box = /** @type {HTMLInputElement | null} */ (document.getElementById('wallpaper-upload-shared'));
  return Boolean(box && box.checked && _view.can_manage);
}

export async function uploadAndApplyWallpaper(file, { shared = uploadToShared() } = {}) {
  if (!file) return false;
  const MAX_BYTES = 15 * 1024 * 1024; // 15MB limit
  if (file.size && file.size > MAX_BYTES) {
    showToast(
      t('toast.file_size_exceeds_15mb_limit_please', 'File size exceeds 15MB limit. Please choose a smaller image.'),
      'error'
    );
    return false;
  }
  const validTypes = ['image/jpeg', 'image/png', 'image/webp', 'image/avif', 'image/gif', 'image/svg+xml'];
  if (file.type && !validTypes.includes(file.type)) {
    showToast(
      t(
        'toast.unsupported_file_format_please_upload_jpg',
        'Unsupported file format. Please upload JPG, PNG, WEBP, or AVIF.'
      ),
      'error'
    );
    return false;
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = async (ev) => {
      try {
        const data = await api.post('/api/wallpapers/upload', {
          image: ev.target.result,
          filename: file.name,
          own: !shared,
        });
        if (!data || !data.success) throw new Error((data && data.error) || 'Upload error');
        await loadWallpapers({ force: true });
        if (data.filename) chooseWallpaper(`${shared ? 'shared' : 'mine'}:${data.filename}`);
        showToast(
          t('toast.wallpaper_uploaded_applied', 'Wallpaper uploaded & applied: {filename}', {
            filename: data.filename || file.name,
          }),
          'success'
        );
        resolve(data);
      } catch (err) {
        showToast(
          t('toast.upload_failed', 'Upload failed: {errDetail}', {
            errDetail: err.message || t('toast.unknown_error', 'Unknown error'),
          }),
          'error'
        );
        reject(err);
      }
    };
    reader.onerror = () => reject(new Error('Failed reading image file'));
    reader.readAsDataURL(file);
  });
}

// The wallpaper gallery and sliders live in Mission Control, inserted when first needed (FE-04)
export function initWallpaperPane() {
  const fileInput = /** @type {HTMLInputElement} */ (document.getElementById('wallpaper-upload'));
  const clearBtn = document.getElementById('wallpaper-clear-btn');
  const defaultBtn = document.getElementById('wallpaper-default-btn');
  const selectDropdown = /** @type {HTMLSelectElement} */ (document.getElementById('wallpaper-select'));
  const deleteBtn = document.getElementById('wallpaper-delete-btn');
  const renameBtn = document.getElementById('wallpaper-rename-btn');
  const galleryEl = document.getElementById('wallpaper-gallery-grid');

  // the list the start-up loaded draws the gallery with the page; a fresh one follows (drawn if it changed)
  const known = knownWallpapers();
  if (known) showWallpaperList(known.files, known.view.active, known.view.version, known.view);
  loadWallpapers({ force: true });
  initWallpaperReadabilityControls();
  initWallpaperMotionControls();
  initLoginBgControls();
  initGlassControls();

  if (_wallpapersInitialized) return;
  _wallpapersInitialized = true;

  if (defaultBtn) {
    defaultBtn.addEventListener('click', () => selectWallpaper(''));
  }

  const catPills = document.querySelectorAll('.wallpaper-cat-pill');
  catPills.forEach((pill) => {
    pill.addEventListener('click', () => {
      const cat = pill.dataset.cat || 'all';
      catPills.forEach((p) => p.classList.toggle('active', p === pill));
      filterGalleryByCategory(cat);
    });
  });

  if (selectDropdown) {
    selectDropdown.addEventListener('change', (e) => {
      const val = /** @type {HTMLInputElement} */ (e.target).value;
      if (val) {
        setWallpaper(resolveWallpaper(`shared:${val}`, { ..._view, files: [val] }).url, val, { force: true });
      } else {
        setWallpaper(null, null, { force: true });
      }
    });
  }

  // File upload handler
  const handleUploadFile = (file) => {
    uploadAndApplyWallpaper(file);
  };

  if (fileInput) {
    fileInput.addEventListener('change', (e) => {
      const file = /** @type {HTMLInputElement} */ (e.target).files[0];
      handleUploadFile(file);
      fileInput.value = '';
    });
  }

  // Drag-and-drop on gallery grid
  if (galleryEl) {
    galleryEl.addEventListener('dragover', (e) => {
      e.preventDefault();
      galleryEl.classList.add('dragover');
    });
    galleryEl.addEventListener('dragleave', (e) => {
      if (!galleryEl.contains(/** @type {Node} */ (e.relatedTarget))) {
        galleryEl.classList.remove('dragover');
      }
    });
    galleryEl.addEventListener('drop', (e) => {
      e.preventDefault();
      galleryEl.classList.remove('dragover');
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
        handleUploadFile(e.dataTransfer.files[0]);
      }
    });
  }

  // Legacy compatibility buttons
  if (clearBtn) {
    clearBtn.addEventListener('click', async () => {
      const val = selectDropdown ? selectDropdown.value : '';
      selectWallpaper(val || null);
    });
  }

  if (renameBtn) {
    renameBtn.addEventListener('click', async () => {
      const val = selectDropdown ? selectDropdown.value : '';
      renameWallpaper(val);
    });
  }

  if (deleteBtn) {
    deleteBtn.addEventListener('click', async () => {
      const val = selectDropdown ? selectDropdown.value : '';
      deleteWallpaper(val);
    });
  }
}

export function initWallpaperReadabilityControls() {
  const dimSlider = /** @type {HTMLInputElement} */ (document.getElementById('wallpaper-dim-slider'));
  const blurSlider = /** @type {HTMLInputElement} */ (document.getElementById('wallpaper-blur-slider'));
  const resetBtn = document.getElementById('wallpaper-readability-reset-btn');

  // Load saved values or default
  let savedDim = 15;
  let savedBlur = 0;
  try {
    const d = localStorage.getItem('kiboto_wallpaper_dim');
    if (d !== null) savedDim = parseInt(d, 10);
    const b = localStorage.getItem('kiboto_wallpaper_blur');
    if (b !== null) savedBlur = parseFloat(b);
  } catch (e) {}

  applyWallpaperReadability(savedDim, savedBlur, false);

  if (dimSlider) {
    dimSlider.addEventListener('input', (e) => {
      const curBlur = blurSlider ? blurFromPosition(blurSlider.value) : 0;
      applyWallpaperReadability(/** @type {HTMLInputElement} */ (e.target).value, curBlur, false);
    });
    dimSlider.addEventListener('change', (e) => {
      const curBlur = blurSlider ? blurFromPosition(blurSlider.value) : 0;
      applyWallpaperReadability(/** @type {HTMLInputElement} */ (e.target).value, curBlur, true);
    });
  }

  if (blurSlider) {
    blurSlider.addEventListener('input', (e) => {
      const curDim = dimSlider ? parseInt(dimSlider.value, 10) : 15;
      applyWallpaperReadability(curDim, blurFromPosition(/** @type {HTMLInputElement} */ (e.target).value), false);
    });
    blurSlider.addEventListener('change', (e) => {
      const curDim = dimSlider ? parseInt(dimSlider.value, 10) : 15;
      applyWallpaperReadability(curDim, blurFromPosition(/** @type {HTMLInputElement} */ (e.target).value), true);
    });
  }

  if (resetBtn) {
    resetBtn.addEventListener('click', () =>
      showDangerConfirm(
        t('wpr.reset_title', 'Reset dimming and blur?'),
        t('wpr.reset_msg', "The wallpaper's dimming and blur go back to Kiboto's defaults."),
        () => {
          applyWallpaperReadability(15, 0, true);
          showToast(
            t('toast.wallpaper_readability_reset_to_defaults', 'Wallpaper readability reset to defaults'),
            'info'
          );
        },
        null,
        { okText: t('settings.reset_ok', 'Reset') }
      )
    );
  }
}

/** Effects' three window looks (APP-C). Solid is Eco mode: no blur, so its blur and opacity stay as they are. */
export const WINDOW_STYLES = {
  glass: { blur: 24, opacity: 72, eco: false },
  soft: { blur: 12, opacity: 88, eco: false },
  solid: { blur: 24, opacity: 72, eco: true },
};

/** Which look these settings are, or '' for a mix of the person's own. */
export function windowStyleOf({ blur, opacity, eco }) {
  if (eco) return 'solid';
  const hit = Object.entries(WINDOW_STYLES).find(([, s]) => !s.eco && s.blur === blur && s.opacity === opacity);
  return hit ? hit[0] : '';
}

function _sliderValue(id, fallback) {
  const el = /** @type {HTMLInputElement | null} */ (document.getElementById(id));
  const v = el ? parseInt(el.value, 10) : NaN;
  return Number.isFinite(v) ? v : fallback;
}

function _isEco() {
  return document.body.getAttribute('data-performance-mode') === 'eco';
}

/** Marks the chosen look, and says so when the sliders hold a mix of the person's own. */
export function syncWindowStyleUI() {
  const cur = windowStyleOf({
    blur: _sliderValue('glass-blur-slider', 24),
    opacity: _sliderValue('glass-opacity-slider', 72),
    eco: _isEco(),
  });
  const btns = Array.from(document.querySelectorAll('[data-window-style]'));
  btns.forEach((b, i) => {
    const on = /** @type {HTMLElement} */ (b).dataset.windowStyle === cur;
    b.classList.toggle('active', on);
    b.setAttribute('aria-checked', on ? 'true' : 'false');
    // one stop for Tab: the chosen look, or the first when none is
    b.setAttribute('tabindex', on || (!cur && i === 0) ? '0' : '-1');
  });
  const note = document.getElementById('effects-custom-note');
  if (note) note.hidden = cur !== '';
  syncWallpaperMotionUI();
}

/** Eco mode on or off: windows drawn solid, without the blur. */
export function setEcoMode(on) {
  if (on) document.body.setAttribute('data-performance-mode', 'eco');
  else document.body.removeAttribute('data-performance-mode');
  try {
    localStorage.setItem('kiboto_eco_mode', on ? 'true' : 'false');
  } catch {}
}

export function chooseWindowStyle(name) {
  const s = WINDOW_STYLES[name];
  if (!s) return;
  setEcoMode(s.eco);
  if (!s.eco) {
    const glow =
      /** @type {HTMLInputElement | null} */ (document.getElementById('window-glow-toggle'))?.checked || false;
    const radius =
      /** @type {HTMLElement | null} */ (document.querySelector('.window-radius-btn.active'))?.dataset.radius || '12px';
    applyGlassSettings(s.blur, s.opacity, radius, glow, true);
  }
  syncWindowStyleUI();
}

/** Arrow keys move through the looks, as in any group of radio buttons. */
export function onWindowStyleKey(e) {
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
  if (!step) return;
  const btns = /** @type {HTMLElement[]} */ (Array.from(document.querySelectorAll('[data-window-style]')));
  const i = btns.indexOf(/** @type {HTMLElement} */ (e.currentTarget));
  const next = btns[(i + step + btns.length) % btns.length];
  e.preventDefault();
  chooseWindowStyle(next.dataset.windowStyle);
  next.focus();
}

/** Moving a Fine-tune slider means glass: Solid (Eco) lets go so the change shows. */
function _leaveSolid() {
  if (_isEco()) setEcoMode(false);
}

export function initGlassControls() {
  const blurSlider = /** @type {HTMLInputElement} */ (document.getElementById('glass-blur-slider'));
  const opacitySlider = /** @type {HTMLInputElement} */ (document.getElementById('glass-opacity-slider'));
  const glowToggle = /** @type {HTMLInputElement} */ (document.getElementById('window-glow-toggle'));
  const resetBtn = document.getElementById('glass-reset-btn');
  const radiusBtns = document.querySelectorAll('.window-radius-btn');

  // Load saved or defaults
  let savedBlur = 24;
  let savedOpacity = 72;
  let savedRadius = '12px';
  let savedGlow = false;

  try {
    const b = localStorage.getItem('kiboto_glass_blur');
    if (b !== null) savedBlur = parseInt(b, 10);
    const o = localStorage.getItem('kiboto_glass_opacity');
    if (o !== null) savedOpacity = parseInt(o, 10);
    const r = localStorage.getItem('kiboto_window_radius');
    if (r) savedRadius = r;
    const g = localStorage.getItem('kiboto_window_glow');
    if (g !== null) savedGlow = g === 'true';
  } catch (e) {}

  applyGlassSettings(savedBlur, savedOpacity, savedRadius, savedGlow, false);

  if (blurSlider) {
    blurSlider.addEventListener('input', (e) => {
      _leaveSolid();
      const curOpacity = opacitySlider ? parseInt(opacitySlider.value, 10) : 72;
      const curGlow = glowToggle ? glowToggle.checked : false;
      const curActiveRadiusBtn = document.querySelector('.window-radius-btn.active');
      const curRadius = curActiveRadiusBtn ? curActiveRadiusBtn.dataset.radius : '12px';
      applyGlassSettings(/** @type {HTMLInputElement} */ (e.target).value, curOpacity, curRadius, curGlow, false);
    });
    blurSlider.addEventListener('change', (e) => {
      const curOpacity = opacitySlider ? parseInt(opacitySlider.value, 10) : 72;
      const curGlow = glowToggle ? glowToggle.checked : false;
      const curActiveRadiusBtn = document.querySelector('.window-radius-btn.active');
      const curRadius = curActiveRadiusBtn ? curActiveRadiusBtn.dataset.radius : '12px';
      applyGlassSettings(/** @type {HTMLInputElement} */ (e.target).value, curOpacity, curRadius, curGlow, true);
    });
  }

  if (opacitySlider) {
    opacitySlider.addEventListener('input', (e) => {
      _leaveSolid();
      const curBlur = blurSlider ? parseInt(blurSlider.value, 10) : 24;
      const curGlow = glowToggle ? glowToggle.checked : false;
      const curActiveRadiusBtn = document.querySelector('.window-radius-btn.active');
      const curRadius = curActiveRadiusBtn ? curActiveRadiusBtn.dataset.radius : '12px';
      applyGlassSettings(curBlur, /** @type {HTMLInputElement} */ (e.target).value, curRadius, curGlow, false);
    });
    opacitySlider.addEventListener('change', (e) => {
      const curBlur = blurSlider ? parseInt(blurSlider.value, 10) : 24;
      const curGlow = glowToggle ? glowToggle.checked : false;
      const curActiveRadiusBtn = document.querySelector('.window-radius-btn.active');
      const curRadius = curActiveRadiusBtn ? curActiveRadiusBtn.dataset.radius : '12px';
      applyGlassSettings(curBlur, /** @type {HTMLInputElement} */ (e.target).value, curRadius, curGlow, true);
    });
  }

  radiusBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      const radius = btn.dataset.radius;
      const curBlur = blurSlider ? parseInt(blurSlider.value, 10) : 24;
      const curOpacity = opacitySlider ? parseInt(opacitySlider.value, 10) : 72;
      const curGlow = glowToggle ? glowToggle.checked : false;
      applyGlassSettings(curBlur, curOpacity, radius, curGlow, true);
    });
  });

  if (glowToggle) {
    glowToggle.addEventListener('change', (e) => {
      const curBlur = blurSlider ? parseInt(blurSlider.value, 10) : 24;
      const curOpacity = opacitySlider ? parseInt(opacitySlider.value, 10) : 72;
      const curActiveRadiusBtn = document.querySelector('.window-radius-btn.active');
      const curRadius = curActiveRadiusBtn ? curActiveRadiusBtn.dataset.radius : '12px';
      applyGlassSettings(curBlur, curOpacity, curRadius, /** @type {HTMLInputElement} */ (e.target).checked, true);
    });
  }

  let savedEco = false;
  try {
    savedEco = localStorage.getItem('kiboto_eco_mode') === 'true';
  } catch {}
  if (savedEco) document.body.setAttribute('data-performance-mode', 'eco');

  document.querySelectorAll('[data-window-style]').forEach((b) => {
    const btn = /** @type {HTMLElement} */ (b);
    btn.addEventListener('click', () => chooseWindowStyle(btn.dataset.windowStyle));
    btn.addEventListener('keydown', onWindowStyleKey);
  });
  // applyGlassSettings and a look import call this once the pane is loaded
  /** @type {any} */ (window).syncWindowStyleUI = syncWindowStyleUI;
  syncWindowStyleUI();

  if (resetBtn) {
    resetBtn.addEventListener('click', () =>
      showDangerConfirm(
        t('effects.reset_title', 'Reset the effects?'),
        t(
          'effects.reset_msg',
          "The window style, see-through, blur, corners and glow go back to Kiboto's defaults, and energy saving goes off."
        ),
        () => {
          document.body.removeAttribute('data-performance-mode');
          try {
            localStorage.removeItem('kiboto_eco_mode');
          } catch (e) {}
          applyGlassSettings(24, 72, '12px', false, true);
          syncWindowStyleUI();
          showToast(t('toast.glass_and_visual_effects_reset_to', 'Glass and visual effects reset to defaults'), 'info');
        },
        null,
        { okText: t('settings.reset_ok', 'Reset') }
      )
    );
  }
}

export { MOTION_KEY } from './wallpaper-motion.js';

function _activeWallpaperUrl(explicitUrl) {
  if (typeof explicitUrl === 'string') return explicitUrl;
  const layer = typeof document !== 'undefined' ? document.getElementById('desktop-wallpaper') : null;
  const bg = layer?.style.backgroundImage || '';
  const m = bg.match(/url\(["']?([^"')]+)["']?\)/);
  if (m) return m[1];
  try {
    const saved = localStorage.getItem('kiboto_active_wallpaper_url');
    if (saved) return saved;
  } catch {}
  const choice = readChoice();
  return choice.startsWith('preset:') ? presetWallpaperUrl(choice.slice(7)) : '';
}

/** Shows the Motion segmented control only while a live wallpaper is active, and syncs its radio state. */
export function syncWallpaperMotionUI(url) {
  if (typeof document === 'undefined') return;
  const row = document.getElementById('wallpaper-motion-row');
  const activeUrl = _activeWallpaperUrl(url);
  const isLive = Boolean(liveWallpaperId(activeUrl));
  if (row) row.hidden = !isLive;
  const cur = readWallpaperMotion();
  const btns = Array.from(document.querySelectorAll('[data-wp-motion]'));
  btns.forEach((b) => {
    const on = /** @type {HTMLElement} */ (b).dataset.wpMotion === cur;
    b.classList.toggle('active', on);
    b.setAttribute('aria-checked', on ? 'true' : 'false');
    b.setAttribute('tabindex', on ? '0' : '-1');
  });
}

/** Saves the user's live-wallpaper motion speed ('still' | 'gentle' | 'lively') and updates active scenes. */
export function setWallpaperMotion(mode) {
  const clean = VALID_MOTIONS.has(mode) ? mode : 'gentle';
  try {
    localStorage.setItem(MOTION_KEY, clean);
  } catch {}
  KibotoEventBus.emit('desktop-prefs:changed');
  syncWallpaperMotionUI();
  import('./wallpaper-live.js').then((m) => m.syncLiveWallpaperState()).catch(() => {});
}

export function onWallpaperMotionKey(e) {
  const btns = /** @type {HTMLElement[]} */ (Array.from(document.querySelectorAll('[data-wp-motion]')));
  const i = btns.indexOf(/** @type {HTMLElement} */ (e.currentTarget));
  if (i < 0 || !btns.length) return;
  let nextIdx = -1;
  if (e.key === 'Home') nextIdx = 0;
  else if (e.key === 'End') nextIdx = btns.length - 1;
  else {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (step) nextIdx = (i + step + btns.length) % btns.length;
  }
  if (nextIdx < 0) return;
  const next = btns[nextIdx];
  e.preventDefault();
  setWallpaperMotion(next.dataset.wpMotion);
  next.focus();
}

export function initWallpaperMotionControls() {
  syncWallpaperMotionUI();
  const btns = document.querySelectorAll('[data-wp-motion]');
  btns.forEach((btn) => {
    const el = /** @type {HTMLElement} */ (btn);
    if (el.dataset.wpMotionBound) return;
    el.dataset.wpMotionBound = '1';
    el.addEventListener('click', () => {
      setWallpaperMotion(el.dataset.wpMotion);
    });
    el.addEventListener('keydown', onWallpaperMotionKey);
  });
}

/** Reads the person's stored Sign-in screen background choice ('' = same as desktop, 'none', 'preset:id', 'shared:name'). */
export function readLoginBgChoice() {
  try {
    return sanitizePublicWallpaperChoice(localStorage.getItem(LOGIN_BG_KEY) || '');
  } catch {
    return '';
  }
}

/** Saves the person's Sign-in screen background choice and syncs it to their account. */
export function setLoginBgChoice(raw) {
  const clean = sanitizePublicWallpaperChoice(raw);
  try {
    if (clean) localStorage.setItem(LOGIN_BG_KEY, clean);
    else localStorage.removeItem(LOGIN_BG_KEY);
  } catch {
    /* storage blocked */
  }
  rememberCurrentWallpaper({ loginWp: clean });
  KibotoEventBus.emit('desktop-prefs:changed');
  if (!clean) {
    showToast(t('look.login_bg_toast_same', 'Sign-in screen now matches your desktop wallpaper'), 'info');
  } else if (clean === 'none') {
    showToast(t('look.login_bg_toast_plain', 'Sign-in screen set to theme gradient'), 'info');
  } else {
    showToast(t('look.login_bg_toast_set', 'Sign-in screen background updated'), 'success');
  }
}

/** Populates and syncs the Sign-in screen background <select> inside Settings -> Look -> Wallpaper. */
export function syncLoginBgSelect(files = _view.files || []) {
  const select = /** @type {HTMLSelectElement | null} */ (document.getElementById('wallpaper-login-bg-select'));
  if (!select) return;
  const current = readLoginBgChoice();
  const frag = document.createDocumentFragment();
  frag.append(
    new Option(t('look.login_bg_same', 'Same as desktop'), ''),
    new Option(t('look.login_bg_plain', 'Theme gradient only'), 'none')
  );
  if (Array.isArray(files) && files.length) {
    const sharedGroup = document.createElement('optgroup');
    sharedGroup.label = t('look.login_bg_group_shared', 'Shared wallpapers');
    for (const f of files) {
      sharedGroup.append(new Option(f, `shared:${f}`));
    }
    frag.append(sharedGroup);
  }
  const builtinGroup = document.createElement('optgroup');
  builtinGroup.label = t('look.login_bg_group_builtin', 'Built-in wallpapers');
  for (const wp of BUILTIN_WALLPAPERS) {
    builtinGroup.append(new Option(t(wp.nameKey, wp.fallbackName), `preset:${wp.id}`));
  }
  frag.append(builtinGroup);
  select.replaceChildren(frag);
  const hasMatch = Array.from(select.options).some((o) => o.value === current);
  select.value = hasMatch ? current : '';
}

/** Binds the Sign-in screen background selector inside Settings -> Look -> Wallpaper. */
export function initLoginBgControls() {
  const select = /** @type {HTMLSelectElement | null} */ (document.getElementById('wallpaper-login-bg-select'));
  if (!select) return;
  syncLoginBgSelect(_view.files || []);
  if (select.dataset.loginBgBound) return;
  select.dataset.loginBgBound = '1';
  select.addEventListener('change', () => {
    setLoginBgChoice(select.value);
  });
}
