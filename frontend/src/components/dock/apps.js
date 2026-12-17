// The apps the dock knows, the File Explorer window switcher and the dock item menu.
// Part of dock.js, split out by ARC-5.

import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { DockManager } from './dock-manager.js';
import { bringToFront } from './window-drag.js';
import { APP_VIEWS, appById, canonicalAppId, movedTo } from '../../app-registry.js';
import { canOpen, currentUser } from '../../route-access.js';
import { showToast } from '../../toast.js';
import { ROUTES } from '../../router.js';

/** A dock entry for an app of the registry: its name and icon come from app-registry.js, its
 *  launcher (with the arguments a restore passes) stays here. */
function registered(id, own) {
  const entry = appById(id);
  return { id, icon: entry.icon, getTitle: entry.title, ...own };
}

/** File Explorer's window, at a folder or as it was. */
function openFm(path = null) {
  if (typeof window.openFileManager === 'function') {
    window.openFileManager(path);
  } else {
    const fmWin = document.getElementById('file-manager-window');
    if (fmWin) {
      if (window.DockManager && !window.DockManager.windows['fm']) {
        window.DockManager.register('fm', fmWin, '#i-storage', appById('fm').title(), false);
      }
      if (window.DockManager) window.DockManager.restore('fm');
      KibotoEventBus.emit('window:open', { id: 'file-manager-window', path: path || undefined });
    } else {
      document.getElementById('fm-desktop-icon')?.click();
    }
  }
}

