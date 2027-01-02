import {
  ensureManagementDom,
  ensureManagementSection,
  isLazyManagementSection,
  isManagementDomReady,
  isManagementSectionReady,
  onManagementDom,
  prefetchManagementSection,
  resolveLazySectionId,
} from '../management-dom.js';
import { syncWidgetSettingsUI } from './widgets.js';
import { isNvmeDrive } from './temp-rule.js';
import { refreshAndSay } from './refresh-say.js';
import {
  loadAboutPane,
  loadAccountPane,
  loadBackupExtras,
  loadSecurityPane,
  loadConnectionsPane,
} from './management/admin-panes.js';
import { kibPaneFor, loadKibExtras, mayManageKib } from './management/kib-access.js';

const KIB_WINDOW_PANES = new Set(['mgmt-pane-ai-chat', 'mgmt-pane-ai-rag', 'mgmt-pane-ai-visual']);
import { syncDesktopThemeUI, openDrawer, restoreHardwareTabsToManagement } from './settings.js';
import {
  initSettingsDirtyGuard,
  guardDirtyNavigation,
  markSettingsClean,
  snapshotPane,
  isSettingsDirty,
  discardSettingsChanges,
} from './management/dirty-guard.js';
import { KibotoEventBus } from '../event-bus.js';
import {
  applyDashboardLayout,
  fetchDashboardLayout,
  fitMiniPreviewScale,
  syncMiniPreviewTelemetry,
} from './mini-preview.js';
import {
  fetchAndRenderChassisTwin,
  fetchAndRenderStorageTopology,
  fetchAndRenderNetworkShares,
  fetchAndRenderRemoteStorage,
  openNewCloudRemoteModal,
  openCreateStoragePoolModal,
  getThermalLevel,
} from './chassis-visualizer.js';
import { bringToFront, DockManager, makeDraggable, saveOpenWindowsState, toggleWindowMaximize } from './dock.js';
import {
  setStateHooks,
  applyPendingAppState,
  peekPendingAppState,
  takePendingAppState,
} from './dock/app-state-registry.js';
import { state } from '../state.js';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { trapFocus, escapeHtml, copyTextToClipboard } from '../utils.js';
import { loadTexts, t, getLanguage } from '../i18n.js';
import '../styles/management-lazy.css';
import '../styles/bundles-lazy.css'; // Mission Control's own sheet loads with this code (ARC-12)
import { wireTablists, markCurrent } from './tab-a11y.js';
import { highlightEntry, homeEntry, mayNotOpen } from './management/sidebar-current.js';
import { loadMovedPage } from './management/moved-pages.js';
import {
  beginSettingsNavigation,
  clearAddress,
  groupOf,
  settingsBack,
  toOverview,
  syncFrontEntry,
  syncPageHead,
  settingsTarget,
  loadDrawnPages,
  syncSettingsNav,
  wireSettingsNav,
  writeOpenAddress,
} from './management/settings-nav.js';
import { openFilePreviewModal } from './file-preview-modal.js';
import {
  fetchAndRenderUpsTelemetry,
  initUpsDrawerControls,
  loadUpsConfigToDrawer,
  renderUpsTelemetry,
} from './management/ups.js';
import {
  fetchAndRenderCopyHistory,
  fetchAndRenderNetworkTopology,
  fetchAndRenderReplication,
  fetchAndRenderTailscaleDetails,
  initNetworkControls,
  loadNetworkPage,
} from './management/network.js';
import { closeHttpsGuideModal, handleSecurityAdvisorClick } from './management/security.js';
import {
  applySystemUpdate,
  copySupportMarkdown,
  downloadDiagnosticsBundle,
  fetchAndRenderSystemAbout,
  previewDiagnosticsSummary,
  revertSystemUpdate,
  setUpdateChannel,
  syncBackupJobForm,
} from './management/system.js';
import {
  fetchAndRenderAppBackups,
  fetchAndRenderBackupJobs,
  fetchAndRenderSystemSnapshots,
  loadBackupPane,
} from './management/backup.js';
import { renderStatusSummary } from './management/overview.js';
import { installHealthSignal } from './management/health-signal.js';
import {
  _getActiveAiSearchQuery,
  _renderAiRagInitialEmptyState,
  fetchAndRenderAiStatus,
  initAiKnowledgeEngine,
  runAiVisualSearch,
} from './management/ai.js';
import { watchSideScrollIn, watchTableCardsIn } from '../side-scroll.js';
import { attachMobileCardTables } from '../ui/mobile-primitives.js';
import { FIXED_PCT, askFixedSpeed, modeName } from './fan-modes.js';
import { renderCoolingStatus } from './hw-status.js';
import { addLateIcons } from '../icons/late-icons.js';

addLateIcons(); // Settings' refresh, key and plus icons are not in the first load (budgetmv)

// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('settings');

