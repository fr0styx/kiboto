// The apps the dock knows, the File Explorer window switcher and the dock item menu.
// Part of dock.js, split out by ARC-5.

import { escapeHtml } from '../../utils.js';
import * as apiMod from '../../api.js';
import * as i18nMod from '../../i18n.js';

const safeExport = (/** @type {any} */ mod, /** @type {string} */ key) => {
  try {
    return mod?.[key];
  } catch {
    return undefined;
  }
};
const t = (/** @type {any[]} */ ...args) => safeExport(i18nMod, 't')(...args);
import { KibotoEventBus } from '../../event-bus.js';
import { DockManager } from './dock-manager.js';
import { bringToFront } from './window-drag.js';
import { APP_VIEWS, appById, canonicalAppId, movedTo } from '../../app-registry.js';
import { canOpen, currentUser } from '../../route-access.js';
import { ROUTES } from '../../router.js';
import { warmNotifCenter } from './notifications.js';

/** A dock entry for an app of the registry: its name and icon come from app-registry.js, its
 *  launcher (with the arguments a restore passes) stays here. */
function registered(id, own) {
  const entry = appById(id);
  return { id, icon: entry.icon, getTitle: entry.title, ...own };
}

/** File Explorer's window, at a folder or as it was. */
function openFm(path = null) {
  if (typeof window.openFileManager === 'function') {
    return window.openFileManager(path);
  } else {
    const fmWin = document.getElementById('file-manager-window');
    if (fmWin) {
      if (window.DockManager && !window.DockManager.windows['fm']?.el) {
        window.DockManager.register('fm', fmWin, '#i-storage', appById('fm').title(), false);
      }
      if (window.DockManager) window.DockManager.restore('fm');
      KibotoEventBus.emit('window:open', { id: 'file-manager-window', path: path || undefined });
    } else {
      document.getElementById('fm-desktop-icon')?.click();
    }
  }
}

export const APP_TEXT_PARTS = {
  videos: 'videos',
  music: 'music',
  photos: 'photos',
  notes: 'notes',
  contacts: 'contacts',
  papers: 'papers',
  docs: 'docs',
  calendar: 'calendar',
  editor: 'editor',
  vm: 'vms',
  monitor: 'monitor',
  'security-hub': 'security',
  sync: 'sync',
  terminal: 'terminal',
  cameras: 'cams',
  myapps: 'myapps',
  activity: 'activity',
  jobs: 'jobs',
  'drive-health': 'drives',
  containers: 'apps',
  management: 'settings',
  kib: 'kib',
  console: 'front',
  boxes: 'boxv',
  netboot: 'netboot',
  'drives/damaged': 'dmgfiles',
  fm: 'files',
  recycle: 'files',
};

const EXTRA_PREFETCH_LOADERS = {
  jobs: () => import('../jobs-app.js'),
  boxes: () => import('../boxes/boxes-app.js'),
  netboot: () => import('../netboot/netboot-app.js'),
  'drives/damaged': () => import('../damaged-files.js'),
};

function normalizeWarmId(id) {
  if (!id) return '';
  if (id === 'file-manager-window' || id === 'files' || id === 'recycle' || id === 'rb-desktop-icon') {
    return 'fm';
  }
  if (id === 'kib-window' || id === 'ask') return 'kib';
  if (id === 'management-window') return 'management';
  if (id === 'containers-manager-window' || id === 'apps') return 'containers';
  if (id === 'vm-manager-window' || id === 'vms') return 'vm';
  if (id === 'vms/netboot') return 'netboot';
  if (id === 'apps/map') return 'netmap';
  if (id === 'drives/damaged') return 'drives/damaged';
  return canonicalAppId(id);
}

/**
 * Warms an app's locale part (`loadTexts`) and read-only SWR metadata (via dynamic `app-swr.js`)
 * gated on active auth and `canOpen(route, currentUser())`. Never statically imports `app-swr.js`.
 * @param {string} id
 */
