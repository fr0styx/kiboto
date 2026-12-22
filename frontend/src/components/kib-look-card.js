/**
 * Settings -> Look -> Kib customizer card (lazy, owned by the settings locale part).
 * Renders live SVG previews for all 12 styles (6 Sharp 2D + 6 Curated 3D Tactile) with
 * category filtering, seasonal outfit selector, and desktop visibility toggle synced with Kib Settings.
 */
import { collectionFor } from './look-collections.js';
import { loadLook } from '../look.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import {
  DEFAULT_KIB_SEASON,
  KIB_STYLES,
  normalizeKibSeason,
  normalizeKibStyle,
  renderKibSvg,
} from './kib-buddy-skins.js';
import '../styles/kib-customizer-lazy.css';

const CHECK_SVG =
  '<svg class="ic ic-12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M5 12l5 5 9-10"/></svg>';

let _saveSeq = 0;
let _saveQueue = Promise.resolve();

/** Localized display name for each of the 12 Kib skins (literal t() calls stay inside settings locale part). */
function styleLabel(id) {
  switch (id) {
    case 'neo-flat':
      return t('kiblook.style_neo_flat', 'Neo-Flat Pop');
    case 'monoline-cad':
      return t('kiblook.style_monoline_cad', 'Monoline CAD');
    case 'pure-visor':
      return t('kiblook.style_pure_visor', 'Pure Visor');
    case 'swiss-flat':
      return t('kiblook.style_swiss_flat', 'Swiss Flat');
    case 'pixel-oled':
      return t('kiblook.style_pixel_oled', 'Pixel OLED');
    case 'ink-paper':
      return t('kiblook.style_ink_paper', 'Ink & Paper');
    case 'anodized-glass':
      return t('kiblook.style_anodized_glass', 'Anodized Glass');
    case 'liquid-glass':
      return t('kiblook.style_liquid_glass', 'Liquid Glass');
    case 'matte-ceramic':
      return t('kiblook.style_matte_ceramic', 'Matte Ceramic');
    case 'obsidian-carbon':
      return t('kiblook.style_obsidian_carbon', 'Obsidian Carbon');
    case 'soft-vinyl':
      return t('kiblook.style_soft_vinyl', 'Soft Vinyl');
    case 'holo-prism':
      return t('kiblook.style_holo_prism', 'Holo Prism');
    default:
      return id;
  }
}

/** Reads the current person's Kib mascot preferences with safe defaults. */
export function currentKibLookPrefs() {
  const kib = /** @type {any} */ (globalThis).kibotoUser?.preferences?.kib || {};
  return {
    buddy: kib.buddy !== false,
    style: normalizeKibStyle(kib.style || collectionFor(loadLook().theme)?.skin),
    season: normalizeKibSeason(kib.season),
  };
}

/**
 * Serialized partial save into preferences.kib with optimistic live update.
 * Uses a monotonic save token so a stale failed PUT never rolls back a newer edit.
 */
export async function saveKibLookChange(change) {
  const u = /** @type {any} */ (globalThis).kibotoUser;
  const before = { ...(u?.preferences?.kib || {}) };
  /** @type {Record<string, any>} */
  const partial = {};
  if (change.style !== undefined) partial.style = normalizeKibStyle(change.style);
  if (change.season !== undefined) partial.season = normalizeKibSeason(change.season);
  if (change.buddy !== undefined) partial.buddy = Boolean(change.buddy);

  const next = {
    season: DEFAULT_KIB_SEASON,
    buddy: true,
    ...before,
    ...partial,
  };

  const token = ++_saveSeq;

  const applyLocal = (k, emitChange = true) => {
    if (u) u.preferences = { ...(u.preferences || {}), kib: k };
    const buddyEl = document.getElementById('kib-buddy');
    if (buddyEl) buddyEl.hidden = k.buddy === false;
    const kibsBuddy = /** @type {HTMLInputElement | null} */ (document.getElementById('kibs-buddy'));
    if (kibsBuddy) kibsBuddy.checked = k.buddy !== false;
    KibotoEventBus.emit('boot:shown', { name: 'nokib', shown: k.buddy === false });
    if (emitChange) {
      KibotoEventBus.emit('kib:look-changed', {
        style: k.style,
        season: k.season,
        buddy: k.buddy !== false,
      });
    }
  };

  applyLocal(next);

  const samePerson = () => u?.id === /** @type {any} */ (globalThis).kibotoUser?.id;
  const run = _saveQueue.then(async () => {
    if (!samePerson()) return;
    try {
      await api.put('/api/auth/me/preferences', { kib: partial });
    } catch (err) {
      if (!samePerson()) return;
      if (token === _saveSeq) {
        applyLocal({
          season: DEFAULT_KIB_SEASON,
          buddy: true,
          ...before,
        });
      }
      showToast(
        t('kiblook.save_failed', 'Could not save Kib look: {error}', {
          error: /** @type {any} */ (err)?.message || '',
        }),
        'error'
      );
      throw err;
    }
  });
  _saveQueue = run.catch(() => {});
  return run;
}

/** Scrolls Settings -> Look to the Kib card and briefly highlights it. */
export function focusKibLookCard(doc = document) {
  const card = doc.getElementById('mgmt-pane-kib-look');
  if (!card) return;
  card.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
  card.classList.remove('is-highlighted');
  void card.offsetWidth;
  card.classList.add('is-highlighted');
  setTimeout(() => card.classList.remove('is-highlighted'), 1600);
}

