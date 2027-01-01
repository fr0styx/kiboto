// Zero-import pure window geometry projector (immutable preferredRect -> viewport projection).

export const DEFAULT_NAVBAR_H = 48;
/** @typedef {{ position: 'bottom' | 'left' | 'top', size: 'small' | 'medium' | 'large', scale: number, autohide: boolean }} DockPrefs */
/** @type {Readonly<DockPrefs>} */
export const DEFAULT_DOCK_PREFS = Object.freeze({ position: 'bottom', size: 'medium', scale: 1.45, autohide: false });

const n = (v, d) => (v != null && Number.isFinite(Number(v)) ? Number(v) : d);
const clamp = (v, lo, hi) => Math.round(Math.max(lo, Math.min(hi, v)));

export function readDockPrefsFromStorage(storage = typeof localStorage !== 'undefined' ? localStorage : null) {
  /** @type {DockPrefs} */
  const o = { ...DEFAULT_DOCK_PREFS };
  if (!storage?.getItem) return o;
  try {
    const p = storage.getItem('kiboto_dock_position');
    if (p === 'bottom' || p === 'left' || p === 'top') o.position = p;
    const s = storage.getItem('kiboto_dock_size');
    if (s === 'small' || s === 'medium' || s === 'large') o.size = s;
    const sc = parseFloat(storage.getItem('kiboto_dock_scale') || '');
    if (Number.isFinite(sc)) o.scale = Math.max(1.1, Math.min(1.8, sc));
    const ah = storage.getItem('kiboto_dock_autohide');
    if (ah !== null) o.autohide = ah === 'true';
  } catch {
    /* ignore */
  }
  return o;
}

export function computeWorkArea(viewport, dockPrefs = DEFAULT_DOCK_PREFS, navbarH = DEFAULT_NAVBAR_H) {
  const vw = Math.round(n(viewport?.w ?? viewport?.width, 1440) || 1440);
  const vh = Math.round(n(viewport?.h ?? viewport?.height, 900) || 900);
  const nav = Math.max(0, Math.round(n(navbarH, DEFAULT_NAVBAR_H)));
  const pos = dockPrefs?.position === 'left' || dockPrefs?.position === 'top' ? dockPrefs.position : 'bottom';
  const sz = dockPrefs?.size === 'small' ? 0 : dockPrefs?.size === 'large' ? 2 : 1;
  let insetLeft = 8;
  const insetRight = 8;
  let insetTop = nav;
  let insetBottom = 16;
  if (!dockPrefs?.autohide) {
    if (pos === 'left') insetLeft = [72, 82, 96][sz];
    else if (pos === 'top') insetTop = nav + [64, 72, 84][sz];
    else insetBottom = [68, 76, 88][sz];
  }
  const width = Math.max(200, Math.round(vw - insetLeft - insetRight));
  const height = Math.max(200, Math.round(vh - insetTop - insetBottom));
  return {
    left: insetLeft,
    top: insetTop,
    width,
    height,
    right: insetLeft + width,
    bottom: insetTop + height,
    insetLeft,
    insetTop,
    insetRight,
    insetBottom,
  };
}

export function clampFloatingRect(rect, wa, opts = {}) {
  const minW = Math.min(wa.width, Math.max(160, Math.round(opts.minW ?? 320)));
  const minH = Math.min(wa.height, Math.max(120, Math.round(opts.minH ?? 200)));
  const grab = Math.max(48, Math.round(opts.grabPx ?? 96));
  const rw = n(rect?.width, 0);
  const rh = n(rect?.height, 0);
  const width = clamp(rw > 0 ? rw : Math.min(wa.width, 800), minW, wa.width);
  const height = clamp(rh > 0 ? rh : Math.min(wa.height, 560), minH, wa.height);
  const rawL = n(rect?.left, wa.left + (wa.width - width) / 2);
  const rawT = n(rect?.top, wa.top + Math.max(0, (wa.height - height) / 2));
  const vis = Math.min(width, grab);
  return {
    left: clamp(rawL, wa.left - width + vis, Math.max(wa.left, wa.right - vis)),
    top: clamp(rawT, wa.top, Math.max(wa.top, wa.bottom - Math.min(height, grab))),
    width,
    height,
  };
}

export function resolveEffectiveRect(winRec, viewport, dockPrefs = DEFAULT_DOCK_PREFS, navbarH = DEFAULT_NAVBAR_H) {
  const wa = computeWorkArea(viewport, dockPrefs, navbarH);
  const z = winRec?.maximized ? 'maximize' : String(winRec?.snapped || '');
  if (z === 'maximize')
    return { left: wa.left, top: wa.top, width: wa.width, height: wa.height, snapped: z, maximized: true };
  const hw = Math.max(200, Math.round((wa.width - 8) / 2));
  const hh = Math.max(160, Math.round((wa.height - 8) / 2));
  const isR = z === 'right' || z.endsWith('-right');
  const isL = z === 'left' || z.endsWith('-left');
  if (isL || isR) {
    const isTop = z.startsWith('top-');
    const isBot = z.startsWith('bottom-');
    return {
      left: isR ? wa.left + hw + 8 : wa.left,
      top: isBot ? wa.top + hh + 8 : wa.top,
      width: isR ? Math.max(200, wa.width - hw - 8) : hw,
      height: isTop ? hh : isBot ? Math.max(160, wa.height - hh - 8) : wa.height,
      snapped: z,
      maximized: false,
    };
  }
  const rect = clampFloatingRect(winRec?.preferredRect || winRec?.rect || winRec || null, wa);
  // Settings can fill most of a desktop. Keep Close reachable when restoring
  // on a smaller display, both in the boot shell and the interactive window.
  if (winRec?.id === 'management') rect.left = Math.min(rect.left, wa.right + wa.insetRight - rect.width);
  return { ...rect, snapped: '', maximized: false };
}