export function warmAppExtras(id) {
  if (
    typeof document !== 'undefined' &&
    (document.documentElement?.classList?.contains('is-desktop-locked') ||
      document.body?.classList?.contains('desktop-locked'))
  ) {
    return undefined;
  }
  const key = normalizeWarmId(id);
  if (!key) return undefined;
  const entry = appById(key);
  const user = currentUser();
  if (entry?.route && !canOpen(entry.route, user)) return undefined;
  const part = KNOWN_APPS[key]?.textsPart || APP_TEXT_PARTS[key] || APP_TEXT_PARTS[id];
  if (part) safeExport(i18nMod, 'warmTexts')?.(part);
  if (
    typeof document !== 'undefined' &&
    Boolean(user) &&
    !document.documentElement?.classList?.contains('auth-required') &&
    !document.documentElement?.classList?.contains('is-desktop-locked') &&
    !document.body?.classList?.contains('desktop-locked') &&
    !document.body?.classList?.contains('lcd-direct') &&
    !document.body?.classList?.contains('vm-console-direct') &&
    Boolean(safeExport(apiMod, 'auth')?.hasToken?.())
  ) {
    return import('../../app-swr.js').then((m) => m.warmAppData(key)).catch(() => false);
  }
  return undefined;
}

const _appChunkCache = {};
const lazyApp = (id, load, open) =>
  registered(id, {
    load,
    textsPart: APP_TEXT_PARTS[id] || '',
    launch: (opts = undefined) =>
      load()
        .then((m) => open(m, opts))
        .catch((err) => console.error(`Could not open ${id}:`, err)),
  });

/** Read-only chunk + locale + SWR prefetch for lazy KNOWN_APPS entries; never opens windows. */
export function prefetchKnownApp(id) {
  if (
    typeof document !== 'undefined' &&
    (document.documentElement?.classList?.contains('is-desktop-locked') ||
      document.body?.classList?.contains('desktop-locked'))
  ) {
    return undefined;
  }
  const key = normalizeWarmId(id);
  const entry = appById(key);
  const user = currentUser();
  if (entry?.route && !canOpen(entry.route, user)) return undefined;
  const load = KNOWN_APPS[key]?.load || KNOWN_APPS[id]?.load || EXTRA_PREFETCH_LOADERS[key];
  warmAppExtras(key);
  if (typeof load !== 'function') return undefined;
  if (!_appChunkCache[key]) {
    _appChunkCache[key] = Promise.resolve()
      .then(() => load())
      .catch(() => {
        delete _appChunkCache[key];
      });
  }
  return _appChunkCache[key];
}

