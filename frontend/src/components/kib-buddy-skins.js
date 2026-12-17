/**
 * Lazy visual skins & seasonal outfits for Kib on the desktop (0 bytes on first load).
 * Pure rendering + season date resolution: zero i18n calls here so locale-parts.mjs keeps
 * Look customizer strings strictly inside the settings chunk.
 */
import '../styles/themes/kib-skins.css';

export const DEFAULT_KIB_STYLE = 'neo-flat';
export const DEFAULT_KIB_SEASON = 'auto';

/** @typedef {'2d' | '3d'} KibStyleKind */
/** @typedef {{ id: string, kind: KibStyleKind, name: string, desc: string }} KibStyleDef */

/** @type {readonly KibStyleDef[]} */
export const KIB_STYLES = Object.freeze([
  // 6 Sharp 2D
  { id: 'neo-flat', kind: '2d', name: 'Neo-Flat Pop', desc: 'Crisp teal blocks, dark keyline & hard shadow' },
  { id: 'monoline-cad', kind: '2d', name: 'Monoline CAD', desc: 'Architectural 2px line art for Dark & Light' },
  { id: 'pure-visor', kind: '2d', name: 'Pure Visor', desc: 'Sleek dark visor with oversized expressive eyes' },
  { id: 'swiss-flat', kind: '2d', name: 'Swiss Flat', desc: 'Canonical two-module flat mark, zero gradients' },
  { id: 'pixel-oled', kind: '2d', name: 'Pixel OLED', desc: 'Crisp dot-matrix faceplate & pixel smile arcs' },
  { id: 'ink-paper', kind: '2d', name: 'Ink & Paper', desc: 'High-contrast editorial badge adapting to mode' },
  // 6 Curated 3D Tactile
  { id: 'anodized-glass', kind: '3d', name: 'Anodized Glass', desc: 'Brushed teal metal rim & glossy OLED visor' },
  { id: 'liquid-glass', kind: '3d', name: 'Liquid Glass', desc: 'Refractive crystal bezel & floating OLED core' },
  { id: 'matte-ceramic', kind: '3d', name: 'Matte Ceramic', desc: 'Warm porcelain stone housing & amber LED' },
  { id: 'obsidian-carbon', kind: '3d', name: 'Obsidian Carbon', desc: 'Machined dark graphite & electric cyan eyes' },
  { id: 'soft-vinyl', kind: '3d', name: 'Soft Vinyl', desc: 'Satin-shaded tactile desk toy & joyful eyes' },
  { id: 'holo-prism', kind: '3d', name: 'Holo Prism', desc: 'Iridescent cyan-violet-amber metallic shell' },
]);

/** @type {readonly string[]} */
export const KIB_SEASONS = Object.freeze([
  'auto',
  'off',
  'winter',
  'newyear',
  'valentine',
  'spring',
  'summer',
  'halloween',
  'autumn',
]);

const STYLE_IDS = new Set(KIB_STYLES.map((s) => s.id));
const SEASON_IDS = new Set(KIB_SEASONS);

/**
 * Validates a Kib mascot style ID, falling back to Neo-Flat Pop.
 * @param {unknown} id
 * @returns {string}
 */
export function normalizeKibStyle(id) {
  const s = typeof id === 'string' ? id.trim() : '';
  return STYLE_IDS.has(s) ? s : DEFAULT_KIB_STYLE;
}

/**
 * Validates a Kib seasonal outfit mode, falling back to 'auto'.
 * @param {unknown} mode
 * @returns {string}
 */
export function normalizeKibSeason(mode) {
  const s = typeof mode === 'string' ? mode.trim() : '';
  return SEASON_IDS.has(s) ? s : DEFAULT_KIB_SEASON;
}

/**
 * Resolves the active seasonal prop name for a given mode and date, or null for everyday Kib.
 * @param {string} [seasonMode]
 * @param {Date} [now]
 * @returns {'winter'|'newyear'|'valentine'|'spring'|'summer'|'halloween'|'autumn'|null}
 */
