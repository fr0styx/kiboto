/**
 * The setup wizard loads only when it is needed (PERF-9): the default password is still in use,
 * someone signs in with it, or the wizard is opened from Mission Control.
 */
import { onManagementDom } from '../management-dom.js';
import { applyTranslations, textsComplete } from '../i18n.js';

let _wizard = null;
let _ready = false;

/** The wizard's markup is not in index.html (budgetmv2: first-load room): it comes with its code and
 *  is in the page, in its own language, before the wizard is wired or shown. */
export function putWizardInPage(markup) {
  if (document.getElementById('setup-wizard-modal')) return;
  const slot = document.getElementById('setup-wizard-slot');
  if (slot) slot.insertAdjacentHTML('beforebegin', markup);
  else document.body.insertAdjacentHTML('beforeend', markup);
  slot?.remove();
  applyTranslations(document.getElementById('setup-wizard-modal') || document);
}

export function loadSetupWizard() {
  // the step bar and its buttons are drawn once: in the whole language, not the sign-in part (OS10-UI-9)
  _wizard ||= Promise.all([
    import('./setup-wizard.js'),
    import('../windows/setup-wizard.html?raw'),
    textsComplete(),
  ]).then(([m, { default: markup }]) => {
    putWizardInPage(markup);
    m.initSetupWizard();
    _ready = true;
    return m;
  });
  return _wizard;
}

export function checkAndTriggerSetupWizard(stats) {
  return loadSetupWizard().then((m) => m.checkAndTriggerSetupWizard(stats));
}

export function openSetupWizard(stats = null, forced = false) {
  return loadSetupWizard().then((m) => m.openSetupWizard(stats, forced));
}

/** What main.js starts, before the wizard has loaded: window.openSetupWizard (for the
 * end-to-end tests and anything else that opens it by name) and Mission Control's button. */
export function initSetupWizardLauncher() {
  if (typeof window !== 'undefined')
    window.openSetupWizard = (stats = null, forced = false) => openSetupWizard(stats, forced);
  onManagementDom(() => {
    const btn = document.getElementById('btn-launch-setup-wizard');
    // once loaded, the wizard's own handler on this button takes over
    if (btn) btn.addEventListener('click', () => _ready || openSetupWizard(null, true));
  });
}
