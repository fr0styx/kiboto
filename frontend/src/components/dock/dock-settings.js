// Dock position, size, autohide and magnification, and their controls.
// Part of dock.js, split out by ARC-5.

import { KibotoEventBus } from '../../event-bus.js';

let _magnificationEnabled = true;
let _magnificationScale = 1.45;
export let _dockPosition = 'bottom';
export let _dockSize = 'medium';
export let _dockAutohide = false;

export function initParabolicDockMagnification(dockEl) {
  return import('./dock-settings-controls.js').then((m) => m.initParabolicDockMagnification(dockEl));
}

export function applyDockSettings(
  position = 'bottom',
  magnification = true,
  maxScale = 1.45,
  iconSize = 'medium',
  autohide = false,
  persist = true
) {
  _dockPosition = ['bottom', 'left', 'top'].includes(position) ? position : 'bottom';
  _magnificationEnabled = Boolean(magnification);
  _magnificationScale = Math.max(1.1, Math.min(1.8, Number(maxScale) || 1.45));
  _dockSize = ['small', 'medium', 'large'].includes(iconSize) ? iconSize : 'medium';
  _dockAutohide = Boolean(autohide);

  if (typeof document !== 'undefined') {
    const root = document.documentElement;
    const dockContainer = document.getElementById('os-dock-container');
    const dock = document.getElementById('os-dock');
    const heightVal = _dockSize === 'small' ? '44px' : _dockSize === 'large' ? '64px' : '52px';
    const iconPx = _dockSize === 'small' ? '42px' : _dockSize === 'large' ? '60px' : '48px';

    if (root) {
      root.style.setProperty('--dock-position', _dockPosition);
      root.style.setProperty('--dock-height', heightVal);
      root.style.setProperty('--dock-icon-size', iconPx);
      const inset = _dockAutohide ? '0px' : `calc(${heightVal} + 16px)`;
      root.style.setProperty('--workspace-inset-bottom', _dockPosition === 'bottom' ? inset : '0px');
      root.style.setProperty('--workspace-inset-left', _dockPosition === 'left' ? inset : '0px');
      root.style.setProperty('--workspace-inset-top', _dockPosition === 'top' ? inset : '0px');
    }

    if (dockContainer) {
      dockContainer.classList.remove('dock-pos-bottom', 'dock-pos-left', 'dock-pos-top');
      dockContainer.classList.add(`dock-pos-${_dockPosition}`);
      dockContainer.classList.toggle('dock-autohide', _dockAutohide);
    }

    if (dock) {
      dock.classList.remove('dock-size-small', 'dock-size-medium', 'dock-size-large');
      dock.classList.add(`dock-size-${_dockSize}`);
      dock.classList.toggle('dock-magnify-enabled', _magnificationEnabled);
      if (!_magnificationEnabled) {
        dock.querySelectorAll('.dock-item').forEach((item) => item.style.setProperty('--dock-item-scale', '1'));
      }
    }

    if (document.getElementById('dock-autohide-toggle')) {
      import('./dock-settings-controls.js').then((m) => m.syncDockSettingsControlsUI()).catch(() => {});
    }

    if (typeof window !== 'undefined' && typeof window.syncDesktopTwinPreview === 'function') {
      window.syncDesktopTwinPreview({ dockPos: _dockPosition });
    }
  }

  if (persist) {
    try {
      for (const [k, v] of [
        ['position', _dockPosition],
        ['magnification', String(_magnificationEnabled)],
        ['scale', String(_magnificationScale)],
        ['size', _dockSize],
        ['autohide', String(_dockAutohide)],
      ])
        localStorage.setItem(`kiboto_dock_${k}`, v);
    } catch {}
    KibotoEventBus.emit('desktop-prefs:changed');
  }
  KibotoEventBus.emit('dock:geometry-changed', {
    position: _dockPosition,
    size: _dockSize,
    autohide: _dockAutohide,
  });
}

export function getDockSettings() {
  return {
    position: _dockPosition,
    magnification: _magnificationEnabled,
    scale: _magnificationScale,
    size: _dockSize,
    autohide: _dockAutohide,
  };
}

/** Draws the dock as this browser's storage says (the account's choice once signed in). */
export function applySavedDockSettings() {
  let savedPos = 'bottom';
  let savedMag = true;
  let savedScale = 1.45;
  let savedSize = 'medium';
  let savedAutohide = false;

  try {
    savedPos = localStorage.getItem('kiboto_dock_position') || savedPos;
    const m = localStorage.getItem('kiboto_dock_magnification');
    if (m !== null) savedMag = m === 'true';
    const s = localStorage.getItem('kiboto_dock_scale');
    if (s !== null) savedScale = parseFloat(s) || 1.45;
    savedSize = localStorage.getItem('kiboto_dock_size') || savedSize;
    const ah = localStorage.getItem('kiboto_dock_autohide');
    if (ah !== null) savedAutohide = ah === 'true';
  } catch {}

  applyDockSettings(savedPos, savedMag, savedScale, savedSize, savedAutohide, false);
}

KibotoEventBus.on?.('desktop-prefs:applied', (d) => {
  if ((d?.keys || []).some((k) => k.startsWith('kiboto_dock_') && k !== 'kiboto_dock_pinned_apps_v1'))
    applySavedDockSettings();
});

export function initDockSettingsControls() {
  applySavedDockSettings();
  return import('./dock-settings-controls.js').then((m) => m.initDockSettingsControls());
}