export function resolveSeasonalProp(seasonMode = DEFAULT_KIB_SEASON, now = new Date()) {
  const mode = normalizeKibSeason(seasonMode);
  if (mode === 'off') return null;
  if (mode !== 'auto') return /** @type {any} */ (mode);
  const d = now instanceof Date && !Number.isNaN(now.getTime()) ? now : new Date();
  const m = d.getMonth() + 1;
  const day = d.getDate();
  if (m === 12 && day >= 1 && day <= 30) return 'winter';
  if ((m === 12 && day === 31) || (m === 1 && day >= 1 && day <= 5)) return 'newyear';
  if (m === 2 && day >= 10 && day <= 16) return 'valentine';
  if ((m === 3 && day >= 20) || m === 4 || m === 5) return 'spring';
  if ((m === 6 && day >= 21) || m === 7 || m === 8) return 'summer';
  if (m === 10 && day >= 15 && day <= 31) return 'halloween';
  if (m === 11) return 'autumn';
  return null;
}

/**
 * Standard pill eyes + smiling hover arcs, positioned inside the visor.
 * @param {string} eyeColor
 * @param {{ y?: number, h?: number, w?: number, lx?: number, rx?: number, smileY?: number, pixel?: boolean }} [cfg]
 */
function eyesGroup(eyeColor, cfg = {}) {
  const y = cfg.y ?? 18.5;
  const h = cfg.h ?? 10.5;
  const w = cfg.w ?? 6.2;
  const lx = cfg.lx ?? 21.5;
  const rx = cfg.rx ?? 36.3;
  const smileY = cfg.smileY ?? 25.5;
  if (cfg.pixel) {
    return `<g class="kb-eyes">
      <g class="kb-pill" fill="${eyeColor}">
        <rect x="20" y="18" width="4" height="4"/><rect x="24" y="18" width="4" height="4"/>
        <rect x="20" y="22" width="4" height="4"/><rect x="24" y="22" width="4" height="4"/>
        <rect x="20" y="26" width="4" height="3"/><rect x="24" y="26" width="4" height="3"/>
        <rect x="36" y="18" width="4" height="4"/><rect x="40" y="18" width="4" height="4"/>
        <rect x="36" y="22" width="4" height="4"/><rect x="40" y="22" width="4" height="4"/>
        <rect x="36" y="26" width="4" height="3"/><rect x="40" y="26" width="4" height="3"/>
      </g>
      <g class="kb-smile" fill="${eyeColor}">
        <rect x="19" y="24" width="3" height="3"/><rect x="22" y="21" width="4" height="3"/><rect x="26" y="24" width="3" height="3"/>
        <rect x="35" y="24" width="3" height="3"/><rect x="38" y="21" width="4" height="3"/><rect x="42" y="24" width="3" height="3"/>
      </g>
    </g>`;
  }
  const rnd = (n) => Math.round(n * 100) / 100;
  const r = rnd(w / 2);
  const lc = lx + w / 2;
  const rc = rx + w / 2;
  const sy = rnd(smileY - 5.8);
  return `<g class="kb-eyes">
    <g class="kb-pill" fill="${eyeColor}">
      <rect class="kb-eye" x="${lx}" y="${y}" width="${w}" height="${h}" rx="${r}"/>
      <rect class="kb-eye" x="${rx}" y="${y}" width="${w}" height="${h}" rx="${r}"/>
    </g>
    <g class="kb-smile" fill="none" stroke="${eyeColor}" stroke-width="2.7" stroke-linecap="round" stroke-linejoin="round">
      <path d="M${rnd(lc - 4.2)} ${smileY} Q${rnd(lc)} ${sy} ${rnd(lc + 4.2)} ${smileY}"/>
      <path d="M${rnd(rc - 4.2)} ${smileY} Q${rnd(rc)} ${sy} ${rnd(rc + 4.2)} ${smileY}"/>
    </g>
  </g>`;
}

/**
 * Seasonal outfit SVG overlay fitted strictly inside viewBox="0 -10 64 78".
 * @param {string | null} season
 */
