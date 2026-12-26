// The snap-assist layouts offered on the maximise button.
// Part of dock.js, split out by ARC-5.

import { t } from '../../i18n.js';
import { getSnapGeometry } from './snap.js';
import { hideSnapGhost, showSnapGhost } from './window-drag.js';

const MAX_BTN_SELECTOR =
  '.win-btn.max-btn, #console-max, #management-max, #fb-max, #smart-modal-max, #copy-toast-max, #setup-wizard-max';
const SNAP_WIN_SELECTOR =
  '.os-window, .win-box, .modal-container, .chassis-front-panel, .mgmt-app-window, .file-manager-window, .smart-modal-window, .container-inspector-window';

/** @type {{ onOver: (e: Event) => void, onOut: (e: Event) => void, onFocusIn: (e: Event) => void, onFocusOut: (e: Event) => void, onKeyDown: (e: KeyboardEvent) => void, onContextMenu: () => void, onPointerDown: (e: Event) => void, onBlur: () => void } | null} */
let _docHandlers = null;

/** @param {{ applyWindowSnap?: Function, keyboardFocused?: Function, resolveCanonicalWindowId?: Function }} [deps] */
export function initSnapAssistFlyout({ applyWindowSnap, keyboardFocused, resolveCanonicalWindowId } = {}) {
  if (typeof document === 'undefined') return;
  let flyout = document.getElementById('snap-assist-flyout');
  if (!flyout && document.body) {
    flyout = document.createElement('div');
    flyout.id = 'snap-assist-flyout';
    flyout.className = 'snap-assist-flyout';
    flyout.setAttribute('role', 'dialog');
    flyout.setAttribute('aria-label', t('snap.layouts', 'Window layouts'));
    flyout.setAttribute('data-i18n-aria-label', 'snap.layouts');
    flyout.setAttribute('aria-hidden', 'true');
    flyout.innerHTML = `
      <div class="snap-layout-title">${t('snap.layouts', 'Window layouts')}</div>
      <div class="snap-templates-grid">
        <div class="snap-card" title="${t('ui.split_screen_1_2', 'Split screen (1/2)')}" data-i18n-title="ui.split_screen_1_2">
          <button class="snap-slot" data-snap="left" aria-label="${t('ui.snap_left_half', 'Snap left half')}" data-i18n-aria-label="ui.snap_left_half"></button>
          <button class="snap-slot" data-snap="right" aria-label="${t('ui.snap_right_half', 'Snap right half')}" data-i18n-aria-label="ui.snap_right_half"></button>
        </div>
        <div class="snap-card snap-card-quad" title="${t('ui.quarter_grid_1_4', 'Quarter grid (1/4)')}" data-i18n-title="ui.quarter_grid_1_4">
          <button class="snap-slot" data-snap="top-left" aria-label="${t('ui.snap_top_left', 'Snap top left')}" data-i18n-aria-label="ui.snap_top_left"></button>
          <button class="snap-slot" data-snap="top-right" aria-label="${t('ui.snap_top_right', 'Snap top right')}" data-i18n-aria-label="ui.snap_top_right"></button>
          <button class="snap-slot" data-snap="bottom-left" aria-label="${t('ui.snap_bottom_left', 'Snap bottom left')}" data-i18n-aria-label="ui.snap_bottom_left"></button>
          <button class="snap-slot" data-snap="bottom-right" aria-label="${t('ui.snap_bottom_right', 'Snap bottom right')}" data-i18n-aria-label="ui.snap_bottom_right"></button>
        </div>
      </div>
    `;
    document.body.appendChild(flyout);
  }

  if (!flyout) return;

  // Tear down prior global listeners if re-initialized (e.g. across tests)
  if (_docHandlers && document.body) {
    document.body.removeEventListener('mouseover', _docHandlers.onOver);
    document.body.removeEventListener('mouseout', _docHandlers.onOut);
    document.body.removeEventListener('focusin', _docHandlers.onFocusIn);
    document.body.removeEventListener('focusout', _docHandlers.onFocusOut);
    document.removeEventListener('keydown', _docHandlers.onKeyDown);
    document.removeEventListener('contextmenu', _docHandlers.onContextMenu, true);
    document.removeEventListener('pointerdown', _docHandlers.onPointerDown, true);
    window.removeEventListener('blur', _docHandlers.onBlur);
    _docHandlers = null;
  }

  let activeTargetWindow = null;
  let activeTargetWinId = null;
  let hideTimer = null;
  let showTimer = null;

  const hideNow = () => {
    clearTimeout(showTimer);
    clearTimeout(hideTimer);
    hideSnapGhost();
    if (flyout.classList.contains('visible')) {
      flyout.classList.remove('visible');
      flyout.setAttribute('aria-hidden', 'true');
    }
  };

  const showFlyout = (btn) => {
    clearTimeout(hideTimer);
    clearTimeout(showTimer);
    showTimer = setTimeout(() => {
      const win = btn.closest(SNAP_WIN_SELECTOR) || btn.closest('[id$="-window"]');
      if (!win) return;
      activeTargetWindow = win;
      activeTargetWinId = resolveCanonicalWindowId ? resolveCanonicalWindowId(win) : win.dataset?.windowId || win.id;

      const rect = btn.getBoundingClientRect();
      flyout.style.top = `${rect.bottom + 6}px`;
      flyout.style.left = `${Math.min(window.innerWidth - 230, Math.max(10, rect.left - 100))}px`;
      flyout.classList.add('visible');
      flyout.setAttribute('aria-hidden', 'false');
    }, 180);
  };

  const scheduleHide = () => {
    clearTimeout(showTimer);
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => {
      hideSnapGhost();
      flyout.classList.remove('visible');
      flyout.setAttribute('aria-hidden', 'true');
    }, 220);
  };

  if (!(/** @type {any} */ (flyout)._snapSlotsBound)) {
    /** @type {any} */ (flyout)._snapSlotsBound = true;
    flyout.addEventListener('mouseenter', () => clearTimeout(hideTimer));
    flyout.addEventListener('mouseleave', () => {
      hideSnapGhost();
      scheduleHide();
    });

    flyout.querySelectorAll('.snap-slot').forEach((slot) => {
      const slotEl = /** @type {HTMLElement} */ (slot);
      const previewZone = () => {
        const zone = slotEl.dataset.snap;
        if (!zone) return;
        const geom = getSnapGeometry(zone);
        if (geom) showSnapGhost(geom);
      };
      slotEl.addEventListener('mouseenter', previewZone);
      slotEl.addEventListener('focus', previewZone);
      slotEl.addEventListener('mouseleave', hideSnapGhost);
      slotEl.addEventListener('blur', hideSnapGhost);
      slotEl.addEventListener('click', (e) => {
        e.stopPropagation();
        const zone = slotEl.dataset.snap;
        hideSnapGhost();
        if (zone && activeTargetWindow) {
          applyWindowSnap?.(activeTargetWindow, zone, activeTargetWinId);
        }
        flyout.classList.remove('visible');
        flyout.setAttribute('aria-hidden', 'true');
      });
    });
  }

  const isMaxBtn = (el) => el && el.closest && el.closest(MAX_BTN_SELECTOR);

  // Pure event delegation (no per-button duplicate listeners or body MutationObserver)
  const onOver = (e) => {
    const btn = isMaxBtn(e.target);
    if (btn) showFlyout(btn);
  };
  const onOut = (e) => {
    const btn = isMaxBtn(e.target);
    if (btn) scheduleHide();
  };
  const onFocusIn = (e) => {
    const btn = isMaxBtn(e.target);
    if (btn && (!keyboardFocused || keyboardFocused(btn))) showFlyout(btn);
  };
  const onFocusOut = (e) => {
    const btn = isMaxBtn(e.target);
    if (btn) scheduleHide();
  };
  const onKeyDown = (e) => {
    if (e.key === 'Escape') hideNow();
  };
  const onContextMenu = () => hideNow();
  const onPointerDown = (e) => {
    if (!flyout.contains(/** @type {Node | null} */ (e.target))) hideNow();
  };
  const onBlur = () => hideNow();

  if (document.body) {
    document.body.addEventListener('mouseover', onOver);
    document.body.addEventListener('mouseout', onOut);
    document.body.addEventListener('focusin', onFocusIn);
    document.body.addEventListener('focusout', onFocusOut);
  }
  document.addEventListener('keydown', onKeyDown);
  document.addEventListener('contextmenu', onContextMenu, true);
  document.addEventListener('pointerdown', onPointerDown, true);
  window.addEventListener('blur', onBlur);

  _docHandlers = { onOver, onOut, onFocusIn, onFocusOut, onKeyDown, onContextMenu, onPointerDown, onBlur };
}