export const KNOWN_APPS = {
  fm: registered('fm', {
    launch: openFm,
  }),
  management: registered('management', {
    launch: (pane = null) => {
      if (typeof window.openManagementWindow === 'function') {
        return window.openManagementWindow(pane === 'hub' ? null : pane);
      }
      document.getElementById('management-desktop-icon')?.click();
      return undefined;
    },
  }),
  // the Front screen app (front-screen-app.js, frontcv-a), loaded on first use; the screen itself
  // (?mode=lcd) still shows the old window
  console: lazyApp(
    'console',
    () => import('../front-screen-app.js'),
    (m, opts) => m.openFrontScreenApp(opts && typeof opts === 'object' ? opts : {})
  ),
  // Drive Health: its window registers as 'drive-health'; a pin stored as 'smart' reads as this one
  'drive-health': registered('drive-health', {
    launch: (devName = null) => KibotoEventBus.emit('modal:smart:open', devName),
  }),
  'container-inspector': {
    id: 'container-inspector',
    icon: '#i-chip',
    getTitle: () => t('dock.container_inspector', 'Container Inspector'),
    fromClosed: false, // it shows one container: nothing to open once closed, so it is not pinned
    // The inspector's module loads on first use (it is not part of the first load), so the window
    // global it sets may not exist yet: import it here. Returns the promise so a restore can wait.
    launch: (data = null) => {
      if (!data || !data.cid) return Promise.resolve();
      return import('../container-modal.js')
        .then((m) => m.openContainerInspector(data.cid, data.cname))
        .catch((err) => console.error('Could not open the container inspector:', err));
    },
  },
  containers: registered('containers', {
    launch: () => {
      const fn = window.openContainersManager || window.openContainersWindow;
      if (typeof fn === 'function') return fn();
      const cWin = document.getElementById('containers-manager-window');
      if (!cWin) return document.getElementById('containers-desktop-icon')?.click();
      if (window.DockManager && !window.DockManager.windows['containers']?.el) {
        window.DockManager.register('containers', cWin, '#i-chip', appById('containers').title(), false);
      }
      window.DockManager?.restore('containers');
      KibotoEventBus.emit('window:open', { id: 'containers-manager-window' });
    },
  }),
  vm: registered('vm', {
    launch: () => {
      if (typeof window.openVmManager === 'function') return window.openVmManager();
      const vmWin = document.getElementById('vm-manager-window');
      if (!vmWin) return document.getElementById('vm-desktop-icon')?.click();
      if (window.DockManager && !window.DockManager.windows['vm']?.el) {
        window.DockManager.register('vm', vmWin, '#i-vm', appById('vm').title(), false);
      }
      window.DockManager?.restore('vm');
      KibotoEventBus.emit('window:open', { id: 'vm-manager-window' });
    },
  }),
  // A virtual machine's screen and its remote desktop: each shows one machine, so a reload reopens it
  // with the machine it showed (window-state.js saves {vmId, vmName}). A machine that is stopped or
  // gone shows what opening it from Virtual Machines shows.
  'vm-console': {
    id: 'vm-console',
    icon: '#i-vm',
    getTitle: () => t('vm.console', 'Console'),
    fromClosed: false,
    launch: (data = null) => {
      if (!data || !data.vmId) return Promise.resolve();
      return import('../vm-manager.js')
        .then((m) => {
          m.initVmManager();
          m.openVmConsole(data.vmId, data.vmName || data.vmId, 'gui');
        })
        .catch((err) => console.error('Could not open the console:', err));
    },
  },
  'vm-rdp': {
    id: 'vm-rdp',
    icon: '#i-vm',
    getTitle: () => t('vmrdp.button', 'Remote desktop (RDP)'),
    fromClosed: false,
    // only its sign-in form comes back: connecting again waits for the person
    launch: (data = null) => {
      if (!data || !data.vmId) return Promise.resolve();
      return import('../vm/remote-desktop.js')
        .then((m) => m.openRemoteDesktop({ id: data.vmId, name: data.vmName || data.vmId }))
        .catch((err) => console.error('Could not open the remote desktop:', err));
    },
  },
  // Disc images of Virtual Machines: once a window of its own, now a page of the VM window (a window
  // list saved before still brings it back there)
  'vm-iso-manager': {
    id: 'vm-iso-manager',
    icon: '#i-vm',
    getTitle: () => t('vmcv.discs', 'Disc images'),
    fromClosed: false, // it opens from Virtual Machines, which is the pin
    launch: () =>
      import('../vm-manager.js')
        .then((m) => {
          m.initVmManager();
          return m.openIsoManagerModal('catalog');
        })
        .catch((err) => console.error('Could not open Disc images:', err)),
  },
  'app-deploy': {
    id: 'app-deploy',
    icon: '#i-chip',
    getTitle: () => t('dock.app_deploy', 'App Deployment'),
    fromClosed: false, // one install in progress: nothing to open once closed
    launch: () => {
      const overlay = document.getElementById('app-deploy-modal-overlay');
      const win = document.getElementById('app-deploy-modal-window');
      if (overlay) {
        if (DockManager) DockManager.restore('app-deploy');
        if (win) bringToFront(win);
      }
    },
  },
  notif: registered('notif', {
    load: warmNotifCenter,
    launch: () => {
      const panel = document.getElementById('notif-center-panel');
      if (panel && (panel.style.display === 'none' || panel.style.display === '')) {
        if (window.toggleNotificationCenter) window.toggleNotificationCenter();
      }
    },
  }),
  'notif-settings': {
    id: 'notif-settings',
    icon: '#i-bell',
    getTitle: () => t('dock.notifications', 'Notifications'),
    fromClosed: false,
    load: () => import('../notif-center/settings.js'),
    launch: (q) =>
      KNOWN_APPS['notif-settings']
        .load()
        .then((m) => m.openNotifSettings(typeof q === 'string' ? q : ''))
        .catch((err) => console.error('Could not open the notification settings:', err)),
  },
  'cloud-remote': {
    id: 'cloud-remote',
    icon: '#i-cloud',
    getTitle: () => t('dock.cloud_remotes', 'Cloud Remotes'),
    launch: () => {
      if (typeof window.openNewCloudRemoteModal === 'function') {
        window.openNewCloudRemoteModal();
        return;
      }
      const crOverlay = document.getElementById('modal-new-cloud-remote');
      const crWin = document.getElementById('cloud-remote-window');
      if (crOverlay && window.DockManager) {
        window.DockManager.restore('cloud-remote');
        if (crWin) bringToFront(crWin);
      } else {
        // a pin opened before Storage's code has loaded: the page that lists the cloud drives and
        // connects one (it did nothing before)
        window.openManagementSection?.('mgmt-pane-storage-remotes');
      }
    },
  },
  myapps: lazyApp(
    'myapps',
    () => import('../my-apps.js'),
    (m) => m.openMyApps()
  ),
  photos: lazyApp(
    'photos',
    () => import('../photos-app/photos-app.js'),
    (m, opts) => m.openPhotos(opts || {})
  ),
  videos: lazyApp(
    'videos',
    () => import('../videos/videos-app.js'),
    (m) => m.openVideosApp()
  ),
  music: lazyApp(
    'music',
    () => import('../music-app/music-app.js'),
    (m, opts) => m.openMusicApp(opts || {})
  ),
  terminal: lazyApp(
    'terminal',
    () => import('../terminal-app/terminal-app.js'),
    (m, opts) => m.openTerminalApp(opts ?? null)
  ),
  monitor: lazyApp(
    'monitor',
    () => import('../monitor-app/monitor-app.js'),
    (m, opts) => m.openMonitorApp(opts ?? null)
  ),
  'security-hub': lazyApp(
    'security-hub',
    () => import('../security-app/security-app.js'),
    (m, opts) => m.openSecurityApp(opts ?? null)
  ),
  contacts: lazyApp(
    'contacts',
    () => import('../contacts-app/contacts-app.js'),
    (m, opts) => m.openContactsApp(opts ?? null)
  ),
  notes: lazyApp(
    'notes',
    () => import('../notes-app/notes-app.js'),
    (m, opts) => m.openNotesApp(opts ?? null)
  ),
  papers: lazyApp(
    'papers',
    () => import('../papers-app/papers-app.js'),
    (m, opts) => m.openPapersApp(opts ?? null)
  ),
  sync: lazyApp(
    'sync',
    () => import('../sync-app/sync-app.js'),
    (m, opts) => m.openSyncApp(opts ?? null)
  ),
  docs: lazyApp(
    'docs',
    () => import('../docs-app/docs-app.js'),
    (m, opts) => m.openDocsApp(opts ?? null)
  ),
  editor: lazyApp(
    'editor',
    () => import('../editor-app/editor-app.js'),
    (m, opts) => m.openEditorApp(opts ?? null)
  ),
  activity: lazyApp(
    'activity',
    () => import('../activity-app.js'),
    (m, opts) => m.openActivityApp(opts || {})
  ),
  calendar: lazyApp(
    'calendar',
    () => import('../calendar-app/calendar-app.js'),
    (m, opts) => m.openCalendarApp(opts || {})
  ),
  cameras: lazyApp(
    'cameras',
    () => import('../cameras-app.js'),
    (m, opts) => m.openCamerasApp(opts ?? null)
  ),
  // the Jobs app (jobs-app.js, loaded on first use) through the ⇅ panel's first-load global
  jobs: registered('jobs', {
    launch: () => /** @type {any} */ (window).openJobsCentre?.({ app: true }),
  }),
  kib: registered('kib', {
    launch: () => {
      const openKib = /** @type {any} */ (window).openKibWindow;
      if (typeof openKib === 'function') {
        openKib('mgmt-pane-ai-chat'); // Kib is its own window (AI decision 1)
      } else if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-sec-ai-rag', 'mgmt-pane-ai-rag');
      } else {
        document.getElementById('management-desktop-icon')?.click();
      }
    },
  }),
};

