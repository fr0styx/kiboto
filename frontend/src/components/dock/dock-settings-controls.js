// Dock settings UI controls (loaded lazily when Settings -> Look opens).

import { KibotoEventBus } from '../../event-bus.js';
import { prefersReducedMotion } from '../../motion.js';
import { t } from '../../i18n.js';
import { formatFixed } from '../../format.js';
import { showDangerConfirm } from '../../toast.js';
import { applyDockSettings, getDockSettings, showDockToast } from '../dock.js';

export function initParabolicDockMagnification(dockEl) {
  if (!dockEl) dockEl = document.getElementById('os-dock');
  if (!dockEl || dockEl._parabolicBound) return;
  dockEl._parabolicBound = true;
  const radius = 130;

  /** @type {Array<{ el: HTMLElement, center: number }>} */
  let cachedItems = [];
  /** @type {{ magnification: boolean, position: string, scale: number } | null} */
  let cachedSettings = null;
  let cachedVertical = false;
  let magRaf = 0;
  let lastPointerPos = 0;

  const invalidateCache = () => {
    cachedItems = [];
    cachedSettings = null;
  };

  const measureCache = () => {
    const settings = getDockSettings();
    cachedSettings = settings;
    cachedVertical = settings.position === 'left';
    const items = Array.from(dockEl.querySelectorAll('.dock-item'));
    // Read all unscaled item centers in a single read pass (no writes interleaved).
    cachedItems = items.map((el) => {
      const item = /** @type {HTMLElement} */ (el);
      const rect = item.getBoundingClientRect();
      return {
        el: item,
        center: cachedVertical ? rect.top + rect.height / 2 : rect.left + rect.width / 2,
      };
    });
  };

  const applyFrame = () => {
    magRaf = 0;
    if (!cachedSettings || !cachedSettings.magnification || prefersReducedMotion() || !cachedItems.length) return;
    const maxScale = cachedSettings.scale;
    const pointerPos = lastPointerPos;
    // Pure write-only pass using cached item centers (zero getBoundingClientRect on pointermove).
    for (let i = 0; i < cachedItems.length; i++) {
      const entry = cachedItems[i];
      const distance = Math.abs(pointerPos - entry.center);
      const scale = distance < radius ? 1 + (maxScale - 1) * Math.cos((distance / radius) * (Math.PI / 2)) : 1;
      entry.el.style.setProperty('--dock-item-scale', scale.toFixed(3));
    }
  };

  dockEl.addEventListener('pointerenter', () => {
    measureCache();
  });

  dockEl.addEventListener('pointermove', (e) => {
    if (!cachedSettings || !cachedItems.length || !cachedItems[0].el.isConnected) {
      measureCache();
    }
    if (!cachedSettings || !cachedSettings.magnification || prefersReducedMotion() || !cachedItems.length) return;
    lastPointerPos = cachedVertical ? (e.clientY ?? 0) : (e.clientX ?? 0);
    if (!magRaf) {
      magRaf = requestAnimationFrame(applyFrame);
    }
  });

  dockEl.addEventListener('pointerleave', () => {
    if (magRaf) {
      cancelAnimationFrame(magRaf);
      magRaf = 0;
    }
    const items = cachedItems.length ? cachedItems.map((c) => c.el) : Array.from(dockEl.querySelectorAll('.dock-item'));
    for (let i = 0; i < items.length; i++) {
      /** @type {HTMLElement} */ (items[i]).style.setProperty('--dock-item-scale', '1');
    }
    invalidateCache();
  });

  if (typeof window !== 'undefined') {
    window.addEventListener('resize', invalidateCache);
  }
  KibotoEventBus.on?.('dock:geometry-changed', invalidateCache);
  KibotoEventBus.on?.('dock:rendered', invalidateCache);
}