/** A smooth scroll, or a jump when the person asked for less motion (OS9-UI-23l). */
const smoothScroll = () => (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth');

export * from './management/docker.js';
export * from './management/ups.js';
export * from './management/network.js';
export * from './management/security.js';
export * from './management/system.js';
export * from './management/notifications.js';
export * from './management/backup.js';
export * from './management/ai.js';

if (typeof window !== 'undefined') {
  window.openFilePreviewModal = openFilePreviewModal;
}

let _activeProfile = 'balanced';
let _unbindMgmtTrap = null;

// The deploy button: a soft tint of the accent with a thin border, like the dialog's other controls.

/**
 * A pane scrolls a focused control into view below its sticky strips (the page's tabs, My account's
 * index), not under them (A11-UX-20, WCAG 2.4.11).
 * @param {HTMLElement} pane the scrolling content pane
 */
export function stripPadding(pane) {
  let h = 0;
  for (const sel of ['.mgmt-sticky-subnav', '.acc-index']) {
    const strip = [...pane.querySelectorAll(sel)].find((el) => /** @type {HTMLElement} */ (el).offsetHeight > 0);
    h += strip ? /** @type {HTMLElement} */ (strip).offsetHeight : 0;
  }
  pane.style.scrollPaddingTop = h ? `${h + 8}px` : '';
}

/**
 * The tab strip at the top of a page is clear, so the window's glass shows through it; while the pane is
 * scrolled it takes the window's tint (CSS .subnav-over) so text passing under the tabs does not show.
 * @param {HTMLElement} pane the scrolling content pane
 */
export function watchSubnavScroll(pane) {
  const update = () => pane.classList.toggle('subnav-over', pane.scrollTop > 2);
  const sized = () => {
    update();
    stripPadding(pane);
  };
  if (!pane.dataset.subnavWatch) {
    pane.dataset.subnavWatch = '1';
    pane.addEventListener('scroll', update, { passive: true });
    // shown again already scrolled (the window reopened, or a widget opened the same section), the
    // pane sends no scroll event: the strip stayed clear over the text under it
    if (typeof ResizeObserver !== 'undefined') new ResizeObserver(sized).observe(pane);
  }
  update();
  // Defer offsetHeight read in stripPadding so showSection() never forces synchronous layout
  requestAnimationFrame(sized);
}

/** The window's title icon: the page's own from the sidebar (Kib's face for Kib), Settings' on the
 * overview. It showed Settings' grid on every page. */
export function titleIconOf(targetId, doc = document) {
  const use = doc.querySelector('#management-window-header .mgmt-title-ic use');
  if (!use) return;
  const item = targetId ? doc.querySelector(`.mgmt-sidebar-item[data-mgmt-target="${targetId}"] use`) : null;
  use.setAttribute('href', item?.getAttribute('href') || '#i-management');
}

export function setDeployButtonTone(btn, tone) {
  const color = tone === 'danger' ? 'var(--err, #eb5757)' : 'var(--brand, #33cdb8)';
  btn.style.background = `color-mix(in srgb, ${color} 22%, transparent)`;
  btn.style.border = `1px solid color-mix(in srgb, ${color} 55%, transparent)`;
  btn.style.color = 'var(--text, #e6eaea)';
}

/** Calendar's old Settings page and its names: links to them open the Calendar app (D2). */
export const CALENDAR_IDS = new Set(['mgmt-sec-calendar', 'mgmt-pane-calendar', 'calendar']);

/** Settings' old Notifications pages: they open the Notification Center's Settings on this view. */
const NOTIF_PANES = /** @type {Record<string, string>} */ ({
  'mgmt-pane-notifications': 'house',
  'mgmt-pane-my-alerts': 'me',
});

export const SUBPANE_MAP = {
  // --- Pillar 1: Dashboard & Telemetry ---
  'dashboard': { section: 'mgmt-sec-activity', pane: 'mgmt-pane-metrics' },
  'activity': { section: 'mgmt-sec-activity', pane: 'mgmt-pane-metrics' }, // Right now first (SET-27); History by name
  'telemetry': { section: 'mgmt-sec-activity', pane: 'mgmt-pane-metrics' },
  'mgmt-sec-activity': { section: 'mgmt-sec-activity', pane: 'mgmt-pane-metrics' },
  'mgmt-sec-metrics': { section: 'mgmt-sec-activity', pane: 'mgmt-pane-metrics' },
  'mgmt-pane-metrics': { section: 'mgmt-sec-activity', pane: 'mgmt-pane-metrics' },

  // --- Pillar 2: Storage & Disks ---
  // Storage opens on its one page (setcv-a); the drive bays and pools stay a page of their own
  'storage': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-storage-home' },
  'mgmt-sec-storage': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-storage-home' },
  'mgmt-pane-storage-home': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-storage-home' },
  'mgmt-pane-chassis-twin': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-chassis-twin' },
  'mgmt-pane-chassis': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-storage-topo' },
  'mgmt-sec-pools': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-storage-topo' },
  'mgmt-pane-pools': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-storage-topo' },
  'storage-pools': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-storage-topo' },
  'mgmt-pane-storage-topo': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-storage-topo' },
  'mgmt-pane-storage-shares': { section: 'mgmt-sec-shares', pane: 'mgmt-pane-storage-shares' },
  'mgmt-sec-shares': { section: 'mgmt-sec-shares', pane: 'mgmt-pane-storage-shares' }, // its own section (SET-22)
  'mgmt-pane-storage-remotes': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-storage-remotes' },
  'mgmt-pane-storage-disks': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-chassis-twin' }, // the hidden inventory went (setui-b)
  'mgmt-pane-storage-care': { section: 'mgmt-sec-storage', pane: 'mgmt-pane-storage-care' }, // Drive care (setui-b)
  'mgmt-sec-copy': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-copy' },
  'mgmt-pane-copy': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-copy' },
  'mgmt-pane-storage-ingest': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-copy' },
  'mgmt-sec-ingest': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-copy' },
  'mgmt-pane-storage-replication': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-backups' }, // moved to Backup (SET-22 Storage 3)

  // --- Pillar 3: Containers & Apps ---
  'containers': { section: 'mgmt-sec-docker', pane: 'mgmt-pane-docker' },
  'docker': { section: 'mgmt-sec-docker', pane: 'mgmt-pane-docker' },
  'apps': { section: 'mgmt-sec-docker', pane: 'mgmt-pane-docker' },
  'mgmt-sec-docker': { section: 'mgmt-sec-docker', pane: 'mgmt-pane-docker' },
  'mgmt-pane-docker': { section: 'mgmt-sec-docker', pane: 'mgmt-pane-docker' },
  'mgmt-sec-catalog': { section: 'mgmt-sec-docker', pane: 'mgmt-pane-docker' },
  'mgmt-pane-docker-compose': { section: 'mgmt-sec-docker', pane: 'mgmt-pane-docker' },
  'mgmt-pane-docker-catalog': { section: 'mgmt-sec-docker', pane: 'mgmt-pane-docker-catalog' },
  'catalog': { section: 'mgmt-sec-docker', pane: 'mgmt-pane-docker-catalog' },
  'mgmt-pane-docker-prune': { section: 'mgmt-sec-docker', pane: 'mgmt-pane-docker' },

  // --- Pillar 4: Virtual Machines ---
  'vms': { section: 'mgmt-sec-vms', pane: 'mgmt-pane-vms-list' },
  'vm': { section: 'mgmt-sec-vms', pane: 'mgmt-pane-vms-list' },
  'vm-manager': { section: 'mgmt-sec-vms', pane: 'mgmt-pane-vms-list' },
  'mgmt-sec-vms': { section: 'mgmt-sec-vms', pane: 'mgmt-pane-vms-list' },
  'mgmt-pane-vms-list': { section: 'mgmt-sec-vms', pane: 'mgmt-pane-vms-list' },
  'mgmt-pane-vms-kvm': { section: 'mgmt-sec-vms', pane: 'mgmt-pane-vms-kvm' },

  // --- Pillar 5: Network & Sharing ---
  'network': { section: 'mgmt-sec-network', pane: 'mgmt-pane-network' },
  'mgmt-sec-network': { section: 'mgmt-sec-network', pane: 'mgmt-pane-network' },
  'mgmt-pane-network': { section: 'mgmt-sec-network', pane: 'mgmt-pane-network' },
  'mgmt-pane-network-physical': { section: 'mgmt-sec-network', pane: 'net-p-wiring' }, // Network's pages (setcv-f)
  'mgmt-pane-network-wireguard': { section: 'mgmt-sec-away', pane: 'mgmt-pane-network-wireguard' },
  'mgmt-sec-away': { section: 'mgmt-sec-away', pane: 'mgmt-pane-network-wireguard' }, // Away from home, its own page (SET-24)
  'mgmt-pane-network-services': { section: 'mgmt-sec-network', pane: 'mgmt-pane-network' }, // sections of one page now (SET-24)
  'mgmt-pane-network-ports': { section: 'mgmt-sec-network', pane: 'net-p-services' },
  'ports': { section: 'mgmt-sec-network', pane: 'net-p-services' },

  // --- Pillar 6: Hardware & Profiles ---
  'hardware': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-hardware-overview' },
  'mgmt-sec-hardware': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-hardware-overview' },
  'mgmt-pane-hardware': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-hardware-overview' },
  'mgmt-pane-hardware-overview': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-hardware-overview' },
  'mgmt-sec-services': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-unraid' }, // Backward compat
  'mgmt-sec-unraid': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-unraid' },
  'mgmt-pane-unraid': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-unraid' },
  'mgmt-pane-hardware-fans': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-hardware-fans' },
  'mgmt-pane-hardware-led': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-hardware-led' },
  'mgmt-pane-hardware-lcd': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-hardware-lcd' },
  'mgmt-pane-hardware-copy': { section: 'mgmt-sec-hardware', pane: 'mgmt-pane-hardware-copy' },
  'mgmt-pane-hardware-ups': { section: 'mgmt-sec-ups', pane: null },

  // --- Pillar 7: Power & Battery (Dedicated 1st-Class Section) ---
  'power': { section: 'mgmt-sec-ups', pane: null },
  'mgmt-sec-ups': { section: 'mgmt-sec-ups', pane: null },
  'ups': { section: 'mgmt-sec-ups', pane: null },
  'mgmt-pane-ups': { section: 'mgmt-sec-ups', pane: null },

  // --- Pillar 7: System & Identity ---
  'system': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-security' },
  'mgmt-sec-system': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-backups' },
  'mgmt-sec-system-group': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-security' },
  'mgmt-pane-system': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-backups' },
  'mgmt-sec-security': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-security' },
  'mgmt-pane-security': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-security' },
  'mgmt-sec-users': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-users' },
  'mgmt-pane-users': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-users' },
  'mgmt-pane-account': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-account' }, // My account (SET-19)
  'mgmt-sec-backups': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-backups' },
  'mgmt-pane-backups': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-backups' },
  'shr-mac': { section: 'mgmt-sec-system-group', pane: 'bkp-devices' },
  'bkp-computers': { section: 'mgmt-sec-system-group', pane: 'bkp-devices' },
  'folders/mac': { section: 'mgmt-sec-system-group', pane: 'bkp-devices' },
  'backup/computers': { section: 'mgmt-sec-system-group', pane: 'bkp-devices' },
  'mgmt-sec-notifications': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-notifications' },
  'mgmt-pane-notifications': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-notifications' },
  'mgmt-sec-events': { section: 'mgmt-sec-activity', pane: 'mgmt-pane-events' },
  'mgmt-pane-events': { section: 'mgmt-sec-activity', pane: 'mgmt-pane-events' },
  'mgmt-sec-about': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-about' },
  // This machine's parts went to their pages (setui-b): the system disk is on About
  'mgmt-pane-machine': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-about' },
  'machine': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-about' },
  'diagnostics': { section: 'mgmt-sec-system', pane: 'mgmt-pane-sys-diag' },
  'mgmt-pane-apps': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-apps' }, // Apps (setui-b)
  'mgmt-pane-sys-time': { section: 'mgmt-sec-system', pane: 'mgmt-pane-sys-time' },
  'mgmt-pane-sys-boot': { section: 'mgmt-sec-system', pane: 'mgmt-pane-sys-boot' },
  'mgmt-pane-sys-svclog': { section: 'mgmt-sec-system', pane: 'mgmt-pane-sys-svclog' },
  'mgmt-pane-sys-disk': { section: 'mgmt-sec-system', pane: 'mgmt-pane-sys-disk' },
  'mgmt-pane-sys-services': { section: 'mgmt-sec-system', pane: 'mgmt-pane-sys-services' },
  'mgmt-pane-sys-diag': { section: 'mgmt-sec-system', pane: 'mgmt-pane-sys-diag' },
  'mgmt-pane-sys-power': { section: 'mgmt-sec-system', pane: 'mgmt-pane-sys-power' },
  'mgmt-pane-about': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-about' },
  'mgmt-pane-connections': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-connections' }, // SET-23, decision 8

  // --- Appearance (Preserving Wallpaper section compatibility) ---
  'appearance': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-wallpaper' },
  'mgmt-sec-wallpaper': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-wallpaper' },
  'mgmt-pane-wallpaper': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-wallpaper' },
  'mgmt-pane-widgets': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-widgets' },
  'mgmt-pane-theme': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-theme' },
  'mgmt-sec-theme': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-theme' },
  'mgmt-pane-glass': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-glass' },
  'mgmt-sec-glass': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-glass' },
  'mgmt-pane-dock': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-dock' },
  'mgmt-sec-dock': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-dock' },
  'mgmt-pane-screensaver': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-screensaver' },
  'mgmt-sec-screensaver': { section: 'mgmt-sec-wallpaper', pane: 'mgmt-pane-screensaver' },
  'mgmt-sec-language': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-language' },
  'mgmt-pane-language': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-language' },
  'timezone': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-language' },
  'clock': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-language' },
  'time': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-language' },
  'language': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-language' },
  'region': { section: 'mgmt-sec-system-group', pane: 'mgmt-pane-language' },

  // --- Pillar 8: AI Knowledge & Visual Search (Kib) ---
  // Settings → Kib is the settings; Ask and Search open the Kib window (AI decision 1)
  'ai': { section: 'mgmt-sec-ai', pane: 'mgmt-pane-ai-index' },
  'chatbot': { section: 'mgmt-sec-ai', pane: 'mgmt-pane-ai-chat' },
  'chat': { section: 'mgmt-sec-ai', pane: 'mgmt-pane-ai-chat' },
  'rag': { section: 'mgmt-sec-ai', pane: 'mgmt-pane-ai-rag' },
  'ai-chat': { section: 'mgmt-sec-ai', pane: 'mgmt-pane-ai-chat' },
  'mgmt-sec-ai': { section: 'mgmt-sec-ai', pane: 'mgmt-pane-ai-index' },
  'mgmt-sec-ai-rag': { section: 'mgmt-sec-ai', pane: 'mgmt-pane-ai-rag' },
  'mgmt-pane-ai-rag': { section: 'mgmt-sec-ai', pane: 'mgmt-pane-ai-rag' },
  'mgmt-pane-ai-chat': { section: 'mgmt-sec-ai', pane: 'mgmt-pane-ai-chat' },
  'mgmt-pane-ai-visual': { section: 'mgmt-sec-ai', pane: 'mgmt-pane-ai-visual' },
  'mgmt-pane-ai-index': { section: 'mgmt-sec-ai', pane: 'mgmt-pane-ai-index' },
};

/** "Intel Core Ultra 5 125H · 18 threads" (About → Technical details). */
export function processorWords(cpu) {
  const c = cpu || {};
  const name = c.model
    ? c.model
        .replace(/\(R\)|\(TM\)/g, '')
        .replace(/\s+/g, ' ')
        .trim()
    : t('hw.cpu_unknown', 'Not reported');
  return c.cores
    ? `${name} · ${t('hw.threads', '{n, plural, one {# thread} other {# threads}}', { n: c.cores })}`
    : name;
}

const POWER_MODES = {
  performance: ['hw.gov_performance', 'Full speed'],
  powersave: ['hw.gov_powersave', 'Power saving'],
  schedutil: ['hw.gov_adaptive', 'Adjusts to the load'],
  ondemand: ['hw.gov_adaptive', 'Adjusts to the load'],
  conservative: ['hw.gov_adaptive', 'Adjusts to the load'],
};
/** The processor's scaling governor in words ("powersave" → "Power saving"); an unknown one as it is. */
export function powerModeWord(governor) {
  const m = POWER_MODES[String(governor || '').toLowerCase()];
  return m ? t(m[0], m[1]) : String(governor || '');
}

/** One line for the graphics chip: its name and whether video is done in hardware. */
export function graphicsWords(gpu) {
  const g = gpu || {};
  const name = g.model || t('hw.no_gpu', 'No graphics chip found');
  const codecs = Array.isArray(g.codecs) ? g.codecs.filter(Boolean) : [];
  if (g.ready && codecs.length)
    return `${name} · ${t('hw.gpu_video_hw', 'video in hardware: {codecs}', { codecs: codecs.join(', ') })}`;
  return g.model ? `${name} · ${t('hw.gpu_video_sw', 'video in software')}` : name;
}

// "Load → Activity" and the other buttons that send a fact's old place to its new page (Hardware 3)
document.addEventListener('click', (e) => {
  const target = e.target instanceof Element ? e.target : null;
  const b = /** @type {HTMLElement|null} */ (target && target.closest('[data-goto-section]'));
  const open = /** @type {any} */ (window).openManagementWindow;
  if (!b || typeof open !== 'function') return;
  open(b.dataset.gotoSection, b.dataset.gotoPane || undefined);
});

let _lastMgmtHostKind = '';

export function updateManagementTelemetry(stats) {
  if (!stats) return;
  const overlay = document.getElementById('management-modal-overlay');
  const shut =
    overlay &&
    (!overlay.classList.contains('open') ||
      overlay.classList.contains('window-minimized') ||
      overlay.style.display === 'none');
  // the Hardware panel holds the Hardware page's sections: they follow the readings while it is open
  if (shut && !document.body.classList.contains('hwd-is-open')) return;
  const unraid = stats.unraid;
  // Hardware 3: the facts live on About, Storage and Kib; rows for the other kind of host stay hidden
  const hostKind = unraid && unraid.available ? 'unraid' : 'generic';
  if (_lastMgmtHostKind !== hostKind || (overlay && overlay.dataset.hostApplied !== hostKind)) {
    _lastMgmtHostKind = hostKind;
    if (overlay) overlay.dataset.hostApplied = hostKind;
    document.querySelectorAll('[data-host]').forEach((node) => {
      const el = /** @type {HTMLElement} */ (node);
      el.style.display = el.dataset.host === hostKind ? '' : 'none';
    });
  }
  const setText = (id, text) => {
    const el = document.getElementById(id);
    if (el && el.textContent !== text) el.textContent = text;
    return el;
  };

  if (hostKind === 'unraid') {
    const stateEl = setText('mgmt-unraid-state', unraid.state || '—');
    if (stateEl) stateEl.style.color = unraid.color?.startsWith('green') ? 'var(--ok2)' : 'var(--warn)';
    setText('mgmt-unraid-version', `Unraid ${unraid.version || ''}`.trim());
    const d = unraid.disks || {};
    setText(
      'mgmt-unraid-disks',
      t('mgx.disks', '{count, plural, one {# Disk} other {# Disks}} ({disabled} disabled, {invalid} invalid)', {
        count: d.total || 0,
        disabled: d.disabled || 0,
        invalid: d.invalid || 0,
      })
    );
    const parityEl = document.getElementById('mgmt-unraid-parity');
    if (parityEl) {
      const p = unraid.parity_check || {};
      if (p.active) {
        parityEl.textContent = t(
          'mgx.parity_active',
          'Active ({action} {pct}%) • {count, plural, one {# Error} other {# Errors}}',
          { action: p.action || t('mgx.sync', 'Sync'), pct: p.progress_pct || 0, count: p.errors || 0 }
        );
        parityEl.style.color = 'var(--accent-cyan,#33cdb8)';
      } else {
        parityEl.textContent = t(
          'mgx.parity_idle',
          'Completed / Idle • {count, plural, one {# Error} other {# Errors}}',
          { count: p.errors || 0 }
        );
        parityEl.style.color = 'var(--ok2)';
      }
    }
    const moverEl = document.getElementById('mgmt-unraid-mover');
    if (moverEl) {
      const m = unraid.mover || {};
      if (m.active) {
        moverEl.textContent = t('mgx.mover_active', 'Active ({count, plural, one {# file} other {# files}} left)', {
          count: m.remain_files || 0,
        });
        moverEl.style.color = 'var(--warn)';
      } else {
        moverEl.textContent = t('ui.idle', 'Idle');
        moverEl.style.color = 'var(--muted)';
      }
    }
  } else {
    setText('mgmt-generic-os', stats.os?.distro || stats.system?.os || stats.system?.distro || 'Linux');
    setText('mgmt-generic-engine', stats.storage?.engine || 'Btrfs / OpenZFS');
  }

  setText('mgmt-generic-cpu', processorWords(stats.cpu));
  if (stats.cpu?.governor) setText('mgmt-cpu-gov', powerModeWord(stats.cpu.governor));
  if (stats.motherboard) {
    setText('mgmt-board-name', `${stats.motherboard.vendor || ''} ${stats.motherboard.board || 'Standard PC'}`.trim());
    const bDate = stats.motherboard.bios_date ? ` (${stats.motherboard.bios_date})` : '';
    setText('mgmt-bios-ver', `${stats.motherboard.bios_version || '—'}${bDate}`);
  }
  if (stats.gpu) setText('mgmt-gpu-line', graphicsWords(stats.gpu));

  // NPU Neural Acceleration Engine
  if (stats.npu) {
    const npuContainer = document.getElementById('mgmt-npu-container');
    const npuBadge = document.getElementById('mgmt-npu-status-badge');
    const npuNameEl = document.getElementById('mgmt-npu-name');
    const npuDriverEl = document.getElementById('mgmt-npu-driver');
    const npuNodeEl = document.getElementById('mgmt-npu-node');
    const npuClockEl = document.getElementById('mgmt-npu-clock');
    const npuAccelEl = document.getElementById('mgmt-npu-accel');
    const npuFrameworksEl = document.getElementById('mgmt-npu-frameworks-list');

    if (npuContainer) {
      npuContainer.style.display = stats.npu.present ? 'block' : 'none';
    }
    if (npuBadge) {
      if (stats.npu.ready) {
        npuBadge.textContent = t('mgx.npu_active', 'NPU active');
        npuBadge.dataset.state = 'running';
      } else {
        npuBadge.textContent = t('mgx.npu_offline', 'NPU off');
        npuBadge.dataset.state = 'off';
      }
    }
    if (npuNameEl) npuNameEl.textContent = stats.npu.model || t('mgx.no_npu', 'No NPU detected');
    if (npuDriverEl)
      npuDriverEl.textContent = t('mgx.driver', 'Driver: {name}', { name: stats.npu.driver || t('mgx.none', 'none') });
    if (npuNodeEl) {
      npuNodeEl.textContent = stats.npu.render_node || t('mgx.no_node', 'No node');
      npuNodeEl.style.display = stats.npu.render_node ? 'inline-block' : 'none';
    }
    if (npuClockEl) {
      const maxF = stats.npu.max_freq_mhz || 0;
      npuClockEl.textContent = maxF > 0 ? `${maxF} MHz` : t('mgx.dynamic_clock', 'Dynamic clock');
    }
    if (npuAccelEl) npuAccelEl.textContent = stats.npu.acceleration || t('mgx.ai_ready', 'AI acceleration ready');
    if (npuFrameworksEl && Array.isArray(stats.npu.frameworks)) {
      if (stats.npu.frameworks.length > 0) {
        npuFrameworksEl.innerHTML = stats.npu.frameworks
          .map((f) => `<span class="gpu-codec-tag" translate="no">${escapeHtml(f)}</span>`)
          .join('');
      } else {
        npuFrameworksEl.innerHTML = `<span class="gpu-codec-tag mgx-muted-box">${t('mgx.cpu_fallback', 'CPU fallback')}</span>`;
      }
    }
  }

  // Update Docker pill in Hub and Left Sidebar
  if (stats.docker && Array.isArray(stats.docker)) {
    const runningCount = stats.docker.filter((c) => c.state === 'running').length;
    const dockPill = document.getElementById('mgmt-hub-docker-pill');
    if (dockPill) dockPill.textContent = t('dk.active', '{count} running', { count: runningCount });
    const sideDockBadge = document.getElementById('mgmt-sidebar-docker-badge');
    if (sideDockBadge) {
      sideDockBadge.textContent = t('dk.active', '{count} running', { count: runningCount });
      sideDockBadge.style.display = 'inline-block';
    }
  }

  // Update Storage pill in Hub and Left Sidebar
  if (stats.disks && Array.isArray(stats.disks)) {
    const storagePill = document.getElementById('mgmt-hub-storage-pill');
    if (storagePill)
      storagePill.textContent = t('mgx.drives', '{count, plural, one {# Drive} other {# Drives}}', {
        count: stats.disks.length,
      });
    // the sidebar's Storage mark is the drives that need a look (status-box.js markStorage, setcv-a)

    // Live update Disks Inventory table if currently rendered
    const diskTbody = document.getElementById('mgmt-disks-inventory-tbody');
    if (diskTbody) {
      const existingRows = diskTbody.querySelectorAll('tr[data-dev]');
      if (existingRows.length > 0) {
        stats.disks.forEach((d) => {
          const devName = d.dev || d.name;
          if (!devName) return;
          const row = diskTbody.querySelector(`tr[data-dev="${devName}"]`);
          if (row) {
            const isStandby = Boolean(d.standby || d.health === 'standby');
            const thermal = getThermalLevel(d.temp, isStandby, isNvmeDrive(d));
            const healthStr = isStandby ? 'STANDBY' : d.health ? String(d.health).toUpperCase() : 'OK';

            const healthTag = row.querySelector('.bay-health-tag');
            if (healthTag) {
              healthTag.className = `bay-health-tag ${thermal.cls}`;
              healthTag.textContent = healthStr;
            }
            const tempPill = row.querySelector('.bay-temp-pill');
            if (tempPill) {
              tempPill.style.color = thermal.color;
              tempPill.style.borderColor = thermal.color;
              tempPill.textContent = thermal.text;
            }
            const sizeTd = row.children[3];
            if (sizeTd && (d.size_formatted || d.size)) {
              sizeTd.textContent = d.size_formatted || d.size;
            }
          }
        });
      }
    }
  }

  // Update Network pill in Hub and Left Sidebar
  if (stats.net || stats.ip || stats.network) {
    let ifaceLabel = 'Online';
    if (stats.network?.interfaces && Array.isArray(stats.network.interfaces)) {
      const activePhys = stats.network.interfaces.filter((i) => {
        const isUp = i.operstate === 'up' || i.carrier === 1;
        const isVirtual = /^(lo|docker\d*|veth|br-|virbr|tailscale|wg\d*)/i.test(i.iface || i.name || '');
        return isUp && !isVirtual;
      });
      if (activePhys.length > 0) {
        ifaceLabel = `${activePhys.length} Active`;
      } else if (stats.net?.iface) {
        ifaceLabel = stats.net.iface.toUpperCase();
      }
    } else if (stats.net?.iface) {
      ifaceLabel = stats.net.iface.toUpperCase();
    }

    const netPill = document.getElementById('mgmt-hub-net-pill');
    if (netPill) netPill.textContent = ifaceLabel; // the sidebar has no mark for it (setcv-a: no jargon)
  }

  // Update Virtual Machines pill in Hub and Left Sidebar
  if (stats.vms && Array.isArray(stats.vms)) {
    const runningCount = stats.vms.filter((v) => v.state === 'running').length;
    const vmsPill = document.getElementById('mgmt-hub-vms-pill');
    if (vmsPill) vmsPill.textContent = t('mgx.running', '{count} Running', { count: runningCount });
    const sideVmsBadge = document.getElementById('mgmt-sidebar-vms-badge');
    if (sideVmsBadge) {
      sideVmsBadge.textContent = t('mgx.vms', '{count, plural, one {# VM} other {# VMs}}', { count: stats.vms.length });
      sideVmsBadge.style.display = stats.vms.length > 0 ? 'inline-block' : 'none';
    }
  }

  // Update UPS pill, sidebar badge, and telemetry if active
  if (stats.ups) {
    renderUpsTelemetry(stats.ups);
  }

  if (stats.fan_control && stats.fan_control.profile) {
    const prof = stats.fan_control.profile.toLowerCase();
    // a mode the Fans tab set (Full, or a speed by hand) highlights nothing here (Hardware 6)
    if (prof !== _activeProfile) {
      _activeProfile = prof;
      document.querySelectorAll('.profile-btn').forEach((b) => {
        const isAct = b.dataset.profile === prof;
        b.classList.toggle('active', isAct);
        b.setAttribute('aria-checked', isAct ? 'true' : 'false');
      });
    }
    const currentPill = document.getElementById('unraid-profile-current-pill');
    if (currentPill) {
      currentPill.textContent = t('hw.mode_now', 'Now: {mode}', { mode: modeName(prof, stats.fan_control.manual_pct) });
      currentPill.style.color = prof === 'auto' ? 'var(--ok2)' : 'var(--c-muted)';
    }
  }

  renderCoolingStatus(stats); // the Hardware page's "Now" list (Hardware 2, the status sentence)
  // Overview first, then a tab for each kind of hardware found (owner, 30 Nov). One rule decides
  // both: a tab that is shown never opens onto a section hidden as absent (AGENTS.md §1.1).
  import('./hw-overview.js')
    .then((m) => {
      const has = m.hardwarePresent(stats);
      document.getElementById('mgmt-pane-hardware-led')?.classList.toggle('hw-absent', !has.led);
      document.getElementById('mgmt-pane-hardware-lcd')?.classList.toggle('hw-absent', !has.lcd);
      const inApp = frontScreenHere(stats);
      showHardwareTabs(inApp ? { ...has, lcd: false, led: false, copy: false } : has);
      syncFrontEntry(has, document, inApp); // Hardware & power › Front panel, where the machine has one (setcv-e)
      for (const id of ['lcd', 'led', 'copy']) {
        // still found by Settings search, which opens them in the app
        const tab = document.getElementById(`mgmt-tab-hw-${id}`);
        if (tab) tab.toggleAttribute('data-in-app', inApp && has[id]);
      }
      m.renderHardwareOverview(
        stats,
        { processor: processorWords(stats.cpu), graphics: stats.gpu ? graphicsWords(stats.gpu) : '' },
        has
      );
    })
    .catch(() => {});
  showSystemFans(stats);
}

/**
 * What the Hardware page draws when it opens: the fan, light and copy controls in their sections, the
 * night card, the On/Off rows and the live status. The Hardware panel (hardware-drawer.js) runs it too.
 */
export function prepareHardwarePage() {
  restoreHardwareTabsToManagement();
  import('./quiet-night-card.js').then((m) => m.renderQuietNightCard()).catch(() => {}); // hardware extra
  import('./front-panel.js')
    .then((m) => {
      m.renderHardwarePower(); // On/Off in the Lights and Front screen sections, for the Hardware panel
      m.renderFrontPanel(); // and on top of the page (owner, 30 Nov)
    })
    .catch(() => {});
  if (state.lastStats || state.latestStats) updateManagementTelemetry(state.lastStats || state.latestStats);
  // The front screen's preview copies the dashboard's screen. The settings code that builds it loads
  // only at the desktop (NPERF-5), so on a phone the Hardware panel showed an empty box.
  try {
    const first = !document.querySelector('#mini-preview-inner .cards');
    applyDashboardLayout();
    fitMiniPreviewScale();
    syncMiniPreviewTelemetry();
    if (first) fetchDashboardLayout().catch(() => {}); // the saved arrangement, not the default
  } catch (err) {
    console.warn('[Kiboto] screen preview', err);
  }
  // Card copies in the Hardware panel: its page never opens there, so the history never loaded
  fetchAndRenderCopyHistory();
}

/** A machine with a front screen Kiboto drives: its screen, light and copy button are set in the
 *  Front screen app (front-screen-app.js, owner 13 Dec), so the Hardware page links there. */
export function frontScreenHere(stats = state.latestStats) {
  return Boolean(stats?.peripherals?.fb_active || stats?.hardware?.has_lcd);
}

/** A Hardware page section (or an old address of one) that lives in the Front screen app. */
export const FRONT_SCREEN_PANE = /hardware-(led|lcd|copy)|mgmt-pane-copy/;
export { isSettingsDirty, markSettingsClean, discardSettingsChanges };

/** The Hardware page's tabs for the hardware this machine has. A section opened straight from a link
 *  stays open: its tab is only not offered in the bar. */
export function showHardwareTabs(has, doc = document) {
  for (const [id, on] of Object.entries(has)) {
    const tab = /** @type {HTMLElement | null} */ (doc.getElementById(`mgmt-tab-hw-${id}`));
    if (tab) tab.hidden = !on;
  }
}

/** Fans the system drives (a kernel thermal governor, as on the Zettlab D4): readings only. */
export function showSystemFans(stats) {
  const fans = Array.isArray(stats?.fans) ? stats.fans : [];
  const system = stats?.fan_control?.driver_mode === 'none' && fans.some((rpm) => rpm > 0);
  const note = document.getElementById('hw-fans-system-note');
  if (note) note.hidden = !system;
  for (const sel of ['#mgmt-pane-unraid .profile-switcher-row', '#quiet-night-card', '#mgmt-pane-hardware-fans-slot']) {
    const el = document.querySelector(sel);
    if (el) el.inert = system;
  }
}

/** The Host tab's cooling mode: shown at once, saved, and put back to the real mode if refused. */
export async function chooseHostMode(p, btn, profileBtns) {
  _activeProfile = p;
  profileBtns.forEach((b) => {
    const isAct = b === btn;
    b.classList.toggle('active', isAct);
    b.setAttribute('aria-checked', isAct ? 'true' : 'false');
  });
  const pill = document.getElementById('unraid-profile-current-pill');
  if (pill) pill.textContent = t('hw.mode_now', 'Now: {mode}', { mode: modeName(p) });
  try {
    await api.post('/api/system/profile', { profile: p });
    showToast(t('toast.system_profile_switched', 'Cooling: {profile}.', { profile: modeName(p) }), 'success');
  } catch (err) {
    _activeProfile = null; // the next live reading puts back the mode the fans really have
    showToast(
      t('toast.failed_to_switch_profile', 'The cooling mode was not changed: {error}', { error: err.message }),
      'error'
    );
  }
}

/** The panes a tab shows: its data-tab-panes (Appearance's Look and Desktop hold several, APP-C), or its target. */
export function tabPanes(tab) {
  const list = tab?.dataset?.tabPanes;
  return list ? list.split(/\s+/).filter(Boolean) : [tab?.dataset?.tabTarget].filter(Boolean);
}

/** The tab of a card that shows paneId, so a link to any pane of Look or Desktop opens its tab. */
export function tabForPane(card, paneId) {
  return [...card.querySelectorAll('.mgmt-inner-tab')].find((t) => tabPanes(t).includes(paneId)) || null;
}

/** Shows the panes of one tab and hides the card's others. */
export function showPanes(card, panes) {
  card.querySelectorAll('.mgmt-tab-pane').forEach((p) => {
    const isMatch = panes.includes(p.id) || (p.id === 'mgmt-pane-docker' && panes.includes('mgmt-pane-docker-catalog'));
    p.style.display = isMatch
      ? p.id === 'mgmt-pane-ai-chat' || p.id === 'mgmt-pane-ai-rag'
        ? 'flex'
        : 'block'
      : 'none';
    if (isMatch) snapshotPane(/** @type {HTMLElement} */ (p), { overwrite: false });
  });
}

/**
 * The sidebar's "Find a setting" field (and the phone Overview's, setcv-b): its code and index load on first focus; Ctrl/Cmd+K (as its
 * hint says, setcv-a) or Ctrl/Cmd+F anywhere in the window puts the focus in it. Outside the window
 * Ctrl/Cmd+K stays Start's search.
 * @param {HTMLElement} win
 */
/**
 * Detects Apple platforms via userAgentData, platform, and userAgent for shortcut hints.
 * @param {any} [nav]
 */
export function isMacPlatform(nav = typeof navigator !== 'undefined' ? navigator : null) {
  const plat = /** @type {any} */ (nav)?.userAgentData?.platform || nav?.platform || '';
  if (/Mac|iPhone|iPad|iPod/i.test(plat)) return true;
  return /Macintosh|Mac OS X|iPhone|iPad|iPod/i.test(nav?.userAgent || '');
}

/**
 * Platform-aware keyboard shortcut label shown inside Find a setting.
 * @param {any} [nav]
 */
export function searchShortcutLabel(nav = typeof navigator !== 'undefined' ? navigator : null) {
  return isMacPlatform(nav) ? '⌘K' : `${t('kbkeys.ctrl', 'Ctrl')} K`;
}

export function wireSettingsSearch(win) {
  const input = /** @type {HTMLInputElement | null} */ (win.querySelector('#mgmt-search-input'));
  if (!input || input.dataset.ssetWired) return;
  // the sidebar's field, and the phone Overview's (setcv-b): each drops its results under itself
  for (const field of [input, win.querySelector('#mgmt-phone-search')]) {
    if (!field) continue;
    /** @type {HTMLElement} */ (field).dataset.ssetWired = '1';
    const load = () =>
      import('./settings-search/settings-search.js').then((m) => {
        const search = m.mountWindowSearch(/** @type {HTMLInputElement} */ (field));
        // The initial import may finish after the user typed and tabbed away.
        if (field !== field.ownerDocument.activeElement) search?.hide();
      });
    field.addEventListener('focus', () => load().catch((err) => console.error('Search settings did not load:', err)), {
      once: true,
    });
    const wrap = field.closest?.('.mgmt-phone-search');
    if (wrap && !(/** @type {HTMLElement} */ (wrap).dataset.ssetClickWired)) {
      /** @type {HTMLElement} */ (wrap).dataset.ssetClickWired = '1';
      wrap.addEventListener('click', (ev) => {
        if (ev.target !== field) /** @type {HTMLInputElement} */ (field).focus();
      });
    }
  }
  const kbd = win.querySelector('#mgmt-search-kbd');
  if (kbd) kbd.textContent = searchShortcutLabel();
  win.addEventListener('keydown', (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey || !['f', 'k'].includes(e.key.toLowerCase())) return;
    const phone = document.body.classList.contains('phone-shell') && win.querySelector('#mgmt-phone-search');
    // The sidebar is hidden on phones. Open the Overview through its normal unsaved-changes guard.
    if (phone && !win.classList.contains('is-hub')) {
      if (toOverview(true)) e.preventDefault();
      return;
    }
    e.preventDefault();
    const field = phone || input;
    field.focus();
    field.select();
  });
}