let _pendingFocus = false;
let _focusListenerBound = false;

function bindFocusBus() {
  if (_focusListenerBound) return;
  _focusListenerBound = true;
  KibotoEventBus.on?.('kib:focus-look', () => {
    const card = document.getElementById('mgmt-pane-kib-look');
    if (card && card.offsetParent !== null) {
      setTimeout(() => focusKibLookCard(document), 40);
    } else {
      _pendingFocus = true;
      setTimeout(() => {
        if (!_pendingFocus) return;
        _pendingFocus = false;
        focusKibLookCard(document);
      }, 140);
    }
  });
}

bindFocusBus();

/**
 * Initializes the Settings -> Look -> Kib customizer card.
 * Idempotent per card element; syncs automatically with session:user and kib:look-changed.
 */
export function initKibLookCard(root = document) {
  const card = root.getElementById('mgmt-pane-kib-look');
  const grid = root.getElementById('look-kib-styles');
  const seasonSelect = /** @type {HTMLSelectElement | null} */ (root.getElementById('look-kib-season'));
  const buddyToggle = /** @type {HTMLInputElement | null} */ (root.getElementById('look-kib-buddy'));
  if (!card || !grid) return null;

  let activeFilter = 'all';
  let renderedSeason = '';

  const renderGrid = () => {
    const prefs = currentKibLookPrefs();
    renderedSeason = prefs.season;
    const frag = root.createDocumentFragment();
    const tag2d = t('kiblook.badge_2d', '2D');
    const tag3d = t('kiblook.badge_3d', '3D');

    for (const def of KIB_STYLES) {
      const btn = root.createElement('button');
      btn.type = 'button';
      btn.className = 'kib-skin-card';
      btn.dataset.kibStyle = def.id;
      btn.dataset.kibKind = def.kind;
      btn.setAttribute('role', 'radio');
      const isActive = prefs.style === def.id;
      btn.classList.toggle('active', isActive);
      btn.setAttribute('aria-checked', isActive ? 'true' : 'false');
      btn.hidden = activeFilter !== 'all' && def.kind !== activeFilter;

      const check = root.createElement('span');
      check.className = 'kib-skin-check';
      check.setAttribute('aria-hidden', 'true');
      const checkTpl = root.createElement('template');
      checkTpl.innerHTML = CHECK_SVG;
      check.appendChild(checkTpl.content);

      const preview = root.createElement('span');
      preview.className = 'kib-skin-preview';
      preview.setAttribute('aria-hidden', 'true');
      const svgTpl = root.createElement('template');
      svgTpl.innerHTML = renderKibSvg(def.id, prefs.season, { prefix: `kblook-${def.id}` });
      preview.appendChild(svgTpl.content);

      const name = root.createElement('span');
      name.className = 'kib-skin-name';
      name.textContent = styleLabel(def.id);

      const kind = root.createElement('span');
      kind.className = 'kib-skin-kind';
      kind.textContent = def.kind === '2d' ? tag2d : tag3d;

      btn.append(check, preview, name, kind);
      frag.appendChild(btn);
    }

    grid.replaceChildren(frag);
  };

  const syncControls = (forceRerender = false) => {
    const prefs = currentKibLookPrefs();
    if (buddyToggle) buddyToggle.checked = prefs.buddy;
    if (seasonSelect) seasonSelect.value = prefs.season;
    if (forceRerender || !grid.childElementCount || renderedSeason !== prefs.season) {
      renderGrid();
      return;
    }
    // Update active state in place so keyboard focus stays on the selected radio card
    grid.querySelectorAll('.kib-skin-card').forEach((el) => {
      const b = /** @type {HTMLElement} */ (el);
      const isActive = b.dataset.kibStyle === prefs.style;
      b.classList.toggle('active', isActive);
      b.setAttribute('aria-checked', isActive ? 'true' : 'false');
      b.hidden = activeFilter !== 'all' && b.dataset.kibKind !== activeFilter;
    });
  };

  if (!card.dataset.wired) {
    card.dataset.wired = '1';

    card.querySelectorAll('.kib-look-filter').forEach((el) => {
      el.addEventListener('click', () => {
        const filterBtn = /** @type {HTMLElement} */ (el);
        activeFilter = filterBtn.dataset.kibFilter || 'all';
        card.querySelectorAll('.kib-look-filter').forEach((b) => {
          const on = b === filterBtn;
          b.classList.toggle('active', on);
          b.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
        syncControls(false);
      });
    });

    grid.addEventListener('click', (e) => {
      const btn = e.target instanceof Element ? e.target.closest('.kib-skin-card') : null;
      if (!(btn instanceof HTMLElement)) return;
      const style = btn.dataset.kibStyle;
      if (!style) return;
      saveKibLookChange({ style }).catch(() => {});
    });

    seasonSelect?.addEventListener('change', () => {
      saveKibLookChange({ season: seasonSelect.value }).catch(() => {});
    });

    buddyToggle?.addEventListener('change', () => {
      saveKibLookChange({ buddy: buddyToggle.checked }).catch(() => {});
    });

    KibotoEventBus.on?.('session:user', () => syncControls(true));
    KibotoEventBus.on?.('desktop_theme:changed', () => syncControls(false));
    KibotoEventBus.on?.('kib:look-changed', () => syncControls(false));
  }

  syncControls(false);

  if (_pendingFocus) {
    _pendingFocus = false;
    setTimeout(() => focusKibLookCard(root), 30);
  }
  return card;
}