function seasonalPropSvg(season) {
  switch (season) {
    case 'winter':
      return `<g class="kb-prop kb-prop-winter">
        <path d="M16 7 C20 -5 36 -8 48 1 L44 6 C35 2 25 4 19 8 Z" fill="var(--kib-santa-red)"/>
        <path d="M35 -4 C41 -4 45 -1 48 1 L44 6 C41 4 38 3 34 2 Z" fill="var(--kib-santa-shade)"/>
        <rect x="14" y="4.5" width="33" height="5" rx="2.5" fill="var(--kib-santa-trim)"/>
        <circle cx="50" cy="3.5" r="3.6" fill="var(--kib-santa-trim)"/>
        <circle class="kb-snow kb-snow-1" cx="9" cy="-3" r="1.6" fill="var(--kib-snow)"/>
        <circle class="kb-snow kb-snow-2" cx="56" cy="-5" r="1.4" fill="var(--kib-snow)"/>
        <circle class="kb-snow kb-snow-3" cx="58" cy="14" r="1.3" fill="var(--kib-snow)"/>
      </g>`;
    case 'newyear':
      return `<g class="kb-prop kb-prop-newyear">
        <path d="M22 7 L34 -8 L44 7 Z" fill="var(--kib-ny-hat)"/>
        <path d="M26 2 L39 0.5 L41 4 L24 5.5 Z" fill="var(--kib-ny-gold)"/>
        <path d="M29.5 -2.5 L36.5 -3.5 L37.8 -1 L28.2 0 Z" fill="var(--kib-ny-cyan)"/>
        <circle cx="34" cy="-8.2" r="2.2" fill="var(--kib-ny-gold)"/>
        <path class="kb-spark kb-spark-1" d="M12 -4 L13.2 -1.2 L16 0 L13.2 1.2 L12 4 L10.8 1.2 L8 0 L10.8 -1.2 Z" fill="var(--kib-ny-gold)"/>
        <path class="kb-spark kb-spark-2" d="M53 -3 L54 -0.8 L56.2 0.2 L54 1.2 L53 3.4 L52 1.2 L49.8 0.2 L52 -0.8 Z" fill="var(--kib-ny-cyan)"/>
      </g>`;
    case 'valentine':
      return `<g class="kb-prop kb-prop-valentine">
        <g class="kb-val-hearts" fill="var(--kib-val-heart)">
          <path d="M24.6 28.4 C24.6 28.4 19.6 24.9 19.6 21.8 A2.6 2.6 0 0 1 24.6 20.8 A2.6 2.6 0 0 1 29.6 21.8 C29.6 24.9 24.6 28.4 24.6 28.4 Z"/>
          <path d="M39.4 28.4 C39.4 28.4 34.4 24.9 34.4 21.8 A2.6 2.6 0 0 1 39.4 20.8 A2.6 2.6 0 0 1 44.4 21.8 C44.4 24.9 39.4 28.4 39.4 28.4 Z"/>
        </g>
        <path class="kb-spark kb-spark-1" d="M51 3.5 C51 3.5 47.4 1 47.4 -1.2 A1.9 1.9 0 0 1 51 -1.9 A1.9 1.9 0 0 1 54.6 -1.2 C54.6 1 51 3.5 51 3.5 Z" fill="var(--kib-val-glow)"/>
      </g>`;
    case 'spring':
      return `<g class="kb-prop kb-prop-spring kb-sway">
        <g transform="translate(14 6)">
          <ellipse cx="0" cy="-4.6" rx="2.7" ry="4" fill="var(--kib-sakura)"/>
          <ellipse cx="4.4" cy="-1.4" rx="2.7" ry="4" transform="rotate(72 4.4 -1.4)" fill="var(--kib-sakura)"/>
          <ellipse cx="2.7" cy="3.8" rx="2.7" ry="4" transform="rotate(144 2.7 3.8)" fill="var(--kib-sakura-deep)"/>
          <ellipse cx="-2.7" cy="3.8" rx="2.7" ry="4" transform="rotate(-144 -2.7 3.8)" fill="var(--kib-sakura)"/>
          <ellipse cx="-4.4" cy="-1.4" rx="2.7" ry="4" transform="rotate(-72 -4.4 -1.4)" fill="var(--kib-sakura-deep)"/>
          <circle cx="0" cy="0" r="2.2" fill="var(--kib-sakura-core)"/>
        </g>
      </g>`;
    case 'summer':
      return `<g class="kb-prop kb-prop-summer">
        <rect x="16" y="17" width="14.2" height="11.6" rx="3.2" fill="var(--kib-shade-lens)" stroke="var(--kib-shade-frame)" stroke-width="1.8"/>
        <rect x="33.8" y="17" width="14.2" height="11.6" rx="3.2" fill="var(--kib-shade-lens)" stroke="var(--kib-shade-frame)" stroke-width="1.8"/>
        <path d="M30.2 21 H33.8 M12.5 20.5 H16 M48 20.5 H51.5" stroke="var(--kib-shade-frame)" stroke-width="1.8" stroke-linecap="round"/>
        <path d="M19.2 25.8 L24 19.6 M37 25.8 L41.8 19.6" stroke="var(--kib-shade-glint)" stroke-width="1.6" stroke-linecap="round"/>
      </g>`;
    case 'halloween':
      return `<g class="kb-prop kb-prop-halloween">
        <ellipse cx="32" cy="7.5" rx="23" ry="3.8" fill="var(--kib-witch-rim)"/>
        <path d="M18 7.5 L30 -8.5 L41 -4.5 L35 -2 L45 7.5 Z" fill="var(--kib-witch-hat)"/>
        <path d="M20.5 4.2 H43.5 L44.5 7.2 H19.5 Z" fill="var(--kib-witch-band)"/>
        <rect x="29.5" y="3.8" width="5" height="3.8" rx="0.8" fill="none" stroke="var(--kib-witch-hat)" stroke-width="1.2"/>
      </g>`;
    case 'autumn':
      return `<g class="kb-prop kb-prop-autumn kb-sway">
        <g transform="translate(49 6) rotate(18)">
          <path d="M0 -8 L2.2 -3.2 L7.2 -4.2 L4.4 0.5 L7.5 3.6 L2 3.2 L0.8 6.5 L-0.8 6.5 L-2 3.2 L-7.5 3.6 L-4.4 0.5 L-7.2 -4.2 L-2.2 -3.2 Z" fill="var(--kib-maple-1)"/>
          <path d="M0 -6.5 L1.5 -2 L5 -2.6 L2.8 0.8 L0 2.5 Z" fill="var(--kib-maple-2)"/>
          <path d="M0 5.5 V9.5" stroke="var(--kib-maple-stem)" stroke-width="1.5" stroke-linecap="round"/>
        </g>
      </g>`;
    default:
      return '';
  }
}