// A desktop icon (data-action="open-app", dom-actions.js), Spotlight and later Start open an app as
// the dock does; a tool or Settings place of the registry without a dock launcher opens by its route
// (`view`: one of the app's views, a search result of its own: app-registry.js APP_VIEWS; an old id that
// is now a view inside another app opens that app there: VIEW_ALIASES)
KibotoEventBus.on?.('app:open', (/** @type {{id?: string, view?: string, arg?: any}} */ d) => {
  const moved = movedTo(d?.id || '');
  if (moved) return openAt(moved.app, moved.view, d?.id);
  const id = canonicalAppId(d?.id || ''); // a desktop shortcut saved with an older id
  if (d?.view) return openAt(id, d.view);
  const app = /** @type {Record<string, {launch?: (arg?: any) => any}>} */ (KNOWN_APPS)[id];
  if (app?.launch) return app.launch(d?.arg);
  const route = appById(id)?.route;
  if (route && ROUTES[route]) ROUTES[route]();
});

/**
 * Opens an app at one of its views when this person may open both: the view's gate (the check Start's
 * search makes) and the app's. Otherwise a short message says so, never a blank window. A view the
 * app does not know opens the app as it is.
 * @param {string} id
 * @param {string} view
 * @param {string} [was] the old id that was opened, for the message when the view has no entry
 */