/** Shared folders' two buttons that open a tool over the window: Bring your files over and every
 *  link shared from this NAS (SET-01). Their pages hydrate on first open (setcv-f). */
export function wireSharesButtons(doc = document) {
  const moveInBtn = doc.getElementById('btn-move-in');
  if (moveInBtn && !moveInBtn.dataset.wired) {
    moveInBtn.dataset.wired = '1';
    moveInBtn.addEventListener('click', () => {
      import('./move-in.js').then((m) => m.openMoveIn()).catch(() => {});
    });
  }
  const sharedLinksBtn = doc.getElementById('btn-show-shared-links');
  if (sharedLinksBtn && !sharedLinksBtn.dataset.wired) {
    sharedLinksBtn.dataset.wired = '1';
    sharedLinksBtn.addEventListener('click', () =>
      import('./shared-links.js').then((m) => m.openSharedLinks({ everyone: true }))
    );
  }
}

export function initManagement() {
  window.__updateManagementTelemetry = updateManagementTelemetry;
  // the Kib window loads on first use (AI decision 1)
  /** @type {any} */ (window).openKibWindow = (pane, opts) =>
    import('./kib-window.js').then((m) => m.openKibWindow(pane, opts));
  if (
    state.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    (document.body && document.body.classList.contains('lcd-direct'))
  ) {
    return;
  }

  const overlay = document.getElementById('management-modal-overlay');
  const win = document.getElementById('management-window');
  const header = document.getElementById('management-window-header');
  // on a phone the tab strip and a few wide tables scroll sideways: they say so at the edge
  watchSideScrollIn(win);
  watchTableCardsIn(win); // and on a phone the wide tables are cards (U7)
  attachMobileCardTables(win, 'table.kb-datatable, .dgs-body table, .diag-table, .users-table-wrap > table');
  // on a phone, Back from a page opened from the Overview's list goes back to the list (setui-c)
  if (win) /** @type {any} */ (win).pageBack = () => settingsBack();
  const hubView = document.getElementById('management-hub-view');
  const detailContainer = document.getElementById('management-detail-container');
  const backBtn = document.getElementById('management-back-btn');
  const titleText = document.getElementById('management-header-title-text');
  const headerNav = document.getElementById('management-header-nav');
  const desktopIcon = document.getElementById('management-desktop-icon');
  const secBadge = document.getElementById('mgmt-hub-sec-badge');

  if (!overlay || !win) return;

  // Make Management window draggable by its header
  if (header) {
    makeDraggable(win, header, 'management');
  }

  win.addEventListener(
    'pointerdown',
    () => {
      bringToFront(win);
      saveOpenWindowsState();
    },
    { capture: true }
  );

  win.addEventListener('mousedown', () => {
    bringToFront(win);
    saveOpenWindowsState();
  });

  // Minimize button
  const minBtn = document.getElementById('management-min');
  if (minBtn) {
    const handleMin = (e) => {
      if (e && e.type === 'touchend') {
        e.preventDefault();
        e.stopPropagation();
      }
      DockManager.minimize('management');
      clearAddress();
    };
    minBtn.addEventListener('click', handleMin);
    minBtn.addEventListener('touchend', handleMin);
  }

  // Maximize button (unified snap/maximize geometry, never resets to translate(-50%, -50%))
  const maxBtn = document.getElementById('management-max');
  let _lastMgmtTouchTs = 0;
  if (maxBtn) {
    const handleMax = (e) => {
      if (e) {
        if (e.type === 'click' && Date.now() - _lastMgmtTouchTs < 450) {
          e.preventDefault();
          e.stopPropagation();
          return;
        }
        if (e.type === 'touchend') {
          _lastMgmtTouchTs = Date.now();
        }
        e.preventDefault();
        e.stopPropagation();
      }
      toggleWindowMaximize(win, 'management');
    };
    maxBtn.addEventListener('click', handleMax);
    maxBtn.addEventListener('touchend', handleMax);
  }

  // Close button
  const closeBtn = document.getElementById('management-close');
  if (closeBtn) {
    const doClose = () => {
      beginSettingsNavigation();
      markSettingsClean();
      overlay.classList.remove('open');
      overlay.style.setProperty('display', 'none', 'important');
      win.classList.remove('window-focus-pulse');
      win.classList.add('window-minimized');
      if (_unbindMgmtTrap) {
        _unbindMgmtTrap();
        _unbindMgmtTrap = null;
      }
      DockManager.unregister('management');
      clearAddress(); // a reload does not open Settings again (setui-a)
    };
    const handleClose = (e) => {
      if (e && e.type === 'touchend') {
        e.preventDefault();
        e.stopPropagation();
      }
      guardDirtyNavigation(doClose);
    };
    closeBtn.addEventListener('click', handleClose);
    closeBtn.addEventListener('touchend', handleClose);
  }

  function showHub(remember = true) {
    beginSettingsNavigation();
    // the Overview is the server's status: someone who may not read it starts on their first entry,
    // not on a box that says "no permission" (kidview)
    const home = homeEntry();
    if (home) {
      showSection(home.dataset.mgmtTarget, home.dataset.mgmtPane || null, null, remember);
      return;
    }
    KibotoEventBus.emit('mgmt:page-shown'); // a search typed before gives way to the page (OS10-UI-13)
    renderStatusSummary(); // UX-1: what needs attention comes first
    if (hubView) hubView.style.display = 'grid';
    if (detailContainer) detailContainer.style.display = 'none';
    if (headerNav) headerNav.style.display = 'none';
    if (backBtn) backBtn.style.display = 'none';
    if (titleText) titleText.textContent = t('mgmt.title', 'Settings');
    titleIconOf('');
    document.querySelectorAll('.mgmt-category-tab').forEach((t) => t.classList.remove('active'));
    document.querySelectorAll('.mgmt-sidebar-item').forEach((b) => {
      b.classList.toggle('active', b.dataset.mgmtTarget === 'management-hub-view');
    });
    markCurrent(document.querySelectorAll('.mgmt-sidebar-item'), (b) => b.dataset.mgmtTarget === 'management-hub-view');
    // the window's title, the groups folded and #/settings/overview in the address bar (setui-a)
    syncSettingsNav(document.querySelector('.mgmt-sidebar-item[data-mgmt-target="management-hub-view"]'));
    document.querySelectorAll('.mgmt-detail-card').forEach((c) => (c.style.display = 'none'));
    if (detailContainer) {
      detailContainer.classList.remove('ai-active');
    }
    const contentPane = document.getElementById('mgmt-content-pane');
    if (contentPane) {
      contentPane.classList.remove('ai-active');
      contentPane.classList.remove('has-subnav');
    }
    if (remember) saveOpenWindowsState();
  }

  /** A page whose part still loads: its place and its sidebar entry show, not the Overview, so a
   *  reload that had it open does not jump to the Overview and back (budgetmv: this did an early
   *  style in index.html before). showSection draws the page once its part is in. */
  function showPagePlace(targetId, paneId) {
    if (hubView) hubView.style.display = 'none';
    if (detailContainer) detailContainer.style.display = 'block';
    if (headerNav) headerNav.style.display = 'flex';
    if (backBtn) backBtn.style.display = 'inline-flex';
    document.querySelectorAll('.mgmt-detail-card').forEach((c) => {
      if (c.id !== targetId) c.style.display = 'none';
    });
    highlightEntry(targetId, paneId);
  }

  function triggerSubTabLoad(paneId, subTabId = null) {
    if (loadMovedPage(paneId)) return; // a page whose cards moved into its group (setui-b)
    if (paneId === 'mgmt-pane-widgets') {
      if (typeof syncWidgetSettingsUI === 'function') syncWidgetSettingsUI();
    } else if (paneId === 'mgmt-pane-dock') {
      if (typeof window.initDockSettingsControls === 'function') {
        window.initDockSettingsControls();
      }
      // the person's own Start layout (start-button.js); the pins per role are in People (setui-b)
      KibotoEventBus.emit('settings:start-defaults', document.getElementById('mgmt-pane-dock'));
    } else if (paneId === 'mgmt-pane-screensaver') {
      if (typeof window.initScreensaverSettingsControls === 'function') {
        window.initScreensaverSettingsControls();
      }
    } else if (paneId === 'mgmt-pane-theme') {
      if (typeof syncDesktopThemeUI === 'function') syncDesktopThemeUI();
    } else if (paneId === 'mgmt-pane-language') {
      const select = /** @type {HTMLSelectElement} */ (document.getElementById('mgmt-lang-select'));
      if (select && typeof getLanguage === 'function') {
        select.value = getLanguage();
      }
      if (typeof window.initTimezoneControls === 'function') {
        window.initTimezoneControls();
      }
    } else if (paneId === 'mgmt-pane-metrics') {
      import('./right-now.js').then((m) => m.installRightNow()).catch(() => {}); // SET-27 Activity 3
      // the chart's code loads when its page opens: it came with Settings, in the first seconds
      // after sign-in, and took the page over its download budget
      setTimeout(() => import('./metrics-chart.js').then((m) => m.showMetricsPage()), 50);
    } else if (paneId === 'mgmt-pane-events') {
      if (state.latestStats?.events) {
        import('./events.js').then((m) => m.renderEventLog(state.latestStats.events)).catch(() => {});
      }
    } else if (paneId === 'mgmt-pane-copy') {
      fetchAndRenderCopyHistory();
    } else if (paneId === 'mgmt-pane-network' || paneId === 'mgmt-pane-network-physical') {
      loadNetworkPage();
    } else if (paneId === 'mgmt-pane-network-wireguard') {
      // COMP-01: the guided "Use from anywhere" card above the Tailscale details
      import('./remote-access.js')
        .then((m) => m.installRemoteAccess(document.getElementById('remote-access-mount')))
        .catch(() => {});
      import('./ddns-card.js').then((m) => m.renderDdnsCard()).catch(() => {}); // Dynamic DNS (audit A8)
      import('./tls-card.js').then((m) => m.renderTlsCard()).catch(() => {}); // built-in HTTPS, trusting this NAS
      import('./https-card.js').then((m) => m.renderHttpsCard()).catch(() => {}); // HTTPS at home (audit A9)
      import('./boxes-manage.js').then((m) => m.renderBoxesManageCard()).catch(() => {}); // several boxes (ADR 0030)
      import('./friends-kiboto.js').then((m) => m.renderFriendsCard()).catch(() => {}); // Friends' Kiboto (ADR 0028)
      fetchAndRenderTailscaleDetails();
    } else if (paneId === 'mgmt-pane-unraid') {
      if (state.lastStats) updateManagementTelemetry(state.lastStats);
    } else if (paneId === 'mgmt-pane-hardware-overview') {
      import('./management/host-integration.js')
        .then((m) => m.loadHostIntegration())
        .catch((err) => console.warn('[Kiboto] host integration', err));
    } else if (paneId === 'mgmt-pane-hardware-lcd') {
      if (typeof restoreHardwareTabsToManagement === 'function') restoreHardwareTabsToManagement();
      import('./lcd-splash-card.js').then((m) => m.renderLcdSplashCard()).catch(() => {}); // start-up animation
      setTimeout(() => {
        fitMiniPreviewScale();
        syncMiniPreviewTelemetry();
      }, 50);
    } else if (paneId === 'mgmt-pane-hardware-fans') {
      if (typeof restoreHardwareTabsToManagement === 'function') restoreHardwareTabsToManagement();
      import('./management/hw-helper.js').then((m) => m.loadHwHelperCard()).catch(() => {}); // SEC-24
    } else if (paneId === 'mgmt-pane-hardware-led') {
      if (typeof restoreHardwareTabsToManagement === 'function') restoreHardwareTabsToManagement();
    } else if (paneId === 'mgmt-pane-hardware-copy') {
      if (typeof restoreHardwareTabsToManagement === 'function') restoreHardwareTabsToManagement();
    } else if (paneId === 'mgmt-pane-chassis-twin') {
      import('./storage-summary.js').then((m) => m.renderStorageSummary()).catch(() => {}); // SET-22 Storage 3
      const mount = document.getElementById('mgmt-chassis-twin-mount');
      if (mount) fetchAndRenderChassisTwin(mount);
      triggerSubTabLoad('mgmt-pane-storage-topo'); // the pools are on the same page (setui-b)
    } else if (paneId === 'mgmt-pane-storage-topo') {
      const mount = document.getElementById('mgmt-storage-topo-mount');
      if (mount) fetchAndRenderStorageTopology(mount);
    } else if (paneId === 'mgmt-pane-storage-shares') {
      const mount = document.getElementById('mgmt-storage-shares-mount');
      if (mount) fetchAndRenderNetworkShares(mount);
      const ef = document.getElementById('encrypted-folders-mount');
      if (ef) import('./encrypted-folders.js').then((m) => m.renderEncryptedFolders(ef)); // FEAT-13
      import('./management/iscsi-card.js').then((m) => m.renderIscsiCard()).catch(() => {}); // a way to connect (setui-b)
      const ds = document.getElementById('desktop-sync-mount'); // Syncthing (mkt-k)
      if (ds) import('./desktop-sync.js').then((m) => m.renderDesktopSync(ds)).catch(() => {});
    } else if (paneId === 'mgmt-pane-storage-remotes') {
      const mount = document.getElementById('mgmt-storage-remotes-mount');
      if (mount) fetchAndRenderRemoteStorage(mount);
    } else if (paneId === 'mgmt-pane-backups') {
      // replication sits in Backup -> More where this NAS can replicate (SET-22 Storage 3)
      import('./management/network.js')
        .then((n) => n.revealReplicationTab())
        .then((shown) => {
          if (shown) fetchAndRenderReplication();
        })
        .catch(() => {});
      // phone backup sits with the other backups (UX-26)
      import('./phone-backup.js')
        .then((p) => p.installPhoneBackup(document.getElementById('phone-backup-mount')))
        .catch(() => {});
      loadBackupExtras();
      loadBackupPane(); // what is folded loads when it is opened (SET-21, B13)
      import('./kept-copies.js').then((m) => m.renderKeptCopies()).catch(() => {}); // earlier versions (setui-b)
    } else if (paneId === 'mgmt-pane-security') {
      loadSecurityPane(); // an administrator's set-up only for administrators (SET-03)
      import('./firewall-card.js').then((m) => m.renderFirewallCard()).catch(() => {}); // firewall (audit A13)
    } else if (paneId === 'mgmt-pane-connections') {
      loadConnectionsPane();
    } else if (paneId === 'mgmt-pane-account') {
      loadAccountPane();
    } else if (paneId === 'mgmt-pane-users') {
      import('./users.js').then((m) => m.loadUsersPane(subTabId || 'users-pane-list'));
    } else if (paneId === 'mgmt-pane-about') {
      loadAboutPane();
      fetchAndRenderSystemAbout();
      import('./update-mark.js').then((m) => m.refreshUpdateMark()).catch(() => {}); // the daily check's switch
    } else if (paneId === 'mgmt-pane-hardware-ups') {
      if (typeof fetchAndRenderUpsTelemetry === 'function') fetchAndRenderUpsTelemetry();
    } else if (
      paneId === 'mgmt-pane-ai-rag' ||
      paneId === 'mgmt-pane-ai-chat' ||
      paneId === 'mgmt-pane-ai-visual' ||
      paneId === 'mgmt-pane-ai-index'
    ) {
      if (kibPaneFor(paneId) !== paneId) {
        // Configuration is for people who manage Kib (SET-04)
        const target =
          paneId === 'mgmt-pane-ai-rag' || paneId === 'mgmt-pane-ai-visual' ? 'mgmt-pane-ai-rag' : 'mgmt-pane-ai-chat';
        /** @type {any} */ (window).openKibWindow(target);
        return;
      }
      fetchAndRenderAiStatus();
      loadKibExtras(paneId);
      if (paneId === 'mgmt-pane-ai-rag' || paneId === 'mgmt-pane-ai-visual') {
        const q = _getActiveAiSearchQuery();
        if (q) {
          runAiVisualSearch(q);
        } else {
          _renderAiRagInitialEmptyState();
        }
      } else if (paneId === 'mgmt-pane-ai-chat') {
        const chatInput = document.getElementById('ai-chat-input');
        if (chatInput) setTimeout(() => chatInput.focus(), 50);
      }
    }
  }

  function openVmSettingsPage() {
    import('./vm-manager.js').then((m) => m.openVmManagerSettings());
  }

  /**
   * Kib's and the Virtual Machines' settings left Settings for the apps (setui-b): an old link to
   * either page opens the app's own settings (Ask and Search stay the Kib window's tabs).
   * @returns {boolean} true when the link went to an app
   */
  function openInApp(section, pane) {
    if (NOTIF_PANES[pane || '']) {
      // the alerts' settings are the Notification Center's own (notifcv-a): For me, or the household's
      import('./notif-center/settings.js').then((m) => m.openNotifSettings(NOTIF_PANES[pane || ''])).catch(() => {});
      return true;
    }
    if (section === 'mgmt-sec-hardware' && FRONT_SCREEN_PANE.test(pane || '') && frontScreenHere()) {
      import('./front-screen-app.js').then((m) => m.openFrontScreenApp({ pane }));
      return true;
    }
    if (section === 'mgmt-sec-vms') {
      openVmSettingsPage();
      return true;
    }
    if (section !== 'mgmt-sec-ai') return false;
    const ask = /^mgmt-pane-ai-(chat|rag|visual)$/.test(pane || '') ? pane : 'settings'; // a setting found by search too
    /** @type {any} */ (window).openKibWindow?.(ask);
    return true;
  }

  function showSection(targetId, specificPane = null, subTabId = null, remember = true) {
    const isCurrent = beginSettingsNavigation();
    if (CALENDAR_IDS.has(targetId) || CALENDAR_IDS.has(specificPane || '')) {
      // Calendar is an app of its own (D2): an old link to its Settings page opens the app
      KibotoEventBus.emit('app:open', { id: 'calendar' });
      return false;
    }
    const asked = settingsTarget(targetId); // an address, #/settings/<group>/<page>, or the Overview (setui-a)
    if (asked?.hub) {
      showHub(remember);
      return true;
    }
    if (asked) [targetId, specificPane] = [asked.section, asked.pane];
    KibotoEventBus.emit('mgmt:page-shown');
    let desiredSubPane = specificPane;
    if (desiredSubPane === 'mgmt-pane-system') desiredSubPane = 'mgmt-pane-backups';
    if (!desiredSubPane && SUBPANE_MAP[targetId]) {
      desiredSubPane = SUBPANE_MAP[targetId].pane;
      targetId = SUBPANE_MAP[targetId].section;
    } else if (SUBPANE_MAP[targetId] && SUBPANE_MAP[desiredSubPane || '']?.section !== targetId) {
      targetId = SUBPANE_MAP[targetId].section; // an old name, unless the page asked lives in it (System's own pages)
    }
    if (openInApp(targetId, desiredSubPane)) return false;
    if (isLazyManagementSection(targetId) && !isManagementSectionReady(targetId)) {
      if (!mayNotOpen(targetId, desiredSubPane)) showPagePlace(targetId, desiredSubPane);
      const placeholder = document.getElementById(targetId);
      if (placeholder) {
        placeholder.style.display = 'block';
        placeholder.innerHTML = `<div class="kb-section-loading" role="status" aria-busy="true"><span class="kb-skeleton kb-skeleton-row"></span><span class="kb-skeleton kb-skeleton-row"></span><span class="kb-skeleton kb-skeleton-row"></span></div>`;
      }
      // A restored page may finish loading after the desktop is ready. Its redraw
      // must not replace the window layout most recently chosen in another tab.
      const saveWhenReady = remember && DockManager.windowSession?.phase !== 'HYDRATING';
      ensureManagementSection(targetId)
        .then(() => {
          if (!isCurrent()) return;
          // Settings closed while the page loaded: drawing it now would put its address back in
          // the address bar, and a reload would open Settings again
          if (overlay && !overlay.classList.contains('open')) return;
          showSection(targetId, desiredSubPane, subTabId, saveWhenReady);
        })
        .catch(() => {
          if (!isCurrent()) return;
          const el = document.getElementById(targetId);
          if (!el) return;
          el.innerHTML = `<div class="empty-state-box"><p>${escapeHtml(t('mgmt.section_load_failed', 'This settings page could not be loaded.'))}</p><button type="button" class="btn-pill-toggle is-primary" data-retry-section="${escapeHtml(targetId)}">${escapeHtml(t('net.retry_now', 'Retry now'))}</button></div>`;
          el.querySelector('[data-retry-section]')?.addEventListener('click', () =>
            showSection(targetId, desiredSubPane, subTabId)
          );
        });
      return true;
    }
    const named = desiredSubPane ? document.getElementById(desiredSubPane) : null;
    const scrollTo = named && !named.classList.contains('mgmt-tab-pane') ? named : null; // a section of a one-page pane (SET-24)
    const askedPart = desiredSubPane; // a part with an entry of its own is that entry's page (setcv-b, SettingsMap)
    if (scrollTo) desiredSubPane = scrollTo.closest('.mgmt-tab-pane')?.id || desiredSubPane;
    const home = (scrollTo || named)?.closest('.mgmt-detail-card');
    if (home && home.id !== targetId) targetId = home.id; // a pane that moved to its own page
    if (targetId === 'mgmt-sec-docker' && typeof window.openContainersManager === 'function') {
      // Apps live in one place, App Center (UX-4): Settings' App Center routes open its own Settings
      window.openContainersManager({ view: desiredSubPane === 'mgmt-pane-docker-catalog' ? 'catalog' : 'settings' });
      return false; // nothing changed here: the caller leaves Settings as it was
    }
    if (targetId === 'mgmt-sec-ai' && (KIB_WINDOW_PANES.has(desiredSubPane || '') || !mayManageKib())) {
      // Ask and Search live in the Kib window (AI decision 1); someone who may not change Kib's
      // settings gets the window too, instead of a page that is not theirs
      /** @type {any} */ (window).openKibWindow(
        KIB_WINDOW_PANES.has(desiredSubPane || '') ? desiredSubPane : 'mgmt-pane-ai-chat'
      );
      return false;
    }
    if (mayNotOpen(targetId, desiredSubPane)) {
      // this person's rights hide the page; a link, an alert or the page remembered from before
      // a reload opened it all the same (SET-12)
      showHub(remember);
      return true;
    }
    if (desiredSubPane === 'mgmt-pane-ai-visual') desiredSubPane = 'mgmt-pane-ai-rag';

    if (hubView) hubView.style.display = 'none';
    const isAi = targetId === 'mgmt-sec-ai';
    if (detailContainer) {
      detailContainer.style.display = isAi ? 'flex' : 'block';
      detailContainer.style.flexDirection = isAi ? 'column' : '';
      detailContainer.style.height = isAi ? '100%' : '';
      detailContainer.classList.toggle('ai-active', isAi);
    }
    const contentPane = document.getElementById('mgmt-content-pane');
    if (contentPane) {
      contentPane.classList.toggle('ai-active', isAi);
      const activeCard = document.getElementById(targetId);
      const subnav = /** @type {HTMLElement | null} */ (activeCard?.querySelector('.mgmt-sticky-subnav') || null);
      const subnavHidden =
        !subnav ||
        subnav.hidden ||
        targetId === 'mgmt-sec-wallpaper' ||
        (targetId === 'mgmt-sec-hardware' &&
          (!desiredSubPane ||
            desiredSubPane === 'mgmt-pane-hardware-overview' ||
            desiredSubPane === 'mgmt-pane-unraid'));
      const hasSubnav = !subnavHidden;
      contentPane.classList.toggle('has-subnav', hasSubnav);
      watchSubnavScroll(contentPane);
    }
    if (headerNav) headerNav.style.display = 'flex';
    if (backBtn) backBtn.style.display = 'inline-flex';

    document.querySelectorAll('.mgmt-detail-card').forEach((c) => {
      if (c.id === targetId) {
        c.style.display = c.id === 'mgmt-sec-ai' ? 'flex' : 'block';
        if (c.id === 'mgmt-sec-ai') {
          c.style.flexDirection = 'column';
          c.style.height = '100%';
        }
      } else {
        c.style.display = 'none';
      }
    });

    const targetTab = document.querySelector(`.mgmt-category-tab[data-mgmt-target="${targetId}"]`);
    document.querySelectorAll('.mgmt-category-tab').forEach((t) => t.classList.remove('active'));
    if (targetTab) targetTab.classList.add('active');

    const currentEntry = highlightEntry(targetId, scrollTo ? askedPart : desiredSubPane);
    if (currentEntry && typeof currentEntry.scrollIntoView === 'function') {
      requestAnimationFrame(() => {
        try {
          currentEntry.scrollIntoView({ behavior: smoothScroll(), inline: 'center', block: 'nearest' });
        } catch (_) {}
      });
    }

    let sectionName = t('mgmt.title', 'Settings');
    if (targetId === 'mgmt-sec-wallpaper') {
      sectionName = t('mgmt.appearance_title', 'Appearance');
    } else if (targetId === 'mgmt-sec-activity') {
      sectionName = t('mgmt.activity_title', 'Performance');
    } else if (targetId === 'mgmt-sec-network') {
      sectionName = t('mgmt.network_sec_title', 'Network & Sharing');
      fetchAndRenderNetworkTopology();
    } else {
      if (targetId === 'mgmt-sec-hardware' || targetId === 'mgmt-sec-services') {
        sectionName = t('mgmt.sidebar_hardware', 'Hardware'); // the page's name, as in the sidebar
        prepareHardwarePage();
      } else if (targetId === 'mgmt-sec-away') {
        sectionName = t('mgmt.sidebar_away', 'Away from home');
      } else if (targetId === 'mgmt-sec-storage') {
        sectionName = t('mgmt.storage_title', 'Storage');
      } else if (targetId === 'mgmt-sec-shares') {
        sectionName = t('mgmt.sidebar_shared_folders', 'Shared folders');
      } else if (targetId === 'mgmt-sec-ups') {
        sectionName = t('mgmt.sidebar_ups', 'Power & Battery');
        fetchAndRenderUpsTelemetry();
        if (typeof loadUpsConfigToDrawer === 'function') loadUpsConfigToDrawer();
        import('./power-schedule-card.js').then((m) => m.renderPowerScheduleCard()).catch(() => {}); // audit A10
        import('./management/machine-card.js').then((m) => m.renderMachineCard()).catch(() => {}); // its menu entry
        import('./management/power-profile.js').then((m) => m.drawPowerModePage()).catch(() => {}); // CPU power mode
        import('./heat-shutdown-card.js').then((m) => m.renderHeatShutdownCard()).catch(() => {}); // hardware extra
        import('./management/nvidia-driver.js').then((m) => m.renderGraphics()).catch(() => {}); // Graphics (mkt-m)
      } else if (targetId === 'mgmt-sec-system-group') {
        sectionName = t('mgmt.system_title', 'System & Identity');
        import('./management/machine-card.js').then((m) => m.renderMachineCard()).catch(() => {});
      } else if (targetId === 'mgmt-sec-ai') {
        sectionName = t('mgmt.sidebar_kib', 'Kib'); // the page's name (AI decision 8), as in the sidebar
        fetchAndRenderAiStatus();
      }
    }

    if (titleText) titleText.textContent = sectionName;
    titleIconOf(targetId);
    // A restored Look page can draw before idle initialization fills the theme badge.
    // Its summary reads the badge synchronously, before the pane loaders run.
    if (
      currentEntry?.dataset.settingsPage === 'you/look' &&
      document.getElementById('desktop-theme-active-badge')?.textContent?.trim() === '—'
    ) {
      syncDesktopThemeUI();
    }
    syncSettingsNav(currentEntry); // the group's name and icon, its pages open, the page's address

    const parentCard = document.getElementById(targetId);
    if (parentCard) {
      if (desiredSubPane) {
        const paneTab = tabForPane(parentCard, desiredSubPane);
        parentCard.querySelectorAll('.mgmt-inner-tab').forEach((t) => {
          const isActive = paneTab ? t === paneTab : t.dataset.tabTarget === desiredSubPane;
          t.classList.toggle('active', isActive);
          t.setAttribute('aria-selected', isActive ? 'true' : 'false');
          if (isActive && typeof t.scrollIntoView === 'function') {
            const tabsContainer = t.closest('.mgmt-inner-tabs');
            if (tabsContainer && tabsContainer.scrollWidth > tabsContainer.clientWidth) {
              try {
                t.scrollIntoView({ behavior: smoothScroll(), inline: 'center', block: 'nearest' });
              } catch (_) {}
            }
          }
        });
        const panes = paneTab ? tabPanes(paneTab) : [desiredSubPane];
        showPanes(parentCard, panes);
        panes.forEach((p) => triggerSubTabLoad(p, p === desiredSubPane ? subTabId : null));
        // the section starts at the top, or at the pane the link names when it is not the tab's first
        const contentPane = parentCard.closest('.mgmt-content-pane') || document.querySelector('.mgmt-content-pane');
        if (contentPane) contentPane.scrollTop = 0;
        // a page that is a part of its pane (setcv-e) starts at the top, under its head
        const ownPart = scrollTo && currentEntry?.dataset.mgmtPane === askedPart && scrollTo.closest('.set-part');
        const scrollAt = scrollTo?.classList.contains('set-part') || ownPart ? null : scrollTo;
        // Look renders all three columns side by side under .look-head; never scroll past the Settings breadcrumb
        // unless an explicit sub-anchor (scrollAt) was requested.
        const isLookBoard = currentEntry?.dataset.settingsPage === 'you/look';
        const card =
          scrollAt || (!isLookBoard && panes[0] !== desiredSubPane ? document.getElementById(desiredSubPane) : null);
        card?.scrollIntoView?.({ block: 'start' });
        // the cards above it are still being drawn: it stays in view until they are, or another page opens
        import('./management/land-on.js')
          .then((m) => (card ? m.landOn(card, contentPane) : m.leaveCard()))
          .catch(() => {});
      } else {
        let activeTabBtn = parentCard.querySelector('.mgmt-inner-tab.active');
        if (!activeTabBtn) {
          activeTabBtn = parentCard.querySelector('.mgmt-inner-tab');
          if (activeTabBtn) activeTabBtn.classList.add('active');
        }
        if (activeTabBtn) {
          parentCard.querySelectorAll('.mgmt-inner-tab').forEach((t) => {
            const isActive = t === activeTabBtn;
            t.classList.toggle('active', isActive);
            t.setAttribute('aria-selected', isActive ? 'true' : 'false');
          });
          const panes = tabPanes(activeTabBtn);
          showPanes(parentCard, panes);
          panes.forEach((p, i) => triggerSubTabLoad(p, i === 0 ? subTabId : null));
        } else {
          const singlePane = parentCard.querySelector('.mgmt-tab-pane');
          if (singlePane) {
            singlePane.style.display = singlePane.id === 'mgmt-pane-ai-chat' ? 'flex' : 'block';
            triggerSubTabLoad(singlePane.id, subTabId);
          }
        }
      }
      // Re-sync page header after showPanes reveals the target pane so intro description promotion reads the newly active pane
      if (currentEntry && currentEntry.getAttribute('data-mgmt-target') !== 'management-hub-view') {
        syncPageHead(currentEntry, groupOf(currentEntry), false);
      }
    }
    if (remember) saveOpenWindowsState();
  }

  // Left sidebar items click listener

  const wireInnerTab = (tab) => {
    if (tab.dataset.kbTabBound === '1') return;
    tab.dataset.kbTabBound = '1';
    tab.addEventListener('click', () => {
      const parentCard = tab.closest('.mgmt-detail-card');
      if (!parentCard || tab.classList.contains('active')) return;
      guardDirtyNavigation(() => {
        // Update tab buttons
        parentCard.querySelectorAll('.mgmt-inner-tab').forEach((t) => {
          t.classList.remove('active');
          t.setAttribute('aria-selected', 'false');
        });
        tab.classList.add('active');
        tab.setAttribute('aria-selected', 'true');
        if (typeof tab.scrollIntoView === 'function') {
          const tabsContainer = tab.closest('.mgmt-inner-tabs');
          if (tabsContainer && tabsContainer.scrollWidth > tabsContainer.clientWidth) {
            try {
              tab.scrollIntoView({ behavior: smoothScroll(), inline: 'center', block: 'nearest' });
            } catch (_) {}
          }
        }

        // Update tab panes
        const targetPaneId = tab.dataset.tabTarget;
        const panes = tabPanes(tab);
        showPanes(parentCard, panes);

        // Reset scroll position to top of pane when switching sub-tabs
        const contentPane = tab.closest('.mgmt-content-pane') || document.querySelector('.mgmt-content-pane');
        if (contentPane && contentPane.scrollTop > 0) {
          contentPane.scrollTop = 0;
        }

        panes.forEach((p) => triggerSubTabLoad(p));
        highlightEntry(parentCard.id, targetPaneId); // "Users" and "Backup" are entries of their own (SET-12)
        saveOpenWindowsState();
      });
    });
  };
  document.querySelectorAll('.mgmt-inner-tab').forEach(wireInnerTab);
  wireTablists(document.getElementById('management-window') || document);
  KibotoEventBus.on('dom:management-section-ready', (p) => {
    const scope = p?.el || document;
    scope.querySelectorAll('.mgmt-inner-tab').forEach(wireInnerTab);
    wireTablists(scope);
  });

  const sidebarEl = /** @type {HTMLElement | null} */ (
    document.getElementById('mgmt-sidebar') || document.querySelector('.mgmt-sidebar')
  );
  if (sidebarEl && sidebarEl.dataset.kbPrefetchBound !== '1') {
    sidebarEl.dataset.kbPrefetchBound = '1';
    const warmSidebarTarget = (e) => {
      const item = /** @type {HTMLElement | null} */ (
        e.target instanceof Element ? e.target.closest('.mgmt-sidebar-item[data-mgmt-target]') : null
      );
      const targetId = item?.dataset.mgmtTarget;
      if (targetId && isLazyManagementSection(targetId) && !isManagementSectionReady(targetId)) {
        prefetchManagementSection(targetId);
      }
    };
    sidebarEl.addEventListener('pointerenter', warmSidebarTarget, { capture: true, passive: true });
    sidebarEl.addEventListener('pointerdown', warmSidebarTarget, { passive: true });
    sidebarEl.addEventListener('focusin', warmSidebarTarget, { passive: true });
  }

  for (const [containerSel, itemSel] of [
    ['#management-hub-view', '.mgmt-app-card[data-mgmt-target]'],
    ['#management-header-nav', '.mgmt-category-tab[data-mgmt-target]'],
  ]) {
    const box = document.querySelector(containerSel);
    if (box && box.dataset.kbPrefetchBound !== '1') {
      box.dataset.kbPrefetchBound = '1';
      const warmBoxTarget = (e) => {
        const el = /** @type {HTMLElement | null} */ (e.target instanceof Element ? e.target.closest(itemSel) : null);
        const targetId = el?.dataset.mgmtTarget;
        if (targetId && isLazyManagementSection(targetId) && !isManagementSectionReady(targetId)) {
          prefetchManagementSection(targetId);
        }
      };
      box.addEventListener('pointerenter', warmBoxTarget, { capture: true, passive: true });
      box.addEventListener('pointerdown', warmBoxTarget, { passive: true });
      box.addEventListener('focusin', warmBoxTarget, { passive: true });
    }
  }

  document.querySelectorAll('.mgmt-sidebar-item').forEach((item) => {
    item.addEventListener('click', () => {
      const targetId = item.dataset.mgmtTarget;
      if (item.dataset.mgmtAction === 'files') {
        if (typeof window.openFileManager === 'function') window.openFileManager();
        return;
      }
      if (item.dataset.mgmtAction === 'my-alerts') {
        openInApp('mgmt-sec-system-group', 'mgmt-pane-my-alerts'); // My notifications: For me (setcv-b)
        return;
      }
      if (item.dataset.mgmtAction === 'notif-settings') {
        // the alerts' settings are the Notification Center's own (notifcv-a); the sidebar names them (setcv-a)
        openInApp('mgmt-sec-system-group', 'mgmt-pane-notifications');
        return;
      }
      // A group delegates to its first page in wireSettingsNav. Only that page should prompt.
      if (!targetId) return;
      guardDirtyNavigation(() => {
        if (targetId === 'management-hub-view') {
          showHub();
        } else {
          showSection(targetId, item.dataset.mgmtPane || null);
        }
        saveOpenWindowsState();
      });
    });
  });

  wireSettingsNav(); // the groups of several pages open their first; a group with no page left hides
  import('./management/machine-card.js').then((m) => m.showMachinePages()).catch(() => {}); // the pages only Kiboto OS has
  wireSettingsSearch(win); // "Search settings" (SET-20): its code loads when the field is first used
  installHealthSignal(); // the anonymous weekly report (on by default, opt-out), last on General (SET-23)

  // Hub cards click listener
  document.querySelectorAll('.mgmt-app-card').forEach((card) => {
    card.addEventListener('click', () => {
      const targetId = card.dataset.mgmtTarget;
      if (targetId) {
        showSection(targetId);
        saveOpenWindowsState();
      }
    });
    card.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        e.stopPropagation(); // the page-wide key handler clicks a role="button" too: the page opened twice
        const targetId = card.dataset.mgmtTarget;
        if (targetId) {
          showSection(targetId);
          saveOpenWindowsState();
        }
      }
    });
  });

  // Header quick tabs click listener
  document.querySelectorAll('.mgmt-category-tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      const targetId = tab.dataset.mgmtTarget;
      if (targetId) {
        showSection(targetId);
        saveOpenWindowsState();
      }
    });
  });

  // Back button click listener
  if (backBtn) {
    backBtn.addEventListener('click', () => {
      showHub();
      saveOpenWindowsState();
    });
  }

  // Global helper to open / focus Management window
  window.openManagementWindow = (sectionId = null, paneId = null, subTabId = null) => {
    if (sectionId) {
      // Apps live in their own window: a link to the old Apps section opened that window and
      // Settings together (SET-12)
      if (showSection(sectionId, paneId, subTabId) === false) return;
    } else {
      showHub();
    }

    // a refresh bringing Settings back (also when it comes after the restore's wait): no "here it is" pulse
    const ws = DockManager.windowSession;
    const restoring = ws?.phase === 'HYDRATING' || Boolean(ws?.isRestoring?.('management'));
    if (!DockManager.windows['management']?.el) {
      DockManager.register('management', overlay, '#i-management', t('dock.management', 'Settings')); // the dock's name for it
    }
    if (DockManager.windows['management']) {
      DockManager.windows['management'].minimized = false;
      DockManager.windows['management'].closed = false;
    }
    DockManager.restore('management');
    overlay.style.removeProperty('display');
    overlay.style.display = 'flex';
    overlay.classList.add('open');
    win.classList.remove('window-minimized');
    win.style.removeProperty('display');

    if (state.latestStats) updateManagementTelemetry(state.latestStats);

    bringToFront(win);
    win.classList.remove('window-focus-pulse');
    // the pulse says "here it is" when it opens, not when a refresh brings it back where it was
    if (!restoring) {
      requestAnimationFrame(() => {
        win.classList.add('window-focus-pulse');
        setTimeout(() => win.classList.remove('window-focus-pulse'), 220);
      });
    }

    if (_unbindMgmtTrap) {
      _unbindMgmtTrap();
    }
    // a window, not a modal: Tab may leave it; Esc closes it (UX-30)
    _unbindMgmtTrap = trapFocus(
      win,
      () => {
        const cBtn = document.getElementById('management-close');
        if (cBtn) cBtn.click();
      },
      { trap: false }
    );

    if (window.DockManager) {
      window.DockManager.render();
    }
    writeOpenAddress(); // the page's address, now that Settings shows (a closed Settings writes none)
    if (!sectionId && !paneId) applyPendingAppState('management');
    else keepScrollOf(sectionId);

    // Pre-warm settings texts & active lazy section chunks gently on idle without blocking window open
    const warmMgmtIdle = () => {
      void loadTexts('settings');
      const lazySections = [
        'mgmt-sec-wallpaper',
        'mgmt-sec-network',
        'mgmt-sec-away',
        'mgmt-sec-ups',
        'mgmt-sec-activity',
        'mgmt-sec-system',
        'mgmt-sec-shares',
      ];
      for (const sec of lazySections) {
        if (isLazyManagementSection(sec) && !isManagementSectionReady(sec)) {
          prefetchManagementSection(sec);
        }
      }
    };
    if (typeof requestIdleCallback === 'function') {
      requestIdleCallback(warmMgmtIdle, { timeout: 1500 });
    } else {
      setTimeout(warmMgmtIdle, 250);
    }
  };

  /** A refresh reopens the page it had (window-session.js passes its pane): the page comes back where
   *  it was scrolled too, in the frame it first shows in. A snapshot of another page is left alone. */
  function keepScrollOf(sectionId) {
    const kept = peekPendingAppState('management')?.snap;
    if (!kept || (kept.pane !== sectionId && kept.sec !== sectionId)) return false;
    takePendingAppState('management');
    const content = document.getElementById('mgmt-content-pane');
    if (content && Number.isFinite(kept.sc) && kept.sc > 0) content.scrollTop = kept.sc;
    return true;
  }

  // Explicit helper for section and subpane deep-linking: parallelize cold shell + lazy section loads
  window.openManagementSection = (sectionId, paneId = null, subTabId = null) => {
    const isCurrent = beginSettingsNavigation();
    if (!isManagementDomReady()) {
      const lazySec = resolveLazySectionId(sectionId) || resolveLazySectionId(paneId);
      return Promise.all([
        ensureManagementDom(),
        lazySec ? ensureManagementSection(lazySec).catch(() => {}) : Promise.resolve(),
      ]).then(() => {
        if (!isCurrent()) return undefined;
        return window.openManagementWindow(sectionId, paneId, subTabId);
      });
    }
    return window.openManagementWindow(sectionId, paneId, subTabId);
  };

  // Support window:open event bus deep-linking
  KibotoEventBus.on('window:open', (payload) => {
    if (payload && (payload.id === 'management' || payload.id === 'management-window')) {
      window.openManagementWindow(payload.section || payload.pane, payload.pane, payload.subtab);
    }
  });

  // Desktop icon click listener
  if (desktopIcon) {
    desktopIcon.addEventListener('click', () => {
      window.openManagementWindow();
    });
    desktopIcon.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        window.openManagementWindow();
      }
    });
  }

  // Synchronize security alert badge on Security card and sidebar
  function syncSecurityBadge() {
    const defaultWarning = document.getElementById('sec-default-pwd-warning');
    const isWarning = defaultWarning && defaultWarning.style.display !== 'none';
    if (secBadge) {
      secBadge.style.display = isWarning ? 'flex' : 'none';
    }
    const sideSecBadge = document.getElementById('mgmt-sidebar-sec-badge');
    if (sideSecBadge) {
      sideSecBadge.style.display = isWarning ? 'inline-block' : 'none';
    }
  }

  const observer = new MutationObserver(syncSecurityBadge);
  const warnEl = document.getElementById('sec-default-pwd-warning');
  if (warnEl) {
    observer.observe(warnEl, { attributes: true, attributeFilter: ['style'] });
    syncSecurityBadge();
  }

  // Profile buttons listener and keyboard navigation
  const profileBtns = Array.from(document.querySelectorAll('.profile-btn'));
  profileBtns.forEach((btn, idx) => {
    btn.addEventListener('click', () => {
      const p = btn.dataset.profile;
      if (!p) return;
      const apply = () => chooseHostMode(p, btn, profileBtns);
      // a fixed speed does not follow the temperature: ask first (SET-15, Hardware 1)
      if (p in FIXED_PCT) askFixedSpeed(FIXED_PCT[p], apply);
      else apply();
    });

    btn.addEventListener('keydown', (e) => {
      let targetBtn = null;
      if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
        e.preventDefault();
        targetBtn = profileBtns[(idx + 1) % profileBtns.length];
      } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
        e.preventDefault();
        targetBtn = profileBtns[(idx - 1 + profileBtns.length) % profileBtns.length];
      }
      if (targetBtn) {
        targetBtn.focus();
        targetBtn.click();
      }
    });
  });

  // Copy history refresh button
  const refreshHistoryBtn = document.getElementById('btn-refresh-copy-history');
  if (refreshHistoryBtn) {
    refreshHistoryBtn.addEventListener('click', () => {
      fetchAndRenderCopyHistory();
      showToast(t('toast.ingest_history_refreshed', 'Card copies refreshed.'), 'info');
    });
  }

  // Network topology refresh button & controls
  const refreshNetBtn = document.getElementById('btn-refresh-network-topology');
  if (refreshNetBtn) {
    refreshNetBtn.addEventListener('click', () => {
      fetchAndRenderNetworkTopology();
      showToast(t('toast.network_topology_refreshed', 'Network topology refreshed.'), 'info');
    });
  }
  initNetworkControls();

  // UPS telemetry refresh button & drawer controls
  // Refresh is wired once, by initUpsDrawerControls (two handlers gave two messages, SET-15)
  onManagementDom(() => initUpsDrawerControls(), 'mgmt-sec-ups');

  const launchDockerWinBtn = document.getElementById('btn-mgmt-docker-launch-window');
  if (launchDockerWinBtn) {
    launchDockerWinBtn.addEventListener('click', () => {
      if (typeof window.openContainersManager === 'function') {
        window.openContainersManager();
      } else if (typeof window.openContainersWindow === 'function') {
        window.openContainersWindow();
      }
    });
  }

  // Hardware drawer shortcuts & cross-pillar navigators
  const btnOpenFans = document.getElementById('btn-open-fans-drawer');
  if (btnOpenFans) {
    btnOpenFans.addEventListener('click', () => {
      openDrawer('tab-fans');
    });
  }

  const btnOpenLed = document.getElementById('btn-open-led-drawer');
  if (btnOpenLed) {
    btnOpenLed.addEventListener('click', () => {
      openDrawer('tab-led');
    });
  }

  const btnOpenLcd = document.getElementById('btn-open-lcd-drawer');
  if (btnOpenLcd) {
    btnOpenLcd.addEventListener('click', () => {
      openDrawer('tab-layout');
    });
  }

  const btnOpenFullUps = document.getElementById('btn-open-full-ups-view');
  if (btnOpenFullUps) {
    btnOpenFullUps.addEventListener('click', () => {
      showSection('mgmt-sec-ups');
    });
  }

  const btnGotoShares = document.getElementById('btn-goto-storage-shares');
  if (btnGotoShares) {
    btnGotoShares.addEventListener('click', () => {
      showSection('mgmt-sec-shares', 'mgmt-pane-storage-shares');
    });
  }

  // Chassis digital twin refresh button
  const refreshChassisBtn = document.getElementById('btn-refresh-chassis');
  if (refreshChassisBtn) {
    refreshChassisBtn.addEventListener('click', () => {
      const mount = document.getElementById('mgmt-chassis-twin-mount');
      if (mount)
        refreshAndSay(
          () => fetchAndRenderChassisTwin(mount),
          t('toast.chassis_digital_twin_refreshed', 'Drive bays refreshed.')
        );
    });
  }

  // Storage pool topology refresh & create buttons
  const refreshTopoBtn = document.getElementById('btn-refresh-topo');
  if (refreshTopoBtn) {
    refreshTopoBtn.addEventListener('click', () => {
      const mount = document.getElementById('mgmt-storage-topo-mount');
      if (mount)
        refreshAndSay(
          () => fetchAndRenderStorageTopology(mount),
          t('toast.storage_topology_refreshed', 'Storage topology refreshed.')
        );
    });
  }

  const createPoolBtn = document.getElementById('btn-create-storage-pool');
  if (createPoolBtn) {
    createPoolBtn.addEventListener('click', () => {
      const mount = document.getElementById('mgmt-storage-topo-mount');
      openCreateStoragePoolModal(() => {
        if (mount) fetchAndRenderStorageTopology(mount);
      });
    });
  }

  // Network shares refresh & create buttons
  const refreshSharesBtn = document.getElementById('btn-refresh-shares');
  if (refreshSharesBtn) {
    refreshSharesBtn.addEventListener('click', () => {
      const mount = document.getElementById('mgmt-storage-shares-mount');
      if (mount) fetchAndRenderNetworkShares(mount);
      showToast(t('toast.network_shares_refreshed', 'Network shares refreshed.'), 'info');
    });
  }

  // "Create Share" is wired by the share list (chassis-visualizer.js), which also hides it where
  // shares cannot be made; a second listener here opened the dialog twice per click (SET-14)

  // every link shared from this NAS, with "Stop sharing" (SET-01); Shared folders' pages load when
  // first opened (setcv-f), and their buttons are wired then
  onManagementDom(wireSharesButtons, 'mgmt-sec-shares');

  // Remote & Cloud Storage refresh button
  const refreshRemotesBtn = document.getElementById('btn-refresh-remotes');
  if (refreshRemotesBtn) {
    refreshRemotesBtn.addEventListener('click', () => {
      const mount = document.getElementById('mgmt-storage-remotes-mount');
      if (mount)
        refreshAndSay(
          () => fetchAndRenderRemoteStorage(mount),
          t('toast.remote_storage_refreshed', 'Remote storage refreshed.')
        );
    });
  }

  // Connect Cloud Remote button
  const addRemoteBtn = document.getElementById('btn-add-cloud-remote');
  if (addRemoteBtn) {
    addRemoteBtn.addEventListener('click', () => {
      const mount = document.getElementById('mgmt-storage-remotes-mount');
      openNewCloudRemoteModal(() => {
        if (mount) fetchAndRenderRemoteStorage(mount);
      });
    });
  }

  // Storage › Drives and pools › For experts (setui-b: the hidden disks inventory held them)
  const blockTopoBtn = document.getElementById('btn-block-topology');
  if (blockTopoBtn) {
    blockTopoBtn.addEventListener('click', async () => {
      const { openBlockTopologyDialog } = await import('./block-topology-dialog.js');
      openBlockTopologyDialog();
    });
  }
  const bqueBtn = document.getElementById('btn-block-queues');
  if (bqueBtn) {
    bqueBtn.addEventListener('click', async () => {
      const { openBlockQueuesDialog } = await import('./block-queues-dialog.js');
      openBlockQueuesDialog();
    });
  }
  const brdmBtn = document.getElementById('btn-block-raid-dm');
  if (brdmBtn) {
    brdmBtn.addEventListener('click', async () => {
      const { openBlockRaidDmDialog } = await import('./block-raid-dm-dialog.js');
      openBlockRaidDmDialog();
    });
  }

  // Replication refresh and create pipeline buttons
  const refreshReplBtn = document.getElementById('btn-refresh-replication');
  if (refreshReplBtn) {
    refreshReplBtn.addEventListener('click', () => {
      fetchAndRenderReplication();
      showToast(t('toast.replication_pipelines_refreshed', 'Replication pipelines refreshed.'), 'info');
    });
  }

  const createReplBtn = document.getElementById('btn-create-replication-job');
  const replModal = document.getElementById('modal-create-replication-pipeline');
  if (createReplBtn && replModal) {
    const replCloseBtn = document.getElementById('modal-repl-close-btn');
    const replCancelBtn = document.getElementById('modal-repl-cancel-btn');
    const replForm = /** @type {HTMLFormElement} */ (document.getElementById('create-replication-pipeline-form'));
    const replTargetType = /** @type {HTMLSelectElement} */ (document.getElementById('repl-target-type'));
    const replRemoteFields = document.getElementById('repl-remote-fields');

    const closeReplModal = () => {
      replModal.classList.remove('open');
      replModal.style.display = 'none';
      if (replForm) replForm.reset();
      if (replRemoteFields) replRemoteFields.style.display = 'none';
    };

    if (replCloseBtn) replCloseBtn.onclick = closeReplModal;
    if (replCancelBtn) replCancelBtn.onclick = closeReplModal;

    if (replTargetType && replRemoteFields) {
      replTargetType.addEventListener('change', () => {
        replRemoteFields.style.display = replTargetType.value === 'local' ? 'none' : 'flex';
        if (replTargetType.value !== 'local') import('./replication-key.js').then((m) => m.showReplicationKey());
      });
    }

    const openReplModal = () => {
      replModal.style.removeProperty('display');
      replModal.style.display = 'flex';
      replModal.classList.add('open');
      bringToFront(replModal);
      const nameInput = document.getElementById('repl-job-name');
      if (nameInput) nameInput.focus();
    };

    createReplBtn.addEventListener('click', openReplModal);

    replModal.addEventListener('click', (e) => {
      if (e.target === replModal) closeReplModal();
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && replModal.classList.contains('open')) {
        closeReplModal();
      }
    });

    if (replForm && !replForm._bound) {
      replForm._bound = true;
      replForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const submitBtn = /** @type {HTMLButtonElement} */ (document.getElementById('btn-submit-repl-pipeline'));
        try {
          if (submitBtn) {
            submitBtn.disabled = true;
            submitBtn.textContent = t('ui.saving', 'Saving…');
          }
          const tType =
            /** @type {HTMLSelectElement} */ (document.getElementById('repl-target-type'))?.value || 'local';
          const payload = {
            name: /** @type {HTMLInputElement} */ (document.getElementById('repl-job-name'))?.value.trim(),
            source_pool: /** @type {HTMLInputElement} */ (document.getElementById('repl-source-pool'))?.value.trim(),
            source_dataset: /** @type {HTMLInputElement} */ (
              document.getElementById('repl-source-dataset')
            )?.value.trim(),
            target_type: tType,
            target_pool: /** @type {HTMLInputElement} */ (document.getElementById('repl-target-pool'))?.value.trim(),
            target_dataset: /** @type {HTMLInputElement} */ (
              document.getElementById('repl-target-dataset')
            )?.value.trim(),
            schedule: /** @type {HTMLSelectElement} */ (document.getElementById('repl-schedule'))?.value || 'daily',
            retention_count: parseInt(
              /** @type {HTMLInputElement} */ (document.getElementById('repl-retention'))?.value || '14',
              10
            ),
          };
          if (tType !== 'local') {
            payload.target_host =
              /** @type {HTMLInputElement} */ (document.getElementById('repl-target-host'))?.value.trim() || undefined;
            payload.target_port = parseInt(
              /** @type {HTMLInputElement} */ (document.getElementById('repl-target-port'))?.value || '22',
              10
            );
            payload.target_user =
              /** @type {HTMLInputElement} */ (document.getElementById('repl-target-user'))?.value.trim() || 'root';
          }
          await api.post('/api/storage/replication/jobs', payload);
          showToast(
            t('toast.replication_pipeline_created', "Replication pipeline '{name}' created.", { name: payload.name }),
            'success'
          );
          closeReplModal();
          fetchAndRenderReplication();
        } catch (err) {
          showToast(
            t('toast.failed_to_create_pipeline', 'Failed to create pipeline: {error}', { error: err.message }),
            'error'
          );
        } finally {
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = t('ui.save_pipeline', 'Save pipeline');
          }
        }
      });
    }
  }

  // the Tailscale details' Refresh is wired once, in network.js (C4: a second listener here read
  // everything twice and said "WireGuard", which is gone)

  // Check for updates and release channel toggles
  const checkUpdatesBtn = document.getElementById('btn-check-updates');
  if (checkUpdatesBtn) {
    checkUpdatesBtn.addEventListener('click', () => {
      fetchAndRenderSystemAbout(true);
    });
  }

  const btnChanStable = document.getElementById('btn-channel-stable');
  if (btnChanStable) {
    btnChanStable.addEventListener('click', () => {
      setUpdateChannel('stable');
    });
  }

  const btnChanEdge = document.getElementById('btn-channel-edge');
  if (btnChanEdge) {
    btnChanEdge.addEventListener('click', () => {
      setUpdateChannel('edge');
    });
  }

  const btnChanPreview = document.getElementById('btn-channel-preview');
  if (btnChanPreview) {
    btnChanPreview.addEventListener('click', () => {
      setUpdateChannel('preview');
    });
  }

  const applyUpdateBtn = document.getElementById('btn-apply-system-update');
  if (applyUpdateBtn) {
    applyUpdateBtn.addEventListener('click', applySystemUpdate);
  }
  const revertUpdateBtn = document.getElementById('btn-revert-system-update');
  if (revertUpdateBtn) {
    revertUpdateBtn.addEventListener('click', revertSystemUpdate);
  }

  // Diagnostics bundle buttons
  const downloadDiagBtn = document.getElementById('btn-download-diagnostics');
  if (downloadDiagBtn) {
    downloadDiagBtn.addEventListener('click', downloadDiagnosticsBundle);
  }
  const previewDiagBtn = document.getElementById('btn-preview-diagnostics');
  if (previewDiagBtn) {
    previewDiagBtn.addEventListener('click', previewDiagnosticsSummary);
  }
  const copySupportMdBtn = document.getElementById('btn-copy-support-md');
  if (copySupportMdBtn) {
    copySupportMdBtn.addEventListener('click', copySupportMarkdown);
  }
  // diagnostics-preview modal listeners & draggable chrome are bound in management/system.js when injected

  // HTTPS Guidance Modal triggers
  const closeHttpsGuideBtn = document.getElementById('modal-https-guide-close');
  if (closeHttpsGuideBtn) {
    closeHttpsGuideBtn.addEventListener('click', closeHttpsGuideModal);
  }
  const closeHttpsGuideFooterBtn = document.getElementById('btn-modal-https-guide-close');
  if (closeHttpsGuideFooterBtn) {
    closeHttpsGuideFooterBtn.addEventListener('click', closeHttpsGuideModal);
  }
  const btnHttpsApps = document.getElementById('btn-https-guide-apps');
  if (btnHttpsApps) {
    btnHttpsApps.addEventListener('click', () => {
      closeHttpsGuideModal();
      window.openContainersManager?.({ view: 'catalog', search: 'reverse proxy' }); // the Apps window's catalog (SET-25)
    });
  }
  const btnHttpsPorts = document.getElementById('btn-https-guide-ports');
  if (btnHttpsPorts) {
    btnHttpsPorts.addEventListener('click', () => {
      closeHttpsGuideModal();
      window.openManagementWindow('mgmt-sec-network', 'mgmt-pane-network-ports');
    });
  }
  const btnCopyTailscale = document.getElementById('btn-copy-tailscale-serve');
  if (btnCopyTailscale) {
    btnCopyTailscale.addEventListener('click', async () => {
      const ok = await copyTextToClipboard('tailscale serve --https=443 127.0.0.1:8082');
      if (ok) showToast(t('common.copied', 'Copied to clipboard!'), 'success');
    });
  }
  const httpsGuideOverlay = document.getElementById('modal-https-guide-overlay');
  if (
    httpsGuideOverlay &&
    !(typeof HTMLDialogElement !== 'undefined' && httpsGuideOverlay instanceof HTMLDialogElement)
  ) {
    httpsGuideOverlay.addEventListener('click', (e) => {
      if (e.target === httpsGuideOverlay) {
        closeHttpsGuideModal();
      }
    });
    const httpsWin = httpsGuideOverlay.querySelector('.smart-modal-window');
    const httpsHeader = document.getElementById('modal-https-guide-header');
    if (httpsWin && httpsHeader && typeof makeDraggable === 'function') {
      makeDraggable(httpsWin, httpsHeader, 'https-guide');
    }
  }

  // 2FA Quick Action button
  const btnJump2fa = document.getElementById('btn-jump-to-2fa');
  if (btnJump2fa && !btnJump2fa.dataset.bound) {
    btnJump2fa.dataset.bound = 'true';
    btnJump2fa.addEventListener('click', () => {
      handleSecurityAdvisorClick('admin_mfa');
    });
  }

  // the alerts' buttons and the channel dialog: the Notification Center's Settings (notif-center/settings.js)

  // Backup jobs & snapshots event bindings
  const btnOpenBackupJob = document.getElementById('btn-open-create-backup-job');
  const modalBackupJob = document.getElementById('modal-create-backup-job');
  const btnCloseBackupJob = document.getElementById('modal-backup-job-close-btn');
  const btnCancelBackupJob = document.getElementById('modal-backup-job-cancel-btn');
  const formBackupJob = /** @type {HTMLFormElement} */ (document.getElementById('create-backup-job-form'));
  const btnRefreshBackupJobs = document.getElementById('btn-refresh-backup-jobs');

  if (btnOpenBackupJob && modalBackupJob) {
    btnOpenBackupJob.addEventListener('click', () => {
      modalBackupJob.style.removeProperty('display');
      modalBackupJob.style.display = 'flex';
      modalBackupJob.classList.add('open');
      bringToFront(modalBackupJob);
      syncBackupJobForm(); // the fields that go with the chosen kind, from the first look
      const nameInput = document.getElementById('backup-job-name');
      if (nameInput) nameInput.focus();
    });
    modalBackupJob.addEventListener('click', (e) => {
      if (e.target === modalBackupJob) closeBackupModal();
    });
  }
  const closeBackupModal = () => {
    if (modalBackupJob) {
      modalBackupJob.classList.remove('open');
      modalBackupJob.style.display = 'none';
    }
  };
  if (btnCloseBackupJob) btnCloseBackupJob.addEventListener('click', closeBackupModal);
  if (btnCancelBackupJob) btnCancelBackupJob.addEventListener('click', closeBackupModal);

  const destTypeSelect = document.getElementById('backup-job-dest-type');
  const remoteFieldsDiv = document.getElementById('backup-remote-fields');
  if (destTypeSelect && remoteFieldsDiv) {
    destTypeSelect.addEventListener('change', () => syncBackupJobForm());
  }
  const kindSelect = document.getElementById('backup-job-kind');
  if (kindSelect) kindSelect.addEventListener('change', () => syncBackupJobForm());

  if (formBackupJob) {
    formBackupJob.addEventListener('submit', async (e) => {
      e.preventDefault();
      const kind = /** @type {HTMLSelectElement} */ (document.getElementById('backup-job-kind'))?.value || 'data';
      const payload = {
        name:
          /** @type {HTMLInputElement} */ (document.getElementById('backup-job-name'))?.value.trim() ||
          'Untitled Backup Task',
        kind,
        local_path:
          /** @type {HTMLInputElement} */ (document.getElementById('backup-job-local-path'))?.value.trim() || '',
        source_subvolume:
          kind === 'config'
            ? ''
            : /** @type {HTMLInputElement} */ (document.getElementById('backup-job-subvolume'))?.value.trim() || '',
        destination_type:
          /** @type {HTMLSelectElement} */ (document.getElementById('backup-job-dest-type'))?.value || 'local_snapshot',
        remote_name:
          /** @type {HTMLInputElement} */ (document.getElementById('backup-job-remote-name'))?.value.trim() || '',
        remote_path:
          /** @type {HTMLInputElement} */ (document.getElementById('backup-job-remote-path'))?.value.trim() || '',
        schedule: /** @type {HTMLSelectElement} */ (document.getElementById('backup-job-schedule'))?.value || 'daily',
        retention_count:
          parseInt(/** @type {HTMLInputElement} */ (document.getElementById('backup-job-retention'))?.value, 10) || 7,
        enabled: !!(/** @type {HTMLInputElement} */ (document.getElementById('backup-job-enabled'))?.checked),
      };
      const passphrase =
        /** @type {HTMLInputElement} */ (document.getElementById('backup-job-passphrase'))?.value || '';
      if (kind === 'config' && passphrase) payload.encryption_password = passphrase;

      try {
        await api.post('/api/backup/schedule', payload);
        showToast(t('toast.hyper_backup_pipeline_saved_successfully', 'Backup job saved.'), 'success');
        closeBackupModal();
        formBackupJob.reset();
        syncBackupJobForm();
        fetchAndRenderBackupJobs();
      } catch (err) {
        showToast(
          t('toast.failed_to_save_backup_job', 'Failed to save backup job: {error}', { error: err.message }),
          'error'
        );
      }
    });
  }

  if (btnRefreshBackupJobs) {
    btnRefreshBackupJobs.addEventListener('click', () => fetchAndRenderBackupJobs());
  }

  // Snapshots modal & actions
  const btnOpenSnapshot = document.getElementById('btn-open-create-snapshot');
  const modalSnapshot = document.getElementById('modal-create-snapshot');
  const btnCloseSnapshot = document.getElementById('modal-create-snapshot-close-btn');
  const btnCancelSnapshot = document.getElementById('modal-create-snapshot-cancel-btn');
  const formSnapshot = /** @type {HTMLFormElement} */ (document.getElementById('create-snapshot-form'));
  const btnRefreshSnapshots = document.getElementById('btn-refresh-snapshots');

  if (btnOpenSnapshot && modalSnapshot) {
    btnOpenSnapshot.addEventListener('click', () => {
      modalSnapshot.style.removeProperty('display');
      modalSnapshot.style.display = 'flex';
      modalSnapshot.classList.add('open');
      bringToFront(modalSnapshot);
      const subvolInput = document.getElementById('snapshot-subvol-input');
      if (subvolInput) subvolInput.focus();
    });
    modalSnapshot.addEventListener('click', (e) => {
      if (e.target === modalSnapshot) closeSnapshotModal();
    });
  }
  const closeSnapshotModal = () => {
    if (modalSnapshot) {
      modalSnapshot.classList.remove('open');
      modalSnapshot.style.display = 'none';
    }
  };
  if (btnCloseSnapshot) btnCloseSnapshot.addEventListener('click', closeSnapshotModal);
  if (btnCancelSnapshot) btnCancelSnapshot.addEventListener('click', closeSnapshotModal);

  if (formSnapshot) {
    formSnapshot.addEventListener('submit', async (e) => {
      e.preventDefault();
      const payload = {
        subvol_name:
          /** @type {HTMLInputElement} */ (document.getElementById('snapshot-subvol-input'))?.value.trim() || '',
        snapshot_name:
          /** @type {HTMLInputElement} */ (document.getElementById('snapshot-custom-name-input'))?.value.trim() ||
          undefined,
        readonly: !!(/** @type {HTMLInputElement} */ (document.getElementById('snapshot-readonly-input'))?.checked),
      };

      try {
        await api.post('/api/backup/snapshots', payload);
        showToast(
          t('toast.filesystem_snapshot_created_successfully', 'Filesystem snapshot created successfully!'),
          'success'
        );
        closeSnapshotModal();
        formSnapshot.reset();
        fetchAndRenderSystemSnapshots();
      } catch (err) {
        showToast(
          t('toast.failed_to_create_snapshot', 'Failed to create snapshot: {error}', { error: err.message }),
          'error'
        );
      }
    });
  }

  if (btnRefreshSnapshots) {
    btnRefreshSnapshots.addEventListener('click', () => fetchAndRenderSystemSnapshots());
  }

  // Application Backups event bindings
  const btnRefreshAppBackups = document.getElementById('btn-refresh-app-backups');
  if (btnRefreshAppBackups) {
    btnRefreshAppBackups.addEventListener('click', () => {
      const filterApp =
        /** @type {HTMLSelectElement} */ (document.getElementById('app-backups-filter-app'))?.value || '';
      fetchAndRenderAppBackups(null, filterApp);
      showToast(t('toast.application_backups_refreshed', 'Application backups refreshed.'), 'info');
    });
  }

  const selectFilterAppBackups = /** @type {HTMLSelectElement} */ (document.getElementById('app-backups-filter-app'));
  if (selectFilterAppBackups) {
    selectFilterAppBackups.addEventListener('change', () => {
      fetchAndRenderAppBackups(null, selectFilterAppBackups.value);
    });
  }

  // Language switch update: the words drawn in code follow; the page, its pane and where it is scrolled
  // stay (the rest of a language arriving after a refresh jumped Look to its Wallpaper card)
  window.addEventListener('kiboto:lang-changed', () => {
    // The window exists before its requested page loads. Translating that hidden shell
    // must not open Overview or start its status requests behind the restored page.
    if (!overlay.classList.contains('open') || win.dataset.phoneGrouplist) return;
    const activeSection = Array.from(document.querySelectorAll('.mgmt-detail-card')).find(
      (c) => /** @type {HTMLElement} */ (c).style.display !== 'none'
    );
    const content = document.getElementById('mgmt-content-pane');
    const scrolled = content ? content.scrollTop : 0;
    const at = /** @type {HTMLElement | null} */ (
      document.querySelector('.mgmt-sidebar-item[aria-current="page"][data-mgmt-target]')
    );
    // Translating the existing page is not a navigation in this tab.
    if (activeSection) {
      const pane = at?.dataset.mgmtTarget === activeSection.id ? at.dataset.mgmtPane || null : null;
      showSection(activeSection.id, pane, null, false);
    } else if (hubView?.style.display === 'grid') {
      showHub(false);
    }
    if (content) content.scrollTop = scrolled;
  });

  // Kib Multi-Modal RAG & Visual Search Engine
  onManagementDom(() => initAiKnowledgeEngine(), 'mgmt-sec-ai');
  initSettingsDirtyGuard();
  onManagementDom(() => {
    document.getElementById('btn-open-boxes-friends')?.addEventListener('click', () => {
      import('./boxes/boxes-app.js').then((m) => m.openBoxes({ hub: 'friends' })).catch(() => {});
    });
  }, 'mgmt-sec-away');
  if (typeof restoreHardwareTabsToManagement === 'function') restoreHardwareTabsToManagement();
}