/**
 * Renders the skin body SVG markup + scoped <defs>.
 * @param {string} styleId
 * @param {string} uid Unique prefix for gradient/clip IDs
 * @param {string | null} season
 */
function skinMarkup(styleId, uid, season) {
  const eyeColorOverride = season === 'halloween' ? 'var(--kib-witch-eye)' : '';
  const trayPath =
    'M8.5 43.5H55.5A2.5 2.5 0 0 1 58 46V46A13 13 0 0 1 45 59H19A13 13 0 0 1 6 46V46A2.5 2.5 0 0 1 8.5 43.5Z';
  const headPath =
    'M19 7H45A13 13 0 0 1 58 20V38.5A2.5 2.5 0 0 1 55.5 41H8.5A2.5 2.5 0 0 1 6 38.5V20A13 13 0 0 1 19 7Z';
  const visorPath =
    'M19 14H45A6.5 6.5 0 0 1 51.5 20.5V28A6.5 6.5 0 0 1 45 34.5H19A6.5 6.5 0 0 1 12.5 28V20.5A6.5 6.5 0 0 1 19 14Z';

  switch (styleId) {
    case 'monoline-cad':
      return {
        defs: '',
        body: `
          <path d="${headPath}" fill="var(--kib-cad-fill)" stroke="var(--kib-cad-stroke)" stroke-width="2.2" stroke-linejoin="round"/>
          <path d="${trayPath}" fill="var(--kib-cad-fill)" stroke="var(--kib-cad-stroke)" stroke-width="2.2" stroke-linejoin="round"/>
          <path d="${visorPath}" fill="none" stroke="var(--kib-cad-stroke)" stroke-width="1.8"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-cad-stroke)', { y: 19, h: 10 })}
          <line x1="15" y1="51.25" x2="36" y2="51.25" stroke="var(--kib-cad-stroke)" stroke-width="2" stroke-linecap="round"/>
          <circle class="kb-led" cx="48.5" cy="51.25" r="3.1" fill="var(--kib-cad-led)"/>`,
      };

    case 'pure-visor':
      return {
        defs: '',
        body: `
          <rect x="6" y="7.5" width="52" height="51" rx="15" fill="var(--kib-pv-visor)" stroke="var(--kib-pv-frame)" stroke-width="3"/>
          <line x1="14" y1="43" x2="50" y2="43" stroke="var(--kib-pv-frame)" stroke-width="1.6" stroke-opacity="0.45" stroke-linecap="round"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-pv-eye)', { y: 16.5, h: 14, w: 7.4, lx: 19.8, rx: 36.8, smileY: 26.2 })}
          <rect x="16" y="49.5" width="18" height="3.2" rx="1.6" fill="var(--kib-pv-frame)" fill-opacity="0.45"/>
          <circle class="kb-led" cx="46.5" cy="51.1" r="3.1" fill="var(--kib-pv-led)"/>`,
      };

    case 'swiss-flat':
      return {
        defs: '',
        body: `
          <path d="${headPath}" fill="var(--kib-sw-case)" stroke="var(--kib-sw-stroke)" stroke-width="1.5"/>
          <path d="${trayPath}" fill="var(--kib-sw-case)" stroke="var(--kib-sw-stroke)" stroke-width="1.5"/>
          <path d="${visorPath}" fill="var(--kib-sw-visor)"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-sw-eye)')}
          <circle class="kb-led" cx="49" cy="51.25" r="3.1" fill="var(--kib-sw-led)"/>`,
      };

    case 'pixel-oled':
      return {
        defs: '',
        body: `
          <rect x="6" y="7" width="52" height="34" rx="4" fill="var(--kib-px-case)" stroke="var(--kib-px-border)" stroke-width="2.2"/>
          <rect x="6" y="44" width="52" height="15" rx="4" fill="var(--kib-px-case)" stroke="var(--kib-px-border)" stroke-width="2.2"/>
          <rect x="12" y="13" width="40" height="22" rx="2" fill="var(--kib-px-visor)"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-px-eye)', { pixel: true })}
          <rect x="13" y="49.5" width="4" height="4" fill="var(--kib-px-border)" fill-opacity="0.55"/>
          <rect x="19" y="49.5" width="4" height="4" fill="var(--kib-px-border)" fill-opacity="0.55"/>
          <rect class="kb-led" x="46" y="49" width="5" height="5" fill="var(--kib-px-led)"/>`,
      };

    case 'ink-paper':
      return {
        defs: '',
        body: `
          <path d="${headPath}" fill="var(--kib-ip-bg)" stroke="var(--kib-ip-ink)" stroke-width="2.4"/>
          <path d="${trayPath}" fill="var(--kib-ip-bg)" stroke="var(--kib-ip-ink)" stroke-width="2.4"/>
          <path d="${visorPath}" fill="var(--kib-ip-ink)"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-ip-bg)')}
          <rect x="15" y="49.5" width="22" height="3.6" rx="1.8" fill="var(--kib-ip-bar)"/>
          <circle class="kb-led" cx="48.5" cy="51.3" r="3.3" fill="var(--kib-ip-dot)"/>`,
      };

    case 'anodized-glass':
      return {
        defs: `
          <linearGradient id="${uid}-shell" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="var(--kib-an-top)"/>
            <stop offset="48%" stop-color="var(--kib-an-mid)"/>
            <stop offset="100%" stop-color="var(--kib-an-bot)"/>
          </linearGradient>
          <linearGradient id="${uid}-gloss" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="var(--kib-an-gloss)"/>
            <stop offset="100%" stop-color="var(--kib-an-gloss)" stop-opacity="0"/>
          </linearGradient>`,
        body: `
          <path d="${headPath}" fill="url(#${uid}-shell)" stroke="var(--kib-an-rim)" stroke-width="1.2"/>
          <path d="${trayPath}" fill="url(#${uid}-shell)" stroke="var(--kib-an-rim)" stroke-width="1.1"/>
          <path d="M18 9.2 H46" stroke="var(--kib-an-rim)" stroke-width="1.8" stroke-linecap="round"/>
          <path d="${visorPath}" fill="var(--kib-an-visor)"/>
          <path d="M19 14.5H45A6 6 0 0 1 50.8 20.5V22.5H13.2V20.5A6 6 0 0 1 19 14.5Z" fill="url(#${uid}-gloss)"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-an-eye)')}
          <circle class="kb-led" cx="49" cy="51.25" r="3.2" fill="var(--kib-nf-led)"/>`,
      };

    case 'liquid-glass':
      return {
        defs: `
          <linearGradient id="${uid}-crystal" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="var(--kib-lg-1)"/>
            <stop offset="52%" stop-color="var(--kib-lg-2)"/>
            <stop offset="100%" stop-color="var(--kib-lg-3)"/>
          </linearGradient>`,
        body: `
          <path d="${headPath}" fill="url(#${uid}-crystal)" stroke="var(--kib-lg-edge)" stroke-width="1.6"/>
          <path d="${trayPath}" fill="url(#${uid}-crystal)" stroke="var(--kib-lg-edge)" stroke-width="1.5"/>
          <path d="M16 10.5 Q32 8.2 48 10.5" fill="none" stroke="var(--kib-lg-edge)" stroke-width="1.8" stroke-linecap="round"/>
          <path d="${visorPath}" fill="var(--kib-lg-core)" stroke="var(--kib-lg-edge)" stroke-opacity="0.35" stroke-width="1"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-lg-eye)')}
          <circle class="kb-led" cx="49" cy="51.25" r="3.2" fill="var(--kib-nf-led)"/>`,
      };

    case 'matte-ceramic':
      return {
        defs: `
          <linearGradient id="${uid}-stone" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="var(--kib-mc-top)"/>
            <stop offset="65%" stop-color="var(--kib-mc-mid)"/>
            <stop offset="100%" stop-color="var(--kib-mc-bot)"/>
          </linearGradient>`,
        body: `
          <path d="${headPath}" fill="url(#${uid}-stone)" stroke="var(--kib-mc-edge)" stroke-width="1.4"/>
          <path d="${trayPath}" fill="url(#${uid}-stone)" stroke="var(--kib-mc-edge)" stroke-width="1.4"/>
          <path d="${visorPath}" fill="var(--kib-mc-visor)" stroke="var(--kib-mc-edge)" stroke-opacity="0.45" stroke-width="1.2"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-mc-eye)')}
          <line x1="16" y1="51.25" x2="32" y2="51.25" stroke="var(--kib-mc-edge)" stroke-width="2" stroke-linecap="round"/>
          <circle class="kb-led" cx="49" cy="51.25" r="3.4" fill="var(--kib-mc-led)"/>`,
      };

    case 'obsidian-carbon':
      return {
        defs: `
          <linearGradient id="${uid}-carb" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="var(--kib-ob-top)"/>
            <stop offset="50%" stop-color="var(--kib-ob-mid)"/>
            <stop offset="100%" stop-color="var(--kib-ob-bot)"/>
          </linearGradient>`,
        body: `
          <path d="${headPath}" fill="url(#${uid}-carb)" stroke="var(--kib-ob-rim)" stroke-width="1.5"/>
          <path d="${trayPath}" fill="url(#${uid}-carb)" stroke="var(--kib-ob-rim)" stroke-width="1.4"/>
          <path d="${visorPath}" fill="var(--kib-ob-visor)" stroke="var(--kib-ob-rim)" stroke-opacity="0.35" stroke-width="1"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-ob-eye)')}
          <circle class="kb-led" cx="49" cy="51.25" r="3.1" fill="var(--kib-ob-led)"/>`,
      };

    case 'soft-vinyl':
      return {
        defs: `
          <radialGradient id="${uid}-toy" cx="35%" cy="22%" r="78%">
            <stop offset="0%" stop-color="var(--kib-sv-top)"/>
            <stop offset="56%" stop-color="var(--kib-sv-mid)"/>
            <stop offset="100%" stop-color="var(--kib-sv-bot)"/>
          </radialGradient>`,
        body: `
          <rect x="6" y="7" width="52" height="34.5" rx="15" fill="url(#${uid}-toy)"/>
          <rect x="6" y="43.5" width="52" height="15.5" rx="7.75" fill="url(#${uid}-toy)"/>
          <ellipse cx="22" cy="11.5" rx="10" ry="2.2" fill="var(--kib-sv-sheen)"/>
          <rect x="12" y="14.5" width="40" height="20.5" rx="9" fill="var(--kib-sv-visor)"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-sv-eye)', { y: 18, h: 12.2, w: 7.4, lx: 20, rx: 36.6, smileY: 26 })}
          <circle class="kb-led" cx="48.5" cy="51.25" r="3.4" fill="var(--kib-sv-led)"/>`,
      };

    case 'holo-prism':
      return {
        defs: `
          <linearGradient id="${uid}-prism" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="var(--kib-hp-1)"/>
            <stop offset="52%" stop-color="var(--kib-hp-2)"/>
            <stop offset="100%" stop-color="var(--kib-hp-3)"/>
          </linearGradient>`,
        body: `
          <path d="${headPath}" fill="url(#${uid}-prism)" stroke="var(--kib-hp-rim)" stroke-width="1.4"/>
          <path d="${trayPath}" fill="url(#${uid}-prism)" stroke="var(--kib-hp-rim)" stroke-width="1.4"/>
          <path d="${visorPath}" fill="var(--kib-hp-visor)"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-hp-eye)')}
          <circle class="kb-led" cx="49" cy="51.25" r="3.2" fill="var(--kib-nf-led)"/>`,
      };

    case 'neo-flat':
    default:
      return {
        defs: '',
        body: `
          <g transform="translate(2 2)" fill="var(--kib-nf-drop)">
            <path d="${headPath}"/>
            <path d="${trayPath}"/>
          </g>
          <path d="${headPath}" fill="var(--kib-nf-case)" stroke="var(--kib-nf-ink)" stroke-width="2.2" stroke-linejoin="round"/>
          <path d="M18 9.2 H46" stroke="var(--kib-nf-case-hi)" stroke-width="2.2" stroke-linecap="round"/>
          <path d="${trayPath}" fill="var(--kib-nf-case)" stroke="var(--kib-nf-ink)" stroke-width="2.2" stroke-linejoin="round"/>
          <path d="${visorPath}" fill="var(--kib-nf-visor)"/>
          ${eyesGroup(eyeColorOverride || 'var(--kib-nf-eye)')}
          <circle class="kb-led" cx="48.8" cy="51.25" r="3.2" fill="var(--kib-nf-led)"/>`,
      };
  }
}