function openAt(id, view, was = '') {
  const entry = APP_VIEWS.find((v) => v.app === id && v.view === view);
  const user = currentUser();
  if (!canOpen(entry?.route || '', user) || !canOpen(appById(id)?.route || '', user)) {
    const name = entry ? entry.title() : was || view;
    const where = appById(id)?.title() || id;
    return import('../start/start-model.js')
      .then((m) => import('../../toast.js').then((tm) => tm.showToast(m.movedClosedText(name, where), 'info')))
      .catch((err) => console.error('Could not say why it did not open:', err));
  }
  return import('./app-view-openers.js').then(({ APP_VIEW_OPENERS }) => {
    const atView = /** @type {Record<string, Record<string, () => any>>} */ (APP_VIEW_OPENERS)[id]?.[view];
    if (atView) return atView();
    return /** @type {Record<string, {launch?: () => any}>} */ (KNOWN_APPS)[id]?.launch?.();
  });
}

// Someone who doesn't manage every app gets My apps in their dock once an app is shared with them
KibotoEventBus.on?.('session:user', (user) => {
  const scopes = user?.scopes || [];
  if (
    !user ||
    scopes.some((s) => ['*', '*:read', 'system:view', 'system:config'].includes(s) || s.startsWith('containers:'))
  )
    return;
  KNOWN_APPS.myapps
    .load()
    .then((m) => m.offerMyApps())
    .catch(() => {});
});

// Photos goes in everyone's dock once (guests and helpers aside); taking it out keeps it out on this browser
KibotoEventBus.on?.('session:user', (user) => {
  if (!user || user.role_id === 'guest' || user.role_id === 'helper') return;
  try {
    if (localStorage.getItem('kiboto_photos_offered_v1')) return; // gitleaks:allow (a storage key name)
    localStorage.setItem('kiboto_photos_offered_v1', '1'); // gitleaks:allow (a storage key name)
  } catch {
    return;
  }
  DockManager.pinApp?.('photos');
});

