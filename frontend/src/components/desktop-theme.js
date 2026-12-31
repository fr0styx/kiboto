/**
 * The desktop's and the front screen's themes (split out of dashboard.js, 18 Nov 2026): these run at
 * start-up, before any stats; the telemetry dashboard itself loads when it is first needed, which
 * keeps about 20 kB out of the first load.
 */
import { state } from '../state.js';
import { KibotoEventBus } from '../event-bus.js';
import { t } from '../i18n.js';
import {
  DEFAULT_LOOK,
  applyLook,
  fromLegacy,
  loadLook,
  lookColour,
  lookFromAccount,
  rememberLookFor,
  setLookOwner,
  normalizeLook,
  storeLook,
} from '../look.js';
import { fitAccent } from '../accent-fit.js';
import { syncLiveLayer } from './wallpapers.js';

const $ = (id) => document.getElementById(id);
// the drive trays are drawn by the dashboard: asked for when it is there, never loaded for this
const updateChassisImageForTheme = () =>
  import('./dashboard.js').then((m) => m.updateChassisImageForTheme()).catch(() => {});

/**
 * The desktop's look (APP-B). themeName is a palette, a collection or a name saved before APP-B (cyber, sapphire, light, oled, auto, …: translated, keeping
 * the rest of the look). customAccent: a colour, '' for the theme's
 * own, or null to keep the current one.
 */
/** Shows Beta on Kiboto OS, Preview/Edge on non-stable channels, and hides the badge on Stable Companion. */
export function syncEditionBadge() {
  if (typeof document === 'undefined') return;
  const edition = document.documentElement?.dataset?.edition || '';
  let channel = 'stable';
  try {
    const saved = localStorage.getItem('kiboto_update_channel');
    if (saved === 'preview' || saved === 'beta') channel = 'preview';
    else if (saved === 'edge') channel = 'edge';
  } catch {
    /* storage blocked */
  }
  const drawerLabel =
    edition === 'os'
      ? t('settings.drawer_badge', 'Beta')
      : channel === 'preview'
        ? t('updates.channel_preview', 'Preview')
        : channel === 'edge'
          ? t('updates.channel_edge', 'Edge')
          : '';
  const navLabel = edition === 'os' ? t('nav.badge', 'Beta') : drawerLabel;
  const badge = $('suite-brand-badge');
  const drawerSub = $('drawer-sub-badge');
  const drawerSep = $('drawer-sub-sep');
  if (badge) {
    badge.textContent = navLabel;
    badge.hidden = !navLabel;
  }
  if (drawerSub) {
    drawerSub.textContent = drawerLabel;
    drawerSub.hidden = !drawerLabel;
  }
  if (drawerSep) drawerSep.hidden = !drawerLabel;
}

export function applyDesktopTheme(themeName, customAccent = null) {
  const current = loadLook();
  const look = normalizeLook({
    ...fromLegacy(themeName, current),
    accent: customAccent === undefined || customAccent === null ? current.accent : customAccent,
  });
  customAccent = look.accent;
  storeLook(look);

  state.setDesktopTheme(look.theme, customAccent);

  // the theme's classes and the person's own accent, fitted to the mode (accent-fit.js, A11-UX-1)
  if (typeof document !== 'undefined' && document.body) applyLook(look, document);

  const title = $('suite-brand-title');

  if (title) title.textContent = 'KIBOTO';
  syncEditionBadge();

  updateChassisImageForTheme();
  syncDesktopTwinPreview({ theme: themeName, accent: customAccent });
}