/**
 * Renders a complete crisp Kib SVG with unique scoped <defs> IDs and optional seasonal prop.
 * @param {string} [styleId]
 * @param {string} [seasonMode]
 * @param {{ prefix?: string, now?: Date, className?: string }} [opts]
 * @returns {string}
 */
export function renderKibSvg(styleId = DEFAULT_KIB_STYLE, seasonMode = DEFAULT_KIB_SEASON, opts = {}) {
  const style = normalizeKibStyle(styleId);
  const season = resolveSeasonalProp(seasonMode, opts.now);
  const prefix = String(opts.prefix || 'kb').replace(/[^a-zA-Z0-9_-]/g, '');
  const uid = `${prefix}-${style}`;
  const cls =
    String(opts.className || 'kib-buddy-art')
      .replace(/[^a-zA-Z0-9 _-]/g, '')
      .trim() || 'kib-buddy-art';
  const { defs, body } = skinMarkup(style, uid, season);
  const seasonAttr = season ? ` data-season="${season}"` : '';
  return `<svg class="${cls}" viewBox="0 -10 64 78" data-style="${style}"${seasonAttr} aria-hidden="true" focusable="false">${defs ? `<defs>${defs}</defs>` : ''}<circle class="kb-ring" cx="32" cy="33" r="29" fill="none" stroke="var(--kib-ring)" stroke-width="2.2" stroke-dasharray="14 10" stroke-linecap="round"/><g class="kb-body">${body}${seasonalPropSvg(season)}</g><circle class="kb-pip" cx="56" cy="-1" r="4.2" fill="var(--kib-pip)" stroke="var(--kib-pip-ring)" stroke-width="1.8"/></svg>`;
}