// Videos is an app of its own in the dock: pinned once in each browser; unpinning it is kept
const VIDEOS_OFFERED_KEY = 'kiboto_videos_offered_v1'; // gitleaks:allow (a storage key name)
KibotoEventBus.on?.('session:user', (user) => {
  const scopes = user?.scopes || [];
  if (user?.role_id === 'helper') return; // the server refuses helpers Videos (mkt-g)
  if (!scopes.some((s) => s === '*' || s === 'system:view' || s.startsWith('shares:') || s.startsWith('storage:')))
    return;
  try {
    if (localStorage.getItem(VIDEOS_OFFERED_KEY)) return;
    localStorage.setItem(VIDEOS_OFFERED_KEY, '1');
  } catch {
    return;
  }
  DockManager.pinApp('videos');
});

/** Whether the dock can keep this window as a pin: only what opens again from closed. A window that
 *  shows one thing (a container, a virtual machine's screen, a dialog) disappeared from the dock once
 *  closed and left a pin that did nothing. */
export function canPin(id) {
  const app = /** @type {Record<string, {fromClosed?: boolean}>} */ (KNOWN_APPS)[canonicalAppId(id)];
  return Boolean(app) && app.fromClosed !== false;
}

export function toggleFmWindowSwitcher(anchorEl, fmWindows = []) {
  let popover = document.getElementById('dock-fm-switcher');
  if (popover) {
    popover.remove();
    return;
  }
  if (!fmWindows.length) return;

  popover = document.createElement('div');
  popover.id = 'dock-fm-switcher';
  popover.className = 'dock-switcher-popover glassmorphic-panel';

  const header = document.createElement('div');
  header.className = 'dock-switcher-header';
  header.innerHTML = `
    <span>${t('dock.switcher_title', 'Files windows')} (${fmWindows.length})</span>
    <button class="win-btn close-btn" style="width:14px; height:14px;" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
  `;
  header.querySelector('.close-btn').onclick = () => popover.remove();
  popover.appendChild(header);

  fmWindows.forEach((w) => {
    const item = document.createElement('div');
    const isActive = DockManager.activeId === w.id && !w.minimized;
    item.className = `dock-switcher-item ${isActive ? 'active' : ''}`;
    const winTitle = w.title || t('dock.file_manager', 'Files');
    const folderName = winTitle.includes('(') ? winTitle.split('(')[1].replace(')', '') : winTitle;
    let pathStr = '';
    if (w.el && typeof w.el.querySelector === 'function') {
      const pathInput = w.el.querySelector('.fm-path-input');
      if (pathInput && pathInput.value) pathStr = pathInput.value;
    }

    item.innerHTML = `
      <span class="dock-switcher-icon">📁</span>
      <div class="dock-switcher-info">
        <span class="dock-switcher-name">${escapeHtml(folderName)}</span>
        ${pathStr ? `<span class="dock-switcher-path">${escapeHtml(pathStr)}</span>` : ''}
      </div>
      <button class="dock-switcher-close" title="${t('dock.close_window', 'Close Window')}" data-i18n-title="dock.close_window" aria-label="${t('dock.close_window', 'Close Window')}" data-i18n-aria-label="dock.close_window">✕</button>
    `;

    item.addEventListener('click', (e) => {
      if (/** @type {HTMLElement} */ (e.target).closest('.dock-switcher-close')) return;
      popover.remove();
      DockManager.restore(w.id);
      const innerWin = w.el?.querySelector?.('.file-manager-window') || w.el;
      if (innerWin) bringToFront(innerWin);
    });

    item.querySelector('.dock-switcher-close').addEventListener('click', (e) => {
      e.stopPropagation();
      const closeBtn = w.el?.querySelector?.('.close-btn') || w.el?.querySelector?.('#fm-close');
      if (closeBtn) closeBtn.click();
      else DockManager.closeWindow(w.id);
      popover.remove();
    });

    popover.appendChild(item);
  });

  document.body.appendChild(popover);

  const rect = anchorEl.getBoundingClientRect();
  const popW = 280;
  const popH = popover.offsetHeight || 180;
  let left = rect.left + rect.width / 2 - popW / 2;
  left = Math.max(12, Math.min(window.innerWidth - popW - 12, left));
  let top = rect.top - popH - 12;
  if (top < 10) top = rect.bottom + 12;

  popover.style.left = `${left}px`;
  popover.style.top = `${top}px`;

  const closeOnOutside = (e) => {
    if (!popover.contains(e.target) && !anchorEl.contains(e.target)) {
      popover.remove();
      document.removeEventListener('pointerdown', closeOnOutside);
    }
  };
  setTimeout(() => document.addEventListener('pointerdown', closeOnOutside), 50);
}