export function syncDesktopTwinPreview(overrides = {}) {
  if (typeof document === 'undefined') return;
  const vp = document.getElementById('desktop-twin-viewport');
  if (!vp) return;

  const curTheme = overrides.theme || state.desktopTheme || 'lagoon';
  const curAccent = overrides.accent !== undefined ? overrides.accent : state.desktopCustomAccent || '';
  // the colour as the page draws it in this mode (an own accent is fitted: accent-fit.js)
  const dark = !document.body?.classList.contains('theme-light');
  const own = normalizeLook({ accent: curAccent }).accent;
  const activeColor = own ? fitAccent(own, dark) : lookColour({ ...loadLook(), theme: curTheme, accent: '' }, dark);
  const rgb = hexToRgb(activeColor);

  const badge = document.getElementById('dt-theme-badge');
  if (badge) {
    badge.textContent = t('look.theme_' + curTheme, curTheme.charAt(0).toUpperCase() + curTheme.slice(1));
    const fallbackTint = 'rgba(var(--c-primary-rgb), 0.15)';
    badge.style.color =
      dark || own ? `var(--lt-ink-brand, ${activeColor})` : 'var(--role-primary-text, var(--c-primary-text))';
    badge.style.borderColor = dark || own ? activeColor : 'var(--role-primary, var(--c-primary))';
    badge.style.background =
      dark || own
        ? rgb
          ? `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, 0.15)`
          : fallbackTint
        : `var(--role-primary-soft, ${fallbackTint})`;
  }

  const dtWp = document.getElementById('dt-wallpaper');
  if (dtWp) {
    const desktopWp = document.getElementById('desktop-wallpaper');
    if (desktopWp && desktopWp.style.backgroundImage) {
      dtWp.style.backgroundImage = desktopWp.style.backgroundImage;
      dtWp.style.display = 'block';
    } else if (overrides.wallpaperUrl) {
      dtWp.style.backgroundImage = `url('${overrides.wallpaperUrl}')`;
      dtWp.style.display = 'block';
    } else if (overrides.wallpaperUrl === null) {
      dtWp.style.removeProperty('background-image');
    }
    syncLiveLayer(dtWp, undefined, true);
    if (overrides.wallpaperBlur !== undefined) {
      dtWp.style.setProperty('--preview-wp-blur', `${overrides.wallpaperBlur}px`);
    }
  }

  const dtDim = document.getElementById('dt-wallpaper-dimmer');
  if (dtDim && overrides.wallpaperDim !== undefined) {
    dtDim.style.setProperty('--preview-wp-dim', (overrides.wallpaperDim / 100).toFixed(2));
  }

  const dtWin = document.getElementById('dt-window');
  if (dtWin) {
    if (rgb) {
      dtWin.style.setProperty('--preview-accent-rgb', `${rgb.r}, ${rgb.g}, ${rgb.b}`);
    }
    if (overrides.glassBlur !== undefined) {
      dtWin.style.setProperty('--preview-glass-blur', `${overrides.glassBlur}px`);
    }
    if (overrides.glassOpacity !== undefined) {
      dtWin.style.setProperty('--preview-glass-opacity', (overrides.glassOpacity / 100).toFixed(2));
    }
    if (overrides.windowRadius !== undefined) {
      dtWin.style.setProperty('--preview-window-radius', overrides.windowRadius);
    }
    if (overrides.windowGlow !== undefined) {
      dtWin.style.setProperty('--preview-window-glow', overrides.windowGlow ? '1' : '0');
    }
  }

  const dtDockCont = document.getElementById('dt-dock-container');
  if (dtDockCont && overrides.dockPos !== undefined) {
    dtDockCont.className = `dt-dock-container dt-dock-pos-${overrides.dockPos}`;
  }
}
if (typeof window !== 'undefined') {
  window.syncDesktopTwinPreview = syncDesktopTwinPreview;
}

const HEX6 = new RegExp('^\\u0023[0-9a-f]{6}$', 'i');
const OWN_ACCENT_VARS = ['--brand', '--ok', '--ok2', '--muted', '--track', '--lcd-brand', '--lcd-ok2', '--lcd-accent'];

/** `share` of colour a, the rest of colour b (six-digit hex; anything else gives a). */
function mixHex(a, b, share) {
  const channels = (h) => (HEX6.test(h) ? [1, 3, 5].map((k) => parseInt(h.slice(k, k + 2), 16)) : null);
  const pa = channels(a);
  const pb = channels(b);
  if (!pa || !pb) return a;
  return `#${pa
    .map((x, k) =>
      Math.round(x * share + pb[k] * (1 - share))
        .toString(16)
        .padStart(2, '0')
    )
    .join('')}`;
}

