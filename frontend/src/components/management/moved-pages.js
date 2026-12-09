/**
 * Pages whose cards moved into their group (setui-b): Storage › Drive care (drive sleep from Power,
 * the monthly check from Backup, old files to slower drives from Shared folders, the recovery key
 * from Security) and System's own pages (Date and time with the NAS's time zone, Start from before an update, Services and
 * your own scripts, Diagnostics, Restart or shut down: This machine, Power and Security had them),
 * and Apps, the way into each app's own settings.
 * Each card keeps its own code; this says what to draw when a page opens.
 */
const renderMachineCard = () => import('./machine-card.js').then((m) => m.renderMachineCard()).catch(() => {});

/** What each page draws when it opens. */
export const PAGE_LOADERS = {
  'mgmt-pane-storage-care': () => {
    import('../drive-sleep-card.js').then((m) => m.renderDriveSleepCard()).catch(() => {});
    import('./protection.js').then((m) => m.renderScrubCard()).catch(() => {});
    import('../tiering-card.js').then((m) => m.renderTieringCard()).catch(() => {});
    import('../recovery-key-card.js').then((m) => m.renderRecoveryKeyCard()).catch(() => {});
  },
  'mgmt-pane-apps': () => import('./apps-page.js').then((m) => m.renderAppsPage()).catch(() => {}),
  'mgmt-pane-sys-time': () => {
    renderMachineCard();
    import('./server-zone.js').then((m) => m.renderServerZone()).catch(() => {});
  },
  'mgmt-pane-sys-boot': () => renderMachineCard(),
  'mgmt-pane-sys-diag': () => renderMachineCard(),
  'mgmt-pane-sys-services': () => {
    renderMachineCard();
    import('./scripts-card.js').then((m) => m.renderScriptsCard()).catch(() => {});
  },
  'mgmt-pane-sys-power': () => {
    import('./power-switch.js')
      .then((m) => m.renderPowerSwitch(document.getElementById('power-switch')))
      .catch(() => {});
    wireSetupAgain();
  },
};

/** "Run the first setup again" opens the wizard; its button now loads with System's pages. */
export function wireSetupAgain(doc = document) {
  const btn = /** @type {HTMLElement | null} */ (doc.getElementById('btn-launch-setup-wizard'));
  if (!btn || btn.dataset.wired) return false;
  btn.dataset.wired = '1';
  btn.addEventListener('click', () =>
    import('../setup-wizard-gate.js').then((m) => m.openSetupWizard(null, true)).catch(() => {})
  );
  return true;
}

/** Draws what a moved page holds; false for a page that is not one of them. */
export function loadMovedPage(paneId) {
  const load = PAGE_LOADERS[paneId];
  if (!load) return false;
  load();
  return true;
}