export function syncDockSettingsControlsUI() {
  const { position, magnification, scale, size, autohide } = getDockSettings();
  document.querySelectorAll('.dock-pos-btn').forEach((btn) => {
    const isMatch = /** @type {HTMLElement} */ (btn).dataset.pos === position;
    btn.classList.toggle('active', isMatch);
    btn.setAttribute('aria-checked', isMatch ? 'true' : 'false');
  });
  document.querySelectorAll('.dock-size-btn').forEach((btn) => {
    const isMatch = /** @type {HTMLElement} */ (btn).dataset.size === size;
    btn.classList.toggle('active', isMatch);
    btn.setAttribute('aria-checked', isMatch ? 'true' : 'false');
  });
  const magToggle = /** @type {HTMLInputElement | null} */ (document.getElementById('dock-magnification-toggle'));
  if (magToggle) magToggle.checked = magnification;
  const magSlider = /** @type {HTMLInputElement | null} */ (document.getElementById('dock-magnification-slider'));
  if (magSlider && parseFloat(magSlider.value) !== scale) magSlider.value = scale.toString();
  const magVal = document.getElementById('dock-magnification-val');
  if (magVal) magVal.textContent = `${formatFixed(scale, 2)}x`;
  const autohideToggle = /** @type {HTMLInputElement | null} */ (document.getElementById('dock-autohide-toggle'));
  if (autohideToggle) autohideToggle.checked = autohide;
}

export function initDockSettingsControls() {
  syncDockSettingsControlsUI();
  const dockEl = document.getElementById('os-dock');
  if (dockEl) initParabolicDockMagnification(dockEl);

  const cur = () => getDockSettings();
  document.querySelectorAll('.dock-pos-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const s = cur();
      applyDockSettings(
        /** @type {HTMLElement} */ (btn).dataset.pos,
        s.magnification,
        s.scale,
        s.size,
        s.autohide,
        true
      );
      syncDockSettingsControlsUI();
    });
  });
  document.querySelectorAll('.dock-size-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const s = cur();
      applyDockSettings(
        s.position,
        s.magnification,
        s.scale,
        /** @type {HTMLElement} */ (btn).dataset.size,
        s.autohide,
        true
      );
      syncDockSettingsControlsUI();
    });
  });
  const magToggle = document.getElementById('dock-magnification-toggle');
  if (magToggle) {
    magToggle.addEventListener('change', (e) => {
      const s = cur();
      applyDockSettings(
        s.position,
        /** @type {HTMLInputElement} */ (e.target).checked,
        s.scale,
        s.size,
        s.autohide,
        true
      );
      syncDockSettingsControlsUI();
    });
  }
  const magSlider = document.getElementById('dock-magnification-slider');
  if (magSlider) {
    const onSlide = (persist) => (e) => {
      const s = cur();
      applyDockSettings(
        s.position,
        s.magnification,
        parseFloat(/** @type {HTMLInputElement} */ (e.target).value),
        s.size,
        s.autohide,
        persist
      );
      syncDockSettingsControlsUI();
    };
    magSlider.addEventListener('input', onSlide(false));
    magSlider.addEventListener('change', onSlide(true));
  }
  const autohideToggle = document.getElementById('dock-autohide-toggle');
  if (autohideToggle) {
    autohideToggle.addEventListener('change', (e) => {
      const s = cur();
      applyDockSettings(
        s.position,
        s.magnification,
        s.scale,
        s.size,
        /** @type {HTMLInputElement} */ (e.target).checked,
        true
      );
      syncDockSettingsControlsUI();
    });
  }
  const resetBtn = document.getElementById('dock-reset-btn');
  if (resetBtn) {
    resetBtn.addEventListener('click', () =>
      showDangerConfirm(
        t('mgmt.dock_reset_title', 'Reset the dock?'),
        t('mgmt.dock_reset_msg', "The dock's place, size, magnifying and hiding go back to Kiboto's defaults."),
        () => {
          applyDockSettings('bottom', true, 1.45, 'medium', false, true);
          syncDockSettingsControlsUI();
          showDockToast(t('mgmt.dock_reset_toast', 'Dock settings restored to defaults'));
        },
        null,
        { okText: t('settings.reset_ok', 'Reset') }
      )
    );
  }
}
