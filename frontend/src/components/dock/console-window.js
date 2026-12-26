// The front-panel console window: open and maximise.
// Part of dock.js, split out by ARC-5.

import { state } from '../../state.js';
import { t } from '../../i18n.js';
import { ensureConsoleDom } from './console-dom.js';
import { bringToFront, makeDraggable } from './window-drag.js';
import { animateWindowRectFLIP } from './window-motion.js';

function bindConsoleWindow() {
  const consoleOverlay = document.getElementById('console-modal-overlay');
  const consoleModal = document.getElementById('console-window');
  if (!consoleOverlay || !consoleModal || consoleOverlay.dataset.kbConsoleBound) return;
  consoleOverlay.dataset.kbConsoleBound = '1';
  const consoleHeader = document.querySelector('#console-window .chassis-panel-header');
  if (consoleModal && typeof makeDraggable === 'function') makeDraggable(consoleModal, consoleHeader, 'console');
  const bindTap = (id, fn, stopTouch = true) => {
    const el = document.getElementById(id);
    if (!el) return;
    const h = (e) => {
      if (stopTouch && e?.type === 'touchend') {
        e.preventDefault();
        e.stopPropagation();
      }
      fn(e);
    };
    el.addEventListener('click', h);
    el.addEventListener('touchend', h);
  };
  bindTap('console-min', () => window.DockManager?.minimize('console'));
  bindTap('console-max', toggleConsoleMaximize, false);
  bindTap('console-close', () => window.DockManager?.closeWindow('console'));
}

export function openConsoleWindow() {
  const consoleOverlay = document.getElementById('console-modal-overlay');
  const consoleModal = document.getElementById('console-window');
  if (!consoleOverlay || !consoleModal) {
    return ensureConsoleDom(bindConsoleWindow)
      .then(() => openConsoleWindow())
      .catch(() => {});
  }
  bindConsoleWindow();
  if (consoleOverlay) {
    if (window.DockManager && !window.DockManager.windows['console']?.el) {
      window.DockManager.register('console', consoleOverlay, '#i-screen', t('front.title', 'Front Panel'), false);
    }
    if (window.DockManager) {
      window.DockManager.restore('console');
    }
    consoleOverlay.style.removeProperty('display');
    consoleOverlay.classList.remove('window-minimized');
    consoleOverlay.classList.add('open');
    if (consoleModal) {
      consoleModal.classList.remove('window-minimized');
      consoleModal.style.removeProperty('display');
      bringToFront(consoleModal);
      consoleModal.classList.remove('window-focus-pulse');
      // not when a refresh brings it back where it was
      if (/** @type {any} */ (window).DockManager?.windowSession?.phase !== 'HYDRATING') {
        requestAnimationFrame(() => {
          consoleModal.classList.add('window-focus-pulse');
          setTimeout(() => consoleModal.classList.remove('window-focus-pulse'), 220);
        });
      }
    }
    if (state.latestStats) {
      window.applyStats?.(state.latestStats, { force: true });
      if (window.updateLcdPages) window.updateLcdPages(state.latestStats);
    }
  }
}
window.openConsoleWindow = openConsoleWindow;

export let _isConsoleMaximized = false;
let _consolePreMaxBounds = null;
let _lastConsoleTouchTs = 0;

export function toggleConsoleMaximize(e) {
  if (e) {
    if (e.type === 'click' && Date.now() - _lastConsoleTouchTs < 450) {
      if (e.preventDefault) {
        e.preventDefault();
        e.stopPropagation();
      }
      return;
    }
    if (e.type === 'touchend') {
      _lastConsoleTouchTs = Date.now();
    }
    if (e.preventDefault) {
      e.preventDefault();
      e.stopPropagation();
    }
  }
  const consoleModal = document.getElementById('console-window');
  if (!consoleModal) return;
  const consoleMax = document.getElementById('console-max');

  animateWindowRectFLIP(consoleModal, () => {
    if (!_isConsoleMaximized) {
      const st = consoleModal.style;
      _consolePreMaxBounds = {
        left: st.left,
        top: st.top,
        transform: st.transform,
        width: st.width,
        height: st.height,
      };
      const scale = Math.max(
        1,
        Math.min(Math.max(320, window.innerWidth - 64) / 712, Math.max(200, window.innerHeight - 150) / 270)
      );
      Object.assign(st, {
        position: 'fixed',
        left: '50%',
        top: 'calc(50% - 20px)',
        transform: `translate(-50%, -50%) scale(${scale.toFixed(3)})`,
        transformOrigin: 'center center',
      });
      consoleModal.dataset.maximized = 'true';
      consoleMax?.setAttribute('title', t('ui.restore_size', 'Restore'));
      _isConsoleMaximized = true;
    } else {
      const prev = _consolePreMaxBounds;
      Object.assign(
        consoleModal.style,
        prev?.left && prev.left !== '50%'
          ? {
              left: prev.left,
              top: prev.top,
              transform: prev.transform || 'none',
              width: prev.width || '',
              height: prev.height || '',
            }
          : { left: '50%', top: '50%', transform: 'translate(-50%, -50%)', width: '', height: '' }
      );
      delete consoleModal.dataset.maximized;
      consoleMax?.setAttribute('title', t('ui.maximize', 'Maximize'));
      _isConsoleMaximized = false;
    }
  });
}
if (typeof window !== 'undefined') {
  window.toggleConsoleMaximize = toggleConsoleMaximize;
}
