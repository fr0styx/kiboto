// Lazy-loaded Mission Control dock settings controls (position, size, magnification, autohide, reset).

import { t } from '../../i18n.js';

export function bindDockSettingsControls({
  applySavedDockSettings,
  initParabolicDockMagnification,
  applyDockSettings,
  getDockSettings,
  showDockToast,
  showDangerConfirm,
}) {
  applySavedDockSettings();

  const dockEl = document.getElementById('os-dock');
  if (dockEl) initParabolicDockMagnification(dockEl);

  const cur = () => getDockSettings();
  const update = (patch, persist = true) => {
    const s = { ...cur(), ...patch };
    applyDockSettings(s.position, s.magnification, s.scale, s.size, s.autohide, persist);
  };

  document.querySelectorAll('.dock-pos-btn').forEach((btn) => {
    btn.addEventListener('click', () => update({ position: /** @type {HTMLElement} */ (btn).dataset.pos }));
  });
  document.querySelectorAll('.dock-size-btn').forEach((btn) => {
    btn.addEventListener('click', () => update({ size: /** @type {HTMLElement} */ (btn).dataset.size }));
  });

  const magToggle = document.getElementById('dock-magnification-toggle');
  if (magToggle) {
    magToggle.addEventListener('change', (e) =>
      update({ magnification: /** @type {HTMLInputElement} */ (e.target).checked })
    );
  }

  const magSlider = document.getElementById('dock-magnification-slider');
  if (magSlider) {
    magSlider.addEventListener('input', (e) =>
      update({ scale: parseFloat(/** @type {HTMLInputElement} */ (e.target).value) }, false)
    );
    magSlider.addEventListener('change', (e) =>
      update({ scale: parseFloat(/** @type {HTMLInputElement} */ (e.target).value) }, true)
    );
  }

  const autohideToggle = document.getElementById('dock-autohide-toggle');
  if (autohideToggle) {
    autohideToggle.addEventListener('change', (e) =>
      update({ autohide: /** @type {HTMLInputElement} */ (e.target).checked })
    );
  }

  const resetBtn = document.getElementById('dock-reset-btn');
  if (resetBtn) {
    resetBtn.addEventListener('click', () =>
      showDangerConfirm(
        t('mgmt.dock_reset_title', 'Reset the dock?'),
        t('mgmt.dock_reset_msg', "The dock's place, size, magnifying and hiding go back to Kiboto's defaults."),
        () => {
          applyDockSettings('bottom', true, 1.45, 'medium', false, true);
          showDockToast(t('mgmt.dock_reset_toast', 'Dock settings restored to defaults'));
        },
        null,
        { okText: t('settings.reset_ok', 'Reset') }
      )
    );
  }
}