export function showDockItemContextMenu(x, y, id, title, isPinned, isRunning, openWindowsList = []) {
  const isApp = id && id !== 'home' && id !== 'notif';
  if (!isApp) return;

  let menu = document.getElementById('dock-item-ctx-menu');
  if (!menu) {
    menu = document.createElement('div');
    menu.id = 'dock-item-ctx-menu';
    menu.className = 'os-context-menu dock-context-menu';
    document.body.appendChild(menu);
  }

  const pinLabel = isPinned ? t('dock.unpin', 'Unpin from Dock') : t('dock.pin', 'Pin to Dock');
  const pinIcon = isPinned ? '📌' : '📍';
  const openLabel = t('dock.open_app', 'Open');
  const closeLabel = t('dock.close_window', 'Close Window');
  const isFmApp = id === 'fm' || (id && id.startsWith('fm-')) || (id && id.startsWith('file-manager-window'));

  // a pin is offered only for what opens again from closed; one already there can always go. Every
  // File Explorer window pins File Explorer.
  const pinId = isFmApp ? 'fm' : id;
  let html =
    isPinned || canPin(pinId)
      ? `
    <div class="ctx-item" id="dock-ctx-pin">
      <span class="cxm-ico">${pinIcon}</span>
      <span>${escapeHtml(pinLabel)}</span>
    </div>
  `
      : '';

  if (isFmApp) {
    html += `
      <div class="ctx-item" id="dock-ctx-new-window">
        <span class="cxm-ico">🪟</span>
        <span>${escapeHtml(t('fm.new_window', 'New window (Ctrl+Alt+N)'))}</span>
      </div>
    `;

    if (openWindowsList && openWindowsList.length > 0) {
      html += `<div class="cxm-sep"></div>`;
      html += `<div class="cxm-head">${escapeHtml(t('dock.open_windows', 'Open Windows'))}</div>`;
      openWindowsList.forEach((w) => {
        const wTitle = w.title || t('dock.file_manager', 'Files');
        const isCurrentActive = DockManager.activeId === w.id;
        html += `
          <div class="ctx-item dock-ctx-fm-win cxm-row" data-win-id="${escapeHtml(w.id)}">
            <div class="cxm-row-main">
              <span class="cxm-ico-plain">📁</span>
              <span class="cxm-ellipsis">${escapeHtml(wTitle)}</span>
            </div>
            ${isCurrentActive ? `<span class="cxm-check">✓</span>` : ''}
            <button type="button" class="dock-ctx-fm-close" data-close-win="${escapeHtml(w.id)}" title="${escapeHtml(t('fmw.close_this_window', 'Close this window'))}" data-i18n-title="fmw.close_this_window" aria-label="${escapeHtml(t('fmw.close_named_window', 'Close {name}', { name: wTitle }))}">✕</button>
          </div>
        `;
      });
      html += `<div class="cxm-sep"></div>`;
      html += `
        <div class="ctx-item cxm-crit" id="dock-ctx-close-all">
          <span class="cxm-ico">✕</span>
          <span>${escapeHtml(t('dock.close_all_windows', 'Close All Windows'))}</span>
        </div>
      `;
    } else if (isRunning) {
      html += `
        <div class="ctx-item cxm-crit" id="dock-ctx-close">
          <span class="cxm-ico">✕</span>
          <span>${escapeHtml(closeLabel)}</span>
        </div>
      `;
    } else {
      html += `
        <div class="ctx-item cxm-ok" id="dock-ctx-open">
          <span class="cxm-ico">▶</span>
          <span>${escapeHtml(openLabel)}</span>
        </div>
      `;
    }
  } else {
    if (isRunning) {
      html += `
        <div class="ctx-item cxm-crit" id="dock-ctx-close">
          <span class="cxm-ico">✕</span>
          <span>${escapeHtml(closeLabel)}</span>
        </div>
      `;
    } else {
      html += `
        <div class="ctx-item cxm-ok" id="dock-ctx-open">
          <span class="cxm-ico">▶</span>
          <span>${escapeHtml(openLabel)}</span>
        </div>
      `;
    }
  }

  menu.innerHTML = html;
  menu.style.display = 'block';
  const menuW = 180;
  const menuH = menu.offsetHeight || 90;
  const left = Math.max(10, Math.min(window.innerWidth - menuW - 10, x - menuW / 2));
  const top = Math.max(10, Math.min(window.innerHeight - menuH - 60, y - menuH - 8));
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;

  const hideMenu = (ev) => {
    if (ev && ev.target && ev.target.closest('#dock-item-ctx-menu')) return;
    menu.style.display = 'none';
    document.removeEventListener('pointerdown', hideMenu);
    document.removeEventListener('click', hideMenu);
  };
  setTimeout(() => {
    document.addEventListener('pointerdown', hideMenu);
    document.addEventListener('click', hideMenu);
  }, 100);

  document.getElementById('dock-ctx-pin')?.addEventListener('click', (e) => {
    e.stopPropagation();
    DockManager.togglePin(pinId);
    hideMenu();
  });

  document.getElementById('dock-ctx-new-window')?.addEventListener('click', (e) => {
    e.stopPropagation();
    if (typeof window.openNewFileManagerWindow === 'function') {
      window.openNewFileManagerWindow();
    }
    hideMenu();
  });

  // each window has its own ✕: closing one leaves the others open
  document.querySelectorAll('.dock-ctx-fm-close').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      DockManager.closeWindow(/** @type {HTMLElement} */ (btn).dataset.closeWin);
      hideMenu();
    });
  });

  document.querySelectorAll('.dock-ctx-fm-win').forEach((el) => {
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      const winId = el.dataset.winId;
      if (winId && DockManager.windows[winId]) {
        DockManager.restore(winId);
        const winEl = DockManager.windows[winId]?.el;
        const innerWin = winEl?.querySelector?.('.file-manager-window') || winEl;
        if (innerWin) bringToFront(innerWin);
      }
      hideMenu();
    });
  });

  document.getElementById('dock-ctx-close-all')?.addEventListener('click', (e) => {
    e.stopPropagation();
    if (typeof window.closeAllFileManagerWindows === 'function') {
      window.closeAllFileManagerWindows();
    } else {
      openWindowsList.forEach((w) => DockManager.closeWindow(w.id));
    }
    hideMenu();
  });

  document.getElementById('dock-ctx-close')?.addEventListener('click', (e) => {
    e.stopPropagation();
    DockManager.closeWindow(id);
    hideMenu();
  });

  document.getElementById('dock-ctx-open')?.addEventListener('click', (e) => {
    e.stopPropagation();
    if (KNOWN_APPS[id]?.launch) {
      KNOWN_APPS[id].launch();
    }
    hideMenu();
  });
}
