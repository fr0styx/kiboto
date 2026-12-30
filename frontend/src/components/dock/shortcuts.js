// Window keyboard shortcuts (and the retired workspace switcher's no-op API).
// Part of dock.js, split out by ARC-5.

import {
  applyWindowSnap,
  getActiveWindowElement,
  getSnapGeometry,
  resolveCanonicalWindowId,
  restoreWindowSnap,
} from './snap.js';
import { hideSnapGhost, showSnapGhost } from './window-drag.js';
import { prefersReducedMotion } from '../../motion.js';
import { closeNotificationCenter } from './notifications.js';
import { aboveWindows } from '../../window-focus.js';

export const WORKSPACES = [];

export function getCurrentWorkspace() {
  return 1;
}

export function switchWorkspace() {}

export function initWorkspaceSwitcher() {}

let _keyboardShortcutsInitialized = false;
export function initWindowKeyboardShortcuts() {
  if (_keyboardShortcutsInitialized) return;
  _keyboardShortcutsInitialized = true;

  window.addEventListener('keydown', (e) => {
    // 1. Aero Snap 2.0: (Cmd/Win or Ctrl) + Option + [Arrow / 1-4]
    if ((e.metaKey || e.ctrlKey) && e.altKey) {
      const activeWin = getActiveWindowElement();
      if (activeWin) {
        let snapZone = null;
        if (e.key === 'ArrowLeft') snapZone = 'left';
        else if (e.key === 'ArrowRight') snapZone = 'right';
        else if (e.key === 'ArrowUp') snapZone = 'maximize';
        else if (e.key === 'ArrowDown') {
          e.preventDefault();
          restoreWindowSnap(activeWin, resolveCanonicalWindowId(activeWin));
          return;
        } else if (e.key === '1') snapZone = 'top-left';
        else if (e.key === '2') snapZone = 'top-right';
        else if (e.key === '3') snapZone = 'bottom-left';
        else if (e.key === '4') snapZone = 'bottom-right';

        if (snapZone) {
          e.preventDefault();
          const geom = getSnapGeometry(snapZone);
          if (geom && !prefersReducedMotion()) {
            showSnapGhost(geom);
            setTimeout(hideSnapGhost, 180);
          }
          const winId = resolveCanonicalWindowId(activeWin);
          applyWindowSnap(activeWin, snapZone, winId);
          return;
        }
      }
    }

    if (e.key === 'Escape') {
      const diagOverlay = document.getElementById('diagnostics-preview-modal-overlay');
      if (diagOverlay && diagOverlay.classList.contains('open')) {
        diagOverlay.classList.remove('open');
        if (typeof HTMLDialogElement !== 'undefined' && diagOverlay instanceof HTMLDialogElement) {
          if (typeof diagOverlay.close === 'function' && diagOverlay.open) diagOverlay.close();
          else diagOverlay.removeAttribute('open');
        } else {
          diagOverlay.style.display = 'none';
        }
        return;
      }
      const detailOverlay = document.getElementById('event-detail-modal-overlay');
      if (detailOverlay && detailOverlay.classList.contains('open')) {
        if (window.closeEventDetailModal) window.closeEventDetailModal();
        return;
      }
      // the notification centre closes only when it is on top: with a window above it, Esc closes
      // that window (window-focus.js), and one press used to close both
      const panel = document.getElementById('notif-center-panel');
      if (panel && panel.style.display !== 'none' && aboveWindows(panel)) {
        e.preventDefault();
        closeNotificationCenter();
      }
    }
  });
}