/**
 * The screen's colours under "Your own colour", the same as the device's drawer (lcd_pil.own_accent).
 * @param {string} accent six-digit hex colour
 * @param {string} muted the theme's quiet text colour
 * @param {string} bg the theme's background
 */
export function ownAccent(accent, muted, bg) {
  const a = accent.toLowerCase();
  return {
    '--brand': a,
    '--ok': a,
    '--ok2': a,
    '--muted': mixHex(a, muted, 0.5),
    '--track': mixHex(a, bg, 0.22),
    '--lcd-brand': a,
    '--lcd-ok2': a,
    '--lcd-accent': a,
  };
}

export function applyLcdTheme(themeName, customAccent = null, textClarity = null) {
  if (themeName === 'appearance') {
    // "Same as Appearance" (frontcv-b): the colours the server sends for it, never a theme of that name
    const p = state.latestStats?.client_preferences || {};
    themeName = p.lcd_look ? p.lcd_theme : 'cyber';
    if (p.lcd_look) customAccent = p.lcd_custom_accent || '';
  }
  if (customAccent === undefined || customAccent === null) {
    customAccent =
      state.lcdCustomAccent ||
      (typeof localStorage !== 'undefined' ? localStorage.getItem('lcd_custom_accent') : '') ||
      '';
  }
  if (textClarity === undefined || textClarity === null) {
    textClarity =
      state.lcdTextClarity !== undefined
        ? state.lcdTextClarity
        : typeof localStorage !== 'undefined'
          ? localStorage.getItem('lcd_text_clarity') !== 'false'
          : true;
  }

  state.setLcdTheme(themeName, customAccent, textClarity);

  const targets = [];
  const screenEl = $('screen');
  const miniCanvas = $('mini-lcd-canvas');
  const consoleWin = $('console-window');
  if (screenEl) targets.push(screenEl);
  if (miniCanvas) targets.push(miniCanvas);
  if (consoleWin) targets.push(consoleWin);

  // If running directly on the physical display, also apply to document.body
  if (state.isLcdDirect && typeof document !== 'undefined' && document.body) {
    targets.push(document.body);
  }

  const allLcdThemes = [
    'lcd-theme-cyber',
    'lcd-theme-amber',
    'lcd-theme-emerald',
    'lcd-theme-sapphire',
    'lcd-theme-amethyst',
    'lcd-theme-crimson',
    'lcd-theme-light',
  ];

  targets.forEach((el) => {
    el.classList.remove(...allLcdThemes);
    if (themeName && themeName !== 'cyber') {
      el.classList.add(`lcd-theme-${themeName}`);
    } else {
      el.classList.add('lcd-theme-cyber');
    }

    for (const name of OWN_ACCENT_VARS) el.style.removeProperty(name);
    if (customAccent) {
      // "Your own colour" takes every accent the screen draws, as the device's own drawer does (lcd_pil.own_accent):
      // rings, bars and labels (--ok) too, and quiet text and empty tracks lean towards it (owner photo, 15 Dec)
      const css = typeof getComputedStyle === 'function' ? getComputedStyle(el) : null;
      const base = (name, fallback) => (css?.getPropertyValue(name) || '').trim() || fallback;
      const own = ownAccent(customAccent, base('--muted', ''), base('--bg', '')); // no theme colour read: the accent alone
      // each name written out, so the stylesheet check sees where these variables come from
      el.style.setProperty('--brand', own['--brand']);
      el.style.setProperty('--ok', own['--ok']);
      el.style.setProperty('--ok2', own['--ok2']);
      el.style.setProperty('--muted', own['--muted']);
      el.style.setProperty('--track', own['--track']);
      el.style.setProperty('--lcd-brand', own['--lcd-brand']);
      el.style.setProperty('--lcd-ok2', own['--lcd-ok2']);
      el.style.setProperty('--lcd-accent', own['--lcd-accent']);
    }

    el.classList.toggle('text-clarity-on', Boolean(textClarity));
    el.classList.toggle('text-clarity-off', !textClarity);
  });

  const engraved = $('chassis-panel-engraved');
  if (engraved) engraved.textContent = t('console.engraved_title', 'KIBOTO • FRONT SCREEN');

  // Update module card titles inside #screen and #mini-lcd-canvas
  document.querySelectorAll('.card-storage .card-title-txt').forEach((el) => {
    el.textContent = t('console.storage', 'STORAGE');
  });
  document.querySelectorAll('.card-cpu .card-title-txt').forEach((el) => {
    el.textContent = t('console.cpu', 'CPU');
  });
  document.querySelectorAll('.card-fans .card-title-txt').forEach((el) => {
    el.textContent = t('console.fans', 'FANS');
  });
  document.querySelectorAll('.card-net .card-title-txt').forEach((el) => {
    el.textContent = t('console.net', 'Network I/O');
  });

  if ($('lbl-module-storage')) $('lbl-module-storage').textContent = t('settings.mod_storage', 'Storage');
  if ($('lbl-module-cpu')) $('lbl-module-cpu').textContent = t('settings.mod_cpu', 'Processor');
  if ($('lbl-module-fans')) $('lbl-module-fans').textContent = t('settings.mod_fans', 'Fans');
  if ($('lbl-module-disks')) $('lbl-module-disks').textContent = t('settings.mod_disks', 'Drives');
  if ($('lbl-module-net')) $('lbl-module-net').textContent = t('settings.mod_net', 'Network');

  const stageGlow = $('virtual-chassis-lightbar');
  if (stageGlow) {
    stageGlow.style.removeProperty('background');
    stageGlow.style.removeProperty('box-shadow');
    delete stageGlow.dataset.look;
    // what the bar shows; the light bar's code loads when there is a bar to draw
    import('./led-control.js')
      .then((m) => m.renderLightbar(stageGlow, state.latestStats?.lightbar, { offOpacity: 0.15 }))
      .catch(() => {});
  }

  if (state.latestStats && state.latestStats.disks) updateChassisImageForTheme();
}