export const KNOWN_APPS = {
  fm: registered('fm', {
    launch: openFm,
  }),
  management: registered('management', {
    launch: (pane = null) => {
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow(pane === 'hub' ? null : pane);
      } else {
        document.getElementById('management-desktop-icon')?.click();
      }
    },
  }),
  // the Front screen app (front-screen-app.js, frontcv-a), loaded on first use; the screen itself
  // (?mode=lcd) still shows the old window
  console: registered('console', {
    launch: (/** @type {any} */ opts = null) =>
      import('../front-screen-app.js')
        .then((m) => m.openFrontScreenApp(opts && typeof opts === 'object' ? opts : {}))
        .catch((err) => console.error('Could not open Front screen:', err)),
  }),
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
      if (typeof window.openContainersManager === 'function') {
        window.openContainersManager();
      } else if (typeof window.openContainersWindow === 'function') {
        window.openContainersWindow();
      } else {
        const cWin = document.getElementById('containers-manager-window');
        if (cWin) {
          if (window.DockManager && !window.DockManager.windows['containers']) {
            window.DockManager.register('containers', cWin, '#i-chip', appById('containers').title(), false);
          }
          if (window.DockManager) window.DockManager.restore('containers');
          KibotoEventBus.emit('window:open', { id: 'containers-manager-window' });
        } else {
          document.getElementById('containers-desktop-icon')?.click();
        }
      }
    },
  }),
  vm: registered('vm', {
    launch: () => {
      if (typeof window.openVmManager === 'function') {
        window.openVmManager();
      } else {
        const vmWin = document.getElementById('vm-manager-window');
        if (vmWin) {
          if (window.DockManager && !window.DockManager.windows['vm']) {
            window.DockManager.register('vm', vmWin, '#i-vm', appById('vm').title(), false);
          }
          if (window.DockManager) window.DockManager.restore('vm');
          KibotoEventBus.emit('window:open', { id: 'vm-manager-window' });
        } else {
          document.getElementById('vm-desktop-icon')?.click();
        }
      }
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
    launch: () => {
      const panel = document.getElementById('notif-center-panel');
      if (panel && (panel.style.display === 'none' || panel.style.display === '')) {
        if (window.toggleNotificationCenter) window.toggleNotificationCenter();
      }
    },
  }),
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
  myapps: registered('myapps', {
    // the apps shared with this person (ADR 0010); its module loads on first use
    launch: () =>
      import('../my-apps.js').then((m) => m.openMyApps()).catch((err) => console.error('Could not open My apps:', err)),
  }),
  photos: registered('photos', {
    // the Photos app (from Kib's photo index); its module loads on first use
    launch: (opts = {}) =>
      import('../photos-app/photos-app.js')
        .then((m) => m.openPhotos(opts || {}))
        .catch((err) => console.error('Could not open Photos:', err)),
  }),
  videos: registered('videos', {
    // the video player as an app of its own; its module loads on first use
    launch: () =>
      import('../videos/videos-app.js')
        .then((m) => m.openVideosApp())
        .catch((err) => console.error('Could not open Videos:', err)),
  }),
  terminal: registered('terminal', {
    launch: (opts = null) =>
      import('../terminal-app/terminal-app.js')
        .then((m) => m.openTerminalApp(opts))
        .catch((err) => console.error('Could not open Terminal:', err)),
  }),
  monitor: registered('monitor', {
    launch: (opts = null) =>
      import('../monitor-app/monitor-app.js')
        .then((m) => m.openMonitorApp(opts))
        .catch((err) => console.error('Could not open Monitor:', err)),
  }),
  'security-hub': registered('security-hub', {
    launch: (opts = null) =>
      import('../security-app/security-app.js')
        .then((m) => m.openSecurityApp(opts))
        .catch((err) => console.error('Could not open Security:', err)),
  }),
  contacts: registered('contacts', {
    launch: () =>
      import('../contacts-app/contacts-app.js')
        .then((m) => m.openContactsApp())
        .catch((err) => console.error('Could not open Contacts:', err)),
  }),
  notes: registered('notes', {
    launch: () =>
      import('../notes-app/notes-app.js')
        .then((m) => m.openNotesApp())
        .catch((err) => console.error('Could not open Notes:', err)),
  }),
  papers: registered('papers', {
    launch: () =>
      import('../papers-app/papers-app.js')
        .then((m) => m.openPapersApp())
        .catch((err) => console.error('Could not open Papers:', err)),
  }),
  sync: registered('sync', {
    launch: (opts = null) =>
      import('../sync-app/sync-app.js')
        .then((m) => m.openSyncApp(opts))
        .catch((err) => console.error('Could not open Sync:', err)),
  }),
  docs: registered('docs', {
    launch: (opts = null) =>
      import('../docs-app/docs-app.js')
        .then((m) => m.openDocsApp(opts))
        .catch((err) => console.error('Could not open Docs:', err)),
  }),
  editor: registered('editor', {
    launch: (opts = null) =>
      import('../editor-app/editor-app.js')
        .then((m) => m.openEditorApp(opts))
        .catch((err) => console.error('Could not open Editor:', err)),
  }),
  activity: registered('activity', {
    // sign-ins and changes: everyone's own, the household's for administrators and Auditors. In
    // Spotlight and Settings → Security; on nobody's desktop or dock until they put it there
    launch: (opts = {}) =>
      import('../activity-app.js')
        .then((m) => m.openActivityApp(opts || {}))
        .catch((err) => console.error('Could not open Activity:', err)),
  }),
  calendar: registered('calendar', {
    // Calendar, its own app since D2 (it was a Settings page); its module loads on first use
    launch: (opts = {}) =>
      import('../calendar-app/calendar-app.js')
        .then((m) => m.openCalendarApp(opts || {}))
        .catch((err) => console.error('Could not open Calendar:', err)),
  }),
  // Cameras on Frigate (mkt-n); its module loads on first use
  cameras: registered('cameras', {
    launch: () =>
      import('../cameras-app.js')
        .then((m) => m.openCamerasApp())
        .catch((err) => console.error('Could not open Cameras:', err)),
  }),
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

/** The views an app opens at (app-registry.js APP_VIEWS: Start's search lists each as a result of its
 *  own), by app and view; each opens as the app's own way to it does. */
export const APP_VIEW_OPENERS = {
  // the Notification Center's own Settings (notifcv-a): the sliders in the bell's panel
  notif: {
    settings: () =>
      import('../notif-center/settings.js')
        .then((m) => m.openNotifSettings())
        .catch((err) => console.error('Could not open the notification settings:', err)),
  },
  fm: {
    // the links the person made: Files at its page Shared by me (filescv-d), as its side panel opens it
    'shared-links': () => {
      openFm();
      return import('../shared-links.js')
        .then((m) => m.openSharedLinks())
        .catch((err) => console.error('Could not open the shared links:', err));
    },
    // Free up space (D3): File Explorer, with its duplicate files over it, as its side panel opens them
    'free-space': () => {
      openFm();
      return import('../fm-free-space.js')
        .then((m) => m.openFreeSpace())
        .catch((err) => console.error('Could not open Free up space:', err));
    },
    // Files' own Settings (filesui-c): Files, with its Settings over it, as the toolbar's gear opens them
    settings: () => {
      openFm();
      return import('../file-manager.js')
        .then((m) => m.openFilesSettings())
        .catch((err) => console.error('Could not open Files settings:', err));
    },
    // the Recycle Bin (filesui-b): Files at the bin, as its sidebar place opens it
    bin: () => /** @type {any} */ (window).openRecycleBin?.(),
    // Earlier versions (D4): File Explorer at the person's own folder, its earlier versions over it
    versions: () =>
      import('../snapshot-browser.js')
        .then((m) => m.openOwnVersionsInFiles(openFm))
        .catch((err) => console.error('Could not open the earlier versions:', err)),
  },
  jobs: {
    // the copies, moves and uploads: the ⇅ panel on the person's own running work, as File Explorer's button opens it
    transfers: () => /** @type {any} */ (window).openJobsCentre?.({ tab: 'now', scope: 'mine' }),
  },
  // the apps' own Settings, from Settings' search and Start's (settings-extra.js APP_SETTINGS)
  containers: { settings: () => /** @type {any} */ (window).openContainersManager?.({ view: 'settings' }) },
  photos: {
    settings: () =>
      import('../photos-app/photos-app.js')
        .then((m) => m.openPhotos({ settings: 'me' }))
        .catch((err) => console.error('Could not open Photo settings:', err)),
  },
  videos: {
    settings: () =>
      import('../videos/videos-app.js')
        .then((m) => m.openVideosApp({ settings: true }))
        .catch((err) => console.error('Could not open Video settings:', err)),
  },
  'drive-health': { settings: () => KibotoEventBus.emit('modal:smart:open', { view: 'settings' }) },
  // their settings left Settings for the apps (setui-b): the gear in each window
  vm: {
    settings: () =>
      import('../vm-manager.js')
        .then((m) => m.openVmManagerSettings())
        .catch((err) => console.error('Could not open the Virtual Machines settings:', err)),
  },
  kib: { settings: () => /** @type {any} */ (window).openKibWindow?.('settings') },
  activity: {
    settings: () =>
      import('../activity-app.js')
        .then((m) => m.openActivityApp({ view: 'settings' }))
        .catch((err) => console.error('Could not open Activity settings:', err)),
  },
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
      .then((m) => showToast(m.movedClosedText(name, where), 'info'))
      .catch((err) => console.error('Could not say why it did not open:', err));
  }
  const atView = /** @type {Record<string, Record<string, () => any>>} */ (APP_VIEW_OPENERS)[id]?.[view];
  if (atView) return atView();
  return /** @type {Record<string, {launch?: () => any}>} */ (KNOWN_APPS)[id]?.launch?.();
}

// Someone who doesn't manage every app gets My apps in their dock once an app is shared with them
KibotoEventBus.on?.('session:user', (user) => {
  const scopes = user?.scopes || [];
  if (
    !user ||
    scopes.some((s) => ['*', '*:read', 'system:view', 'system:config'].includes(s) || s.startsWith('containers:'))
  )
    return;
  import('../my-apps.js').then((m) => m.offerMyApps()).catch(() => {});
});

// Photos goes in everyone's dock once (guests aside); taking it out keeps it out on this browser
KibotoEventBus.on?.('session:user', (user) => {
  if (!user || user.role_id === 'guest') return;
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
