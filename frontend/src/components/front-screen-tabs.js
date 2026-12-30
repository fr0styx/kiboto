/**
 * Self-contained native tab renderers for Front Panel (front-screen-app.js).
 * Replaces fragile DOM-moving portals from #mgmt-sec-hardware so Front Panel and Settings
 * can stay open simultaneously without stealing DOM nodes, losing focus, or corrupting state.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { formatFixed } from '../format.js';
import { state } from '../state.js';
import { showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { overwriteWarning } from './settings.js';

const rgbHex = (r, g, b) => `#${[r, g, b].map((v) => v.toString(16).padStart(2, '0')).join('')}`;
const LED_SWATCHES = [
  rgbHex(59, 130, 246),
  rgbHex(34, 197, 94),
  rgbHex(245, 158, 11),
  rgbHex(239, 68, 68),
  rgbHex(168, 85, 247),
  rgbHex(6, 182, 212),
  rgbHex(248, 250, 252),
];
const DEFAULT_RGB = LED_SWATCHES[0];

/** Normalizes a 6-char hex color string with or without a leading '#' into '#rrggbb', or '' if invalid. */
export function normalizeHexColor(raw) {
  const clean = String(raw || '')
    .trim()
    .replace(/^#/, '');
  return /^[0-9a-f]{6}$/i.test(clean) ? `#${clean.toLowerCase()}` : '';
}

/** Formats a media slot badge string matching dashboard.js. */
export function formatMediaSlotSummary(slots) {
  const s = slots || {};
  const parts = [];
  for (const [key, label] of [
    ['sd', 'SD'],
    ['tf', 'TF'],
  ]) {
    const info = s[key];
    if (info && info.dev) {
      const gb = info.size ? `${formatFixed(Number(info.size) / 1e9, 1)} GB` : '';
      parts.push(gb ? `${label}: ${gb}` : `${label}: ${info.dev}`);
    }
  }
  return parts.length ? parts.join(' · ') : t('fscr.no_card', 'No memory card inserted');
}

/**
 * Mounts a self-contained start-up/shutdown animation card directly inside Front Panel's slot.
 * Never steals #lcd-splash-card from Settings.
 * @param {HTMLElement} slot
 */
export function renderNativeSplash(slot) {
  if (!slot || slot.querySelector('[data-fsapp-splash]')) return false;
  const card = document.createElement('section');
  card.className = 'sec-advisor-card fw-card fsapp-native-splash';
  card.dataset.fsappSplash = '1';
  card.hidden = true;
  slot.append(card);
  import('./lcd-splash-card.js').then((m) => m.renderLcdSplashCard(card)).catch(() => {});
  return true;
}

/**
 * Mounts self-contained extra screen controls under "More" in the Screen tab.
 * Uses real backend keys from /api/system/client-preferences (`lcd_screen_look`, `lcd_custom_accent`).
 * @param {HTMLElement} slot
 * @param {boolean} readOnly
 */
export async function renderNativeScreenMore(slot, readOnly) {
  if (!slot || slot.dataset.mounted === '1') return false;
  slot.dataset.mounted = '1';
  const roTitle = readOnly ? t('fscr.admin_only', 'Only administrators can change this.') : '';
  const dis = readOnly ? html`disabled title="${roTitle}"` : '';

  slot.innerHTML = String(html`
    <div class="fsapp-native-grid">
      <section class="fsapp-card">
        <h3 class="fsapp-sub-h">${t('fscr.more_display_h', 'Display details')}</h3>
        <div class="fsapp-row">
          <label class="fsapp-label" for="fsapp-more-style">${t('fscr.more_style', 'Layout style')}</label>
          <select id="fsapp-more-style" class="tz-select-input fsapp-select" ${dis}>
            <option value="cards">${t('fscr.look_cards', 'Cards')}</option>
            <option value="big">${t('fscr.look_big', 'Big and clear')}</option>
          </select>
        </div>
        <div class="fsapp-row">
          <label class="fsapp-label" for="fsapp-more-accent">${t('fscr.more_accent', 'Custom accent colour')}</label>
          <input type="color" id="fsapp-more-accent" class="fsapp-color-input" value="${DEFAULT_RGB}" ${dis} />
        </div>
      </section>
      <section class="fsapp-card">
        <h3 class="fsapp-sub-h">${t('fscr.more_clock_h', 'Clock & time zone')}</h3>
        <p class="fsapp-small">${t('fscr.more_clock_desc', 'The front screen clock follows this Kiboto’s system time zone and 12/24-hour setting.')}</p>
        <button type="button" class="btn-pill-toggle is-small is-ghost" data-fsapp-jump="mgmt-pane-sys-time">
          ${t('fscr.open_time_settings', 'Open Date & time in Settings ›')}
        </button>
      </section>
    </div>
  `);

  const styleSel = /** @type {HTMLSelectElement | null} */ (slot.querySelector('#fsapp-more-style'));
  const accentInp = /** @type {HTMLInputElement | null} */ (slot.querySelector('#fsapp-more-accent'));

  try {
    const res = await api.get('/api/system/client-preferences');
    const prefs = res && typeof res.preferences === 'object' ? res.preferences : res || {};
    const look = String(prefs.lcd_screen_look || '');
    if (styleSel && (look === 'cards' || look === 'big')) styleSel.value = look;
    const accent = normalizeHexColor(prefs.lcd_custom_accent);
    if (accentInp && accent) accentInp.value = accent;
  } catch {
    // defaults remain shown
  }

  styleSel?.addEventListener('change', async () => {
    try {
      await api.post('/api/system/client-preferences', { lcd_screen_look: styleSel.value });
      KibotoEventBus.emit('screen:layout_style_changed', styleSel.value);
      showToast(t('fscr.saved', 'Front screen updated.'), 'success');
    } catch (err) {
      showToast(
        t('front.failed', "That wasn't changed: {error}", { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  });

  accentInp?.addEventListener('change', async () => {
    try {
      await api.post('/api/system/client-preferences', { lcd_custom_accent: accentInp.value });
      KibotoEventBus.emit('lcd_theme:changed');
      showToast(t('fscr.saved', 'Front screen updated.'), 'success');
    } catch (err) {
      showToast(
        t('front.failed', "That wasn't changed: {error}", { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  });

  slot.querySelector('[data-fsapp-jump]')?.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.currentTarget).dataset.fsappJump;
    if (target) /** @type {any} */ (window).openManagementWindow?.(target);
  });
  return true;
}

/**
 * Mounts self-contained Front Light controls inside #fsapp-pane-light.
 * Matches backend/hardware/led.py modes (`solid`, `breathe`, `flow`, `chase`, `gradient`, `flashing`, `rainbow`)
 * and normalizes 6-char hex color values with or without '#'.
 * @param {HTMLElement} slot
 * @param {boolean} readOnly
 */
export async function renderNativeLightTab(slot, readOnly) {
  if (!slot || slot.dataset.mounted === '1') return false;
  slot.dataset.mounted = '1';
  const roTitle = readOnly ? t('fscr.admin_only', 'Only administrators can change this.') : '';
  const dis = readOnly ? html`disabled title="${roTitle}"` : '';

  slot.innerHTML = String(html`
    <div class="fsapp-native-stack">
      <section class="fsapp-card">
        <div class="fsapp-tr">
          <div>
            <span class="fsapp-label" id="fsapp-led-power-label">${t('front.light', 'Front light')}</span>
            <span class="fsapp-small">${t('front.light_help', 'Turns the light bar on the front of the server on or off.')}</span>
          </div>
          <label class="switch">
            <input type="checkbox" role="switch" id="fsapp-led-power" aria-labelledby="fsapp-led-power-label" ${dis} />
            <span class="toggle-slider"></span>
          </label>
        </div>

        <div class="fsapp-row">
          <label class="fsapp-label" for="fsapp-led-mode">${t('fscr.led_mode', 'Effect')}</label>
          <select id="fsapp-led-mode" class="tz-select-input fsapp-select" ${dis}>
            <option value="solid">${t('fscr.led_solid', 'Solid colour')}</option>
            <option value="breathe">${t('fscr.led_breathing', 'Gentle breathing')}</option>
            <option value="flow">${t('fscr.led_flow', 'Flow')}</option>
            <option value="chase">${t('fscr.led_chase', 'Chase')}</option>
            <option value="gradient">${t('fscr.led_gradient', 'Gradient')}</option>
            <option value="flashing">${t('fscr.led_pulse', 'Pulse')}</option>
            <option value="rainbow" data-led-rainbow>${t('fscr.led_rainbow', 'Rainbow')}</option>
          </select>
        </div>

        <div class="fsapp-row">
          <span class="fsapp-label" id="fsapp-led-bri-label">${t('fscr.brightness', 'Brightness')}</span>
          <span class="fsapp-val" data-fsapp-led-bri-val>80 %</span>
        </div>
        <input type="range" class="custom-slider fsapp-range" id="fsapp-led-bri" min="0" max="100" step="1" value="80" aria-labelledby="fsapp-led-bri-label" ${dis} />

        <div class="fsapp-row">
          <label class="fsapp-label" for="fsapp-led-color">${t('fscr.led_color', 'Colour')}</label>
          <div class="fsapp-swatches">
            ${LED_SWATCHES.map(
              (hex) =>
                html`<button type="button" class="fsapp-swatch" data-led-swatch="${hex}" aria-label="${hex}" ${dis}></button>`
            )}
            <input type="color" id="fsapp-led-color" class="fsapp-color-input" value="${DEFAULT_RGB}" ${dis} />
          </div>
        </div>
      </section>
    </div>
  `);

  const powerEl = /** @type {HTMLInputElement | null} */ (slot.querySelector('#fsapp-led-power'));
  const modeEl = /** @type {HTMLSelectElement | null} */ (slot.querySelector('#fsapp-led-mode'));
  const briEl = /** @type {HTMLInputElement | null} */ (slot.querySelector('#fsapp-led-bri'));
  const briVal = slot.querySelector('[data-fsapp-led-bri-val]');
  const colorEl = /** @type {HTMLInputElement | null} */ (slot.querySelector('#fsapp-led-color'));

  const syncLed = (data) => {
    if (!data || typeof data !== 'object') return;
    if (powerEl) powerEl.checked = data.power !== 'off';
    const rainbowOpt = slot.querySelector('[data-led-rainbow]');
    if (rainbowOpt && data.rainbow_offered === false) rainbowOpt.remove();
    if (modeEl && data.mode) {
      const m = String(data.mode);
      if ([...modeEl.options].some((o) => o.value === m)) modeEl.value = m;
    }
    if (briEl && typeof data.brightness === 'number') {
      briEl.value = String(data.brightness);
      if (briVal) briVal.textContent = `${data.brightness} %`;
    }
    const hex = normalizeHexColor(data.color);
    if (colorEl && hex) {
      colorEl.value = hex;
    }
  };

  const saveLed = async (patch) => {
    try {
      const updated = await api.post('/api/led', patch);
      syncLed(updated);
    } catch (err) {
      showToast(
        t('front.failed', "That wasn't changed: {error}", { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  };

  powerEl?.addEventListener('change', () => saveLed({ power: powerEl.checked ? 'on' : 'off' }));
  modeEl?.addEventListener('change', () => saveLed({ mode: modeEl.value }));
  briEl?.addEventListener('input', () => {
    if (briVal) briVal.textContent = `${briEl.value} %`;
  });
  briEl?.addEventListener('change', () => saveLed({ brightness: Number(briEl.value) }));
  colorEl?.addEventListener('change', () => saveLed({ color: colorEl.value.replace(/^#/, '') }));
  slot.querySelectorAll('[data-led-swatch]').forEach((btn) => {
    const hex = /** @type {HTMLElement} */ (btn).dataset.ledSwatch || '';
    if (hex) /** @type {HTMLElement} */ (btn).style.setProperty('--swatch-bg', hex);
    btn.addEventListener('click', () => {
      if (colorEl && hex) colorEl.value = hex;
      if (hex) saveLed({ color: hex.replace(/^#/, '') });
    });
  });

  try {
    syncLed(await api.get('/api/led'));
  } catch {
    // keep defaults if unavailable
  }
  return true;
}

/**
 * Mounts self-contained Copy Button controls inside #fsapp-pane-copy.
 * @param {HTMLElement} slot
 * @param {boolean} readOnly
 */
export async function renderNativeCopyTab(slot, readOnly) {
  if (!slot || slot.dataset.mounted === '1') return false;
  slot.dataset.mounted = '1';
  const roTitle = readOnly ? t('fscr.admin_only', 'Only administrators can change this.') : '';
  const dis = readOnly ? html`disabled title="${roTitle}"` : '';

  slot.innerHTML = String(html`
    <div class="fsapp-native-stack">
      <section class="fsapp-card">
        <div class="fsapp-tr">
          <div>
            <span class="fsapp-label" id="fsapp-copy-en-label">${t('settings.tab_buttons_title', 'Copy button')}</span>
            <span class="fsapp-small">${t('settings.tab_buttons_desc', 'What the copy button on the front does with a memory card.')}</span>
          </div>
          <div class="fsapp-copy-toggle-wrap">
            <span class="fsapp-val" data-fsapp-copy-state>${t('stg.copy_off', 'Off')}</span>
            <label class="switch">
              <input type="checkbox" role="switch" id="fsapp-copy-enabled" aria-labelledby="fsapp-copy-en-label" ${dis} />
              <span class="toggle-slider"></span>
            </label>
          </div>
        </div>

        <div class="fsapp-copy-slot-bar">
          <span class="fsapp-small" data-fsapp-media-badge>${formatMediaSlotSummary(state.latestStats?.media_slots)}</span>
          <div class="fsapp-copy-actions">
            <button type="button" class="btn-pill-toggle is-small is-ghost" data-fsapp-copy-act="rescan" ${dis}>${t('ui.scan', 'Scan')}</button>
            <button type="button" class="btn-pill-toggle is-small is-primary" data-fsapp-copy-act="start" ${dis}>${t('fscr.copy_now', 'Copy now')}</button>
            <button type="button" class="btn-pill-toggle is-small is-ghost" data-fsapp-copy-act="eject" ${dis}>${t('fscr.eject', 'Eject')}</button>
          </div>
        </div>
      </section>

      <section class="fsapp-card" data-fsapp-copy-opts>
        <div class="fsapp-row">
          <label class="fsapp-label" for="fsapp-copy-src">${t('fscr.copy_source', 'Card slot')}</label>
          <select id="fsapp-copy-src" class="tz-select-input fsapp-select" ${dis}>
            <option value="sd">SD</option>
            <option value="tf">${t('fscr.slot_tf', 'TF (microSD)')}</option>
          </select>
        </div>
        <div class="fsapp-row">
          <label class="fsapp-label" for="fsapp-copy-dst">${t('fscr.copy_dest', 'Destination folder')}</label>
          <input type="text" id="fsapp-copy-dst" class="tz-select-input fsapp-text-input" placeholder="/mnt/user/imports" ${dis} />
        </div>
        <div class="fsapp-row">
          <label class="fsapp-label" for="fsapp-copy-collision">${t('fscr.copy_existing', 'If a file already exists')}</label>
          <select id="fsapp-copy-collision" class="tz-select-input fsapp-select" ${dis}>
            <option value="skip">${t('fscr.col_skip', 'Skip it')}</option>
            <option value="rename">${t('fscr.col_rename', 'Keep both')}</option>
            <option value="overwrite">${t('fscr.col_overwrite', 'Replace it')}</option>
          </select>
        </div>
        <p class="fsapp-warn-note" data-fsapp-overwrite-warn hidden></p>
        <div class="fsapp-tr">
          <span class="fsapp-label" id="fsapp-copy-exif-l">${t('fscr.copy_exif', 'Sort photos by date taken (EXIF)')}</span>
          <label class="switch"><input type="checkbox" role="switch" id="fsapp-copy-exif" aria-labelledby="fsapp-copy-exif-l" ${dis} /><span class="toggle-slider"></span></label>
        </div>
        <div class="fsapp-tr">
          <span class="fsapp-label" id="fsapp-copy-auto-l">${t('fscr.copy_auto', 'Start copying automatically when inserted')}</span>
          <label class="switch"><input type="checkbox" role="switch" id="fsapp-copy-auto" aria-labelledby="fsapp-copy-auto-l" ${dis} /><span class="toggle-slider"></span></label>
        </div>
        <div class="fsapp-tr">
          <span class="fsapp-label" id="fsapp-copy-confirm-l">${t('fscr.copy_confirm', 'Ask before copying')}</span>
          <label class="switch"><input type="checkbox" role="switch" id="fsapp-copy-confirm" aria-labelledby="fsapp-copy-confirm-l" ${dis} /><span class="toggle-slider"></span></label>
        </div>
      </section>
    </div>
  `);

  const enabledEl = /** @type {HTMLInputElement | null} */ (slot.querySelector('#fsapp-copy-enabled'));
  const srcEl = /** @type {HTMLSelectElement | null} */ (slot.querySelector('#fsapp-copy-src'));
  const dstEl = /** @type {HTMLInputElement | null} */ (slot.querySelector('#fsapp-copy-dst'));
  const colEl = /** @type {HTMLSelectElement | null} */ (slot.querySelector('#fsapp-copy-collision'));
  const exifEl = /** @type {HTMLInputElement | null} */ (slot.querySelector('#fsapp-copy-exif'));
  const autoEl = /** @type {HTMLInputElement | null} */ (slot.querySelector('#fsapp-copy-auto'));
  const confirmEl = /** @type {HTMLInputElement | null} */ (slot.querySelector('#fsapp-copy-confirm'));
  const stateEl = slot.querySelector('[data-fsapp-copy-state]');
  const optsSec = /** @type {HTMLElement | null} */ (slot.querySelector('[data-fsapp-copy-opts]'));
  const warnEl = /** @type {HTMLElement | null} */ (slot.querySelector('[data-fsapp-overwrite-warn]'));

  const currentCfg = () => ({
    enabled: Boolean(enabledEl?.checked),
    action: 'copy',
    source: srcEl?.value || 'sd',
    dest: dstEl?.value.trim() || undefined,
    use_exif: exifEl ? exifEl.checked : true,
    auto_ingest: Boolean(autoEl?.checked),
    require_confirmation: confirmEl ? confirmEl.checked : true,
    on_collision: colEl?.value || 'skip',
  });

  const syncUi = (cfg) => {
    const on = Boolean(cfg.enabled);
    if (enabledEl) enabledEl.checked = on;
    if (srcEl && cfg.source) srcEl.value = cfg.source;
    if (dstEl && cfg.dest !== undefined) dstEl.value = cfg.dest || '';
    if (colEl && cfg.on_collision) colEl.value = cfg.on_collision;
    if (exifEl) exifEl.checked = cfg.use_exif !== false;
    if (autoEl) autoEl.checked = Boolean(cfg.auto_ingest);
    if (confirmEl) confirmEl.checked = cfg.require_confirmation !== false;
    if (stateEl) stateEl.textContent = on ? t('stg.copy_on', 'On') : t('stg.copy_off', 'Off');
    if (optsSec) optsSec.toggleAttribute('inert', !on);
    if (warnEl) {
      const w = overwriteWarning(cfg);
      warnEl.textContent = w;
      warnEl.hidden = !w;
    }
  };

  const saveCfg = async () => {
    const cfg = currentCfg();
    syncUi(cfg);
    try {
      await api.post('/api/buttons', cfg);
      showToast(t('toast.button_configuration_saved', 'Button configuration saved'), 'success');
    } catch (err) {
      showToast(
        t('toast.config_error', 'Config error: {error}', { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  };

  for (const el of [enabledEl, srcEl, dstEl, colEl, exifEl, autoEl, confirmEl]) {
    el?.addEventListener('change', saveCfg);
  }

  slot.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLButtonElement | null} */ (
      /** @type {HTMLElement} */ (e.target).closest('[data-fsapp-copy-act]')
    );
    if (!btn || btn.disabled) return;
    const act = btn.dataset.fsappCopyAct;
    btn.disabled = true;
    try {
      if (act === 'rescan') {
        await api.post('/api/copy/rescan');
        KibotoEventBus.emit('media:slots_rescanned');
        showToast(t('media.scan_complete', 'Media slots rescanned.'), 'info');
      } else if (act === 'start') {
        await api.post('/api/copy/start', {
          source: srcEl?.value || 'sd',
          dest: dstEl?.value.trim() || '/mnt/user/',
          use_exif: exifEl ? exifEl.checked : true,
        });
        showToast(t('media.copy_started', 'Starting ingest from media slot…'), 'success');
      } else if (act === 'eject') {
        const src = srcEl?.value || 'sd';
        await api.post('/api/copy/eject', { slot: src });
        KibotoEventBus.emit('media:slot_ejected', src);
        showToast(t('media.ejected', 'Card safely unmounted and ejected. You can now remove it.'), 'info');
      }
    } catch (err) {
      showToast(/** @type {any} */ (err)?.message || String(err), 'error');
    } finally {
      btn.disabled = readOnly;
    }
  });

  try {
    syncUi((await api.get('/api/buttons')) || {});
  } catch {
    syncUi({});
  }
  return true;
}

/** Updates the live media-slot badge inside an already-mounted Copy tab. */
export function updateNativeCopySlots(root, slots = state.latestStats?.media_slots) {
  const badge = root?.querySelector('[data-fsapp-media-badge]');
  if (badge) badge.textContent = formatMediaSlotSummary(slots);
}