/** At sign-in: the look saved on the person's account, on this device too (APP-B). */
export function adoptAccountLook(user) {
  setLookOwner(user?.username || '');
  const look = lookFromAccount(user);
  if (!look) return false;
  rememberLookFor(user?.username || '', look); // the sign-in screen shows it next time (APP-D)
  storeLook(look);
  applyDesktopTheme(look.theme, look.accent);
  return true;
}
KibotoEventBus.on?.('desktop-prefs:owner-changed', (user) => {
  if (lookFromAccount(user)) return;
  storeLook(DEFAULT_LOOK);
  applyDesktopTheme(DEFAULT_LOOK.theme, DEFAULT_LOOK.accent);
});
KibotoEventBus.on?.('session:user', adoptAccountLook);
// APP-D: with "Match my wallpaper" the accent follows a new wallpaper (that code loads only then)
KibotoEventBus.on?.('wallpaper:set', (e) => {
  if (loadLook().wallpaperAccent)
    import('./wallpaper-accent.js').then((m) => m.followWallpaper(e?.url)).catch(() => {});
});

// Backward-compatible alias
export function applyTheme(themeName, customAccent = null, textClarity = null) {
  applyDesktopTheme(themeName, customAccent);
  if (textClarity !== null || state.isLcdDirect) {
    applyLcdTheme(themeName, customAccent, textClarity);
  }
}

export function hexToRgb(hex) {
  if (!hex || typeof hex !== 'string') return null;
  let clean = hex.replace('#', '').trim();
  if (!/^[0-9a-fA-F]{3}$|^[0-9a-fA-F]{6}$/.test(clean)) return null;
  if (clean.length === 3)
    clean = clean
      .split('')
      .map((c) => c + c)
      .join('');
  const num = parseInt(clean, 16);
  if (isNaN(num)) return null;
  return { r: (num >> 16) & 255, g: (num >> 8) & 255, b: num & 255 };
}