/** What Settings › Look is drawn with (its board, Kib's card and styles): its part waits for them (main.js). */
export const loadLookParts = () => loadDrawnPages();

setStateHooks('management', {
  serializeState: () => {
    const hubView = document.getElementById('management-hub-view');
    const detailContainer = document.getElementById('management-detail-container');
    const isDetailVisible =
      detailContainer && detailContainer.style.display !== 'none' && (!hubView || hubView.style.display === 'none');
    let sec = '';
    let pane = 'hub';
    if (isDetailVisible) {
      const visibleCard = Array.from(document.querySelectorAll('.mgmt-detail-card')).find(
        (c) =>
          /** @type {HTMLElement} */ (c).style.display === 'block' ||
          (/** @type {HTMLElement} */ (c).style.display !== 'none' &&
            /** @type {HTMLElement} */ (c).style.display !== '')
      );
      if (visibleCard) {
        sec = visibleCard.id || '';
        const activeTab = /** @type {HTMLElement | null} */ (visibleCard.querySelector('.mgmt-inner-tab.active'));
        pane = activeTab?.dataset?.tabTarget || sec || 'hub';
      }
    }
    const q = /** @type {HTMLInputElement | null} */ (document.getElementById('mgmt-search-input'))?.value || '';
    const sc = Math.round(document.getElementById('mgmt-content-pane')?.scrollTop || 0);
    return { v: 1, pane, sec, q: q.slice(0, 120), sc };
  },
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (typeof window.openManagementWindow === 'function') {
      if (snap.pane && snap.pane !== 'hub') {
        window.openManagementWindow(snap.sec || snap.pane, snap.pane);
      } else {
        window.openManagementWindow(null);
      }
    }
    const input = /** @type {HTMLInputElement | null} */ (document.getElementById('mgmt-search-input'));
    if (input && typeof snap.q === 'string' && snap.q) {
      input.value = snap.q;
    }
    const paneEl = document.getElementById('mgmt-content-pane');
    if (paneEl && Number.isFinite(snap.sc) && snap.sc > 0) {
      paneEl.scrollTop = snap.sc;
    }
  },
});
