/**
 * Pages whose cards moved into their group (setui-b): Storage (setcv-a: drive sleep from Power and
 * the monthly check from Backup), Storage › Drive care (old files to slower drives from Shared
 * folders, the recovery key from Security) and System's own pages (Date and time with the NAS's time zone, Start from before an update, Scheduled
 * tasks with your own scripts, Diagnostics, Restart or shut down: This machine, Power and Security had them),
 * and Apps, the way into each app's own settings.
 * Each card keeps its own code; this says what to draw when a page opens.
 */
const renderMachineCard = () => import('./machine-card.js').then((m) => m.renderMachineCard()).catch(() => {});

/** What each page draws when it opens. */
export const PAGE_LOADERS = {
  // Storage as one page (setcv-a): its summary and pools, drive sleep and the monthly check
  'mgmt-pane-storage-home': () => {
    import('./storage-home.js').then((m) => m.renderStorageHome()).catch(() => {});
    import('../drive-sleep-card.js').then((m) => m.renderDriveSleepCard()).catch(() => {});
    import('./protection.js').then((m) => m.renderScrubCard()).catch(() => {});
    import('../snapshot-locks.js').then((m) => m.renderSnapshotLocksCard()).catch(() => {}); // mkt-h
  },
  'mgmt-pane-storage-care': () => {
    import('../tiering-card.js').then((m) => m.renderTieringCard()).catch(() => {});
    import('../recovery-key-card.js').then((m) => m.renderRecoveryKeyCard()).catch(() => {});
  },
  'mgmt-pane-apps': () => import('./apps-page.js').then((m) => m.renderAppsPage()).catch(() => {}),
  'mgmt-pane-sys-time': () => {
    renderMachineCard();
    import('./date-time.js').then((m) => m.renderDateTime()).catch(() => {});
  },
  'mgmt-pane-sys-boot': () => {
    renderMachineCard();
    import('./boot-copies.js').then((m) => m.renderBootCopies()).catch(() => {});
  },
  'mgmt-pane-sys-disk': () => {
    renderMachineCard();
    import('./system-disk.js').then((m) => m.renderSystemDisk()).catch(() => {});
  },
  // the four cheap verdict lines are read only when Diagnostics itself opens (setcv-d)
  'mgmt-pane-sys-diag': () =>
    renderMachineCard()
      .then(() => import('./diag-tools.js'))
      .then((m) => m.readVerdicts())
      .catch(() => {}),
  'mgmt-pane-sys-svclog': () => {
    renderMachineCard();
    import('./services-page.js').then((m) => m.renderServicesPage()).catch(() => {});
  },
  'mgmt-pane-sys-services': () => {
    renderMachineCard();
    import('./scripts-card.js').then((m) => m.renderScriptsCard()).catch(() => {});
  },
  'mgmt-pane-sys-power': () => {
    renderMachineCard();
    import('./power-switch.js')
      .then((m) => m.renderPowerSwitch(document.getElementById('power-switch')))
      .catch(() => {});
    wireSetupAgain();
  },
};

/** "Run the first setup again" opens the wizard; its button now loads with System's pages. Getting
 *  started opens the desktop's list again (setcv-a: it left the Overview, which the board keeps short). */
export function wireSetupAgain(doc = document) {
  const btn = /** @type {HTMLElement | null} */ (doc.getElementById('btn-launch-setup-wizard'));
  if (!btn || btn.dataset.wired) return false;
  btn.dataset.wired = '1';
  btn.addEventListener('click', () =>
    import('../setup-wizard-gate.js').then((m) => m.openSetupWizard(null, true)).catch(() => {})
  );
  doc
    .getElementById('btn-open-getting-started')
    ?.addEventListener('click', () => import('../getting-started.js').then((m) => m.openChecklist()));
  doc
    .getElementById('btn-open-reset-settings')
    ?.addEventListener('click', () => /** @type {any} */ (window).openManagementSection?.('settings/system/disk'));
  return true;
}

/** Draws what a moved page holds; false for a page that is not one of them. */
export function loadMovedPage(paneId) {
  const load = PAGE_LOADERS[paneId];
  if (!load) return false;
  load();
  return true;
}
