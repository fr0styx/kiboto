/**
 * Kiboto - Desktop Shortcuts & Icon Management Engine
 * Allows users to add, manage, and remove shortcuts for core system apps
 * (Containers, Storage, Activity Monitor, Hardware Profiles, UPS, Settings, Notifications)
 * and custom Web / URL bookmarks directly on their desktop workspace.
 */

const showToast = (msg, type = 'info') => import('../toast.js').then((m) => m.showToast(msg, type)).catch(() => {});
import { escapeHtml } from '../utils.js';
import { KibotoEventBus } from '../event-bus.js';

import { t } from '../i18n.js';
import { canOpen, currentUser, hasScope } from '../route-access.js';
import { APPS } from '../app-registry.js';
import { NO_ACCESS, mark } from '../hide-marks.js';
import { PITCH_X, PITCH_Y, ORIGIN_X, ORIGIN_Y, GRID_MARK, stampGrid } from './dock/icon-grid.js';
export const SHORTCUTS_STORAGE_KEY = 'kiboto_custom_desktop_shortcuts_v1'; // gitleaks:allow (a storage key name)
/** Desktop icons that are no more (setui-c: the Front screen app is in Start and search only): a saved
 *  layout or shortcut list that still names one drops it once. */
export const GONE_ICONS = ['chassis-desktop-icon', 'start-console-desktop-icon'];
export const POSITIONS_STORAGE_KEY = 'kiboto_desktop_icon_positions_v3'; // gitleaks:allow (a storage key name)

export const SYSTEM_SHORTCUTS = [
  {
    id: 'containers-desktop-icon',
    route: 'apps', // route-access.js: who may open the page it leads to
    get name() {
      return t('dock.containers', 'Apps');
    },
    get title() {
      return t('dsc.containers', 'Apps');
    },
    icon: '#i-chip',
    svg: true,
    color: '#33cdb8',
    targetSection: 'mgmt-sec-docker',
    targetPane: 'mgmt-pane-docker',
    badge: 'Docker',
  },
  {
    id: 'storage-desktop-icon',
    route: 'storage',
    get name() {
      return t('mgmt.sidebar_storage', 'Storage'); // the page's name in Settings, like every launcher
    },
    get title() {
      return t('dsc.storage', 'Storage & chassis');
    },
    icon: '#i-storage',
    svg: true,
    color: '#4fd8c4',
    targetSection: 'mgmt-sec-storage',
    targetPane: 'mgmt-pane-storage-topo',
    badge: 'ZFS/Btrfs',
  },
  {
    id: 'network-desktop-icon',
    route: 'network',
    get name() {
      return t('mgmt.sidebar_network', 'Network');
    },
    get title() {
      return t('dsc.network', 'Network & virtual switch');
    },
    icon: '#i-net',
    svg: true,
    color: '#33cdb8',
    targetSection: 'mgmt-sec-network',
    targetPane: 'mgmt-pane-network',
    badge: 'LAN', // names stay names; a tag that is a word is in desktop-shortcut-words.js
  },
  {
    id: 'activity-desktop-icon',
    route: 'performance',
    // Settings' Performance page (live load and history); Activity is the app below
    get name() {
      return t('mgmt.sidebar_activity', 'Performance');
    },
    get title() {
      return t('dsc.activity', 'Performance');
    },
    icon: '#i-bolt',
    svg: true,
    color: '#fbbf24',
    targetSection: 'mgmt-sec-activity',
    targetPane: 'mgmt-pane-metrics',
  },
  {
    // the Activity app (activity-app.js): on nobody's desktop until they add it here
    id: 'activity-app-desktop-icon',
    app: 'activity',
    get name() {
      return t('actapp.title', 'History');
    },
    get title() {
      return t('actapp.title', 'History');
    },
    icon: '#i-activity',
    svg: true,
    color: 'var(--kb-text-accent)',
  },
  {
    id: 'hardware-desktop-icon',
    route: 'hardware',
    get name() {
      return t('mgmt.sidebar_hardware', 'Hardware');
    },
    get title() {
      return t('dsc.hardware', 'Hardware & acoustic profiles');
    },
    icon: '#i-fan',
    svg: true,
    color: '#34d399',
    targetSection: 'mgmt-sec-hardware',
  },
  {
    id: 'ups-desktop-icon',
    route: 'power',
    get name() {
      return t('setb.page_power', 'UPS and power use'); // its page's name in the sidebar (polish-b)
    },
    get title() {
      return t('dsc.ups', 'UPS & Power Integrity');
    },
    icon: '#i-sliders',
    svg: true,
    color: '#a78bfa',
    targetSection: 'mgmt-sec-ups',
    badge: 'NUT',
  },
  {
    id: 'settings-desktop-icon',
    route: 'security',
    // it opens Security (mgmt-sec-system-group's first page)
    get name() {
      return t('mgmt.sidebar_security', 'Security');
    },
    get title() {
      return t('dsc.system', 'System & security');
    },
    icon: '#i-users',
    svg: true,
    color: '#f472b6',
    targetSection: 'mgmt-sec-system-group',
  },
  {
    id: 'notifications-desktop-icon',
    route: 'notifications',
    get name() {
      return t('mgmt.sidebar_notifications', 'Notifications');
    },
    get title() {
      return t('dsc.alerts', 'Notifications & alerts');
    },
    icon: '#i-bell',
    svg: true,
    color: '#f87171',
    targetSection: 'mgmt-sec-system-group',
    targetPane: 'mgmt-pane-notifications',
  },
];

/** Built-in app shortcuts derived from app-registry.js:APPS (deduplicated against SYSTEM_SHORTCUTS). */
function derivedAppShortcuts() {
  const existingIds = new Set(SYSTEM_SHORTCUTS.map((s) => s.id));
  const existingApps = new Set(SYSTEM_SHORTCUTS.map((s) => s.app).filter(Boolean));
  const existingRoutes = new Set(SYSTEM_SHORTCUTS.map((s) => s.route).filter(Boolean));
  return APPS.filter(
    (a) =>
      a.kind === 'app' &&
      a.listed !== false &&
      a.id !== 'console' &&
      a.id !== 'notif' &&
      !existingApps.has(a.id) &&
      (!a.desktopIconId || !existingIds.has(a.desktopIconId)) &&
      (!a.route || !existingRoutes.has(a.route))
  ).map((a) => ({
    id: a.desktopIconId || `app-${a.id}-desktop-icon`,
    app: a.id,
    route: a.route,
    scopes: a.scopes,
    get name() {
      return a.title();
    },
    get title() {
      return a.title();
    },
    icon: a.icon,
    svg: true,
    color: 'var(--kb-text-accent)',
    get desc() {
      return t('dskdesc.app_shortcut', 'Open this app straight from your desktop');
    },
    get badge() {
      return t('dskdesc.b_app', 'App');
    },
  }));
}

/** @returns {Array<Record<string, any>>} */
export function allShortcuts() {
  return [...SYSTEM_SHORTCUTS, ...derivedAppShortcuts()];
}

/** The shortcuts this account may add: only places it can open, by the same gate the pages and
 *  Spotlight use (route-access.js); every one while the account isn't known yet. */
export function offeredShortcuts(user = currentUser()) {
  return allShortcuts().filter((s) => {
    if (s.route && !canOpen(s.route, user)) return false;
    if (user && s.scopes && !s.scopes.some((sc) => hasScope(user.scopes || [], sc))) return false;
    if (user && s.app === 'kib' && !user.ai?.chat) return false;
    if (user && s.app === 'cameras' && !user.cameras) return false;
    return true;
  });
}

export function getCustomShortcuts() {
  try {
    const raw = localStorage.getItem(SHORTCUTS_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch (err) {
    console.warn('[SHORTCUTS] Failed to read stored custom shortcuts:', err);
    return [];
  }
}

export function saveCustomShortcuts(shortcuts) {
  try {
    localStorage.setItem(SHORTCUTS_STORAGE_KEY, JSON.stringify(shortcuts));
  } catch (err) {
    console.warn('[SHORTCUTS] Failed to save custom shortcuts:', err);
  }
}

export function isShortcutActive(id) {
  const builtIn = document.getElementById(id);
  if (
    builtIn &&
    builtIn.style.display !== 'none' &&
    !builtIn.classList.contains('hidden') &&
    !builtIn.classList.contains('custom-desktop-shortcut')
  ) {
    return true;
  }
  const current = getCustomShortcuts();
  return current.some((s) => s.id === id);
}

/**
 * Calculates next available grid slot on desktop to prevent overlapping
 */
export function calculateNextAvailablePosition() {
  const [GRID_X, GRID_Y, OFFSET_X, OFFSET_Y] = [PITCH_X, PITCH_Y, ORIGIN_X, ORIGIN_Y]; // dock/icon-grid.js
  const maxH = typeof window !== 'undefined' ? window.innerHeight : 900;
  const maxRows = Math.max(3, Math.floor((maxH - OFFSET_Y - 70) / GRID_Y));

  // Collect occupied grid slots
  const occupied = new Set();

  // 1. Inspect all desktop icon elements currently rendered in the DOM
  if (typeof document !== 'undefined') {
    document.querySelectorAll('.chassis-hero-box').forEach((el) => {
      if (el.style.display !== 'none' && !el.classList.contains('hidden')) {
        let leftVal = parseFloat(el.style.left);
        let topVal = parseFloat(el.style.top);
        if (isNaN(leftVal) || isNaN(topVal)) {
          const r = el.getBoundingClientRect();
          if (r.width > 0 && r.height > 0 && r.left >= 0 && r.top >= 0) {
            leftVal = r.left;
            topVal = r.top;
          }
        }
        if (!isNaN(leftVal) && !isNaN(topVal)) {
          const col = Math.round((leftVal - OFFSET_X) / GRID_X);
          const row = Math.round((topVal - OFFSET_Y) / GRID_Y);
          occupied.add(`${col},${row}`);
        }
      }
    });
  }

  // 2. Default built-in icons fallback if elements exist in DOM but styles are not yet computed
  const defaultConfigs = [
    { id: 'management-desktop-icon', col: 0, row: 0 },
    { id: 'containers-desktop-icon', col: 0, row: 1 },
    { id: 'vm-desktop-icon', col: 0, row: 2 },
    { id: 'fm-desktop-icon', col: 0, row: 3 },
    { id: 'rb-desktop-icon', col: 0, row: 4 },
    { id: 'dh-desktop-icon', col: 0, row: 5 },
  ];
  if (typeof document !== 'undefined') {
    defaultConfigs.forEach(({ id, col, row }) => {
      const el = document.getElementById(id);
      if (el && el.style.display !== 'none' && !el.classList.contains('hidden')) {
        occupied.add(`${col},${row}`);
      }
    });
  }

  // 3. Saved positions in localStorage
  try {
    const raw = localStorage.getItem(POSITIONS_STORAGE_KEY);
    if (raw) {
      const positions = JSON.parse(raw) || {};
      Object.values(positions).forEach((pos) => {
        if (pos && typeof pos.left === 'number' && typeof pos.top === 'number') {
          const col = Math.round((pos.left - OFFSET_X) / GRID_X);
          const row = Math.round((pos.top - OFFSET_Y) / GRID_Y);
          occupied.add(`${col},${row}`);
        }
      });
    }
  } catch (e) {}

  // Find first unoccupied slot
  for (let col = 0; col < 8; col++) {
    for (let row = 0; row < maxRows; row++) {
      const key = `${col},${row}`;
      if (!occupied.has(key)) {
        return {
          left: OFFSET_X + col * GRID_X,
          top: OFFSET_Y + row * GRID_Y,
        };
      }
    }
  }

  return { left: OFFSET_X + GRID_X, top: OFFSET_Y };
}

/**
 * Creates the DOM element for a desktop shortcut
 */
export function createShortcutElement(shortcut) {
  const el = document.createElement('div');
  el.className = 'chassis-hero-box chassis-desktop-icon custom-desktop-shortcut';
  el.id = shortcut.id;
  el.setAttribute('role', 'button');
  el.setAttribute('tabindex', '0');
  // a shortcut to one of the places above shows that place's name today, in the reader's language
  // (it kept the name it was saved with: "Activity Monitor" for what is now Performance)
  const current = allShortcuts().find((s) => s.id === shortcut.id);
  const name = current ? current.name : shortcut.name;
  el.title = (current ? current.title : shortcut.title) || name;
  el.dataset.shortcutId = shortcut.id;
  if (current?.route) {
    // one added before (or on another account of this browser) hides for an account that cannot open
    // its page; hideUnusable() marks it again when the account is known (data-route)
    el.dataset.route = current.route;
    mark(el, NO_ACCESS, !canOpen(current.route, currentUser()));
  }

  const iconInner = shortcut.svg
    ? `<svg class="console-hero-icon" style="${shortcut.color ? `color:var(--role-primary-text, ${shortcut.color});` : ''}"><use href="${shortcut.icon}"/></svg>`
    : `<span class="dss-emoji">${escapeHtml(shortcut.icon || '🔗')}</span>`;

  const dotStyle = shortcut.color
    ? `background:var(--role-primary, ${shortcut.color}); box-shadow:var(--kb-elev-0, 0 0 6px ${shortcut.color});`
    : '';

  el.innerHTML = `
    <div class="console-hero-box">
      ${iconInner}
    </div>
    <div class="desktop-icon-label">
      <span class="icon-dot-status" style="${dotStyle}"></span>
      <span class="icon-text">${escapeHtml(name)}</span>
    </div>
  `;

  // Attach execution click listener
  el.addEventListener('click', (e) => {
    // Avoid launching if dragged
    if (el.classList.contains('dragging')) return;
    launchShortcut(shortcut);
  });

  return el;
}

/**
 * Launches the shortcut action
 */
export function launchShortcut(shortcut) {
  if (shortcut.type === 'url') {
    if (shortcut.url) {
      window.open(shortcut.url, '_blank', 'noopener,noreferrer');
    }
    return;
  }
  if (shortcut.app) {
    KibotoEventBus.emit('app:open', { id: shortcut.app }); // an app of its own (dock/apps.js KNOWN_APPS)
    return;
  }

  let targetSection = shortcut.targetSection;
  let targetPane = shortcut.targetPane;

  // Backwards compatibility normalization for storage shortcut
  if (shortcut.id === 'storage-desktop-icon' && (targetPane === 'mgmt-pane-chassis' || !targetPane)) {
    targetPane = 'mgmt-pane-storage-topo';
    targetSection = 'mgmt-sec-storage';
  }

  // System shortcut launch
  if (typeof window.openManagementSection === 'function' && targetPane) {
    window.openManagementSection(targetSection, targetPane);
  } else if (typeof window.openManagementWindow === 'function') {
    window.openManagementWindow(targetPane || targetSection);
  } else {
    KibotoEventBus.emit('window:open', {
      id: 'management-window',
      section: targetSection,
      pane: targetPane,
    });
  }
}

/**
 * Adds a shortcut to desktop and persists state
 */
export function addDesktopShortcut(shortcutDef) {
  const current = getCustomShortcuts();
  if (current.some((s) => s.id === shortcutDef.id)) {
    showToast(
      t('toast.shortcut_is_already_on_your_desktop', 'Shortcut "{name}" is already on your desktop.', {
        name: shortcutDef.name,
      }),
      'info'
    );
    return false;
  }

  // Prevent duplicate if element with this ID already exists in DOM as a built-in desktop icon
  const existingEl = document.getElementById(shortcutDef.id);
  if (
    existingEl &&
    existingEl.style.display !== 'none' &&
    !existingEl.classList.contains('hidden') &&
    !existingEl.classList.contains('custom-desktop-shortcut')
  ) {
    showToast(
      t('toast.is_already_on_your_desktop', '"{name}" is already on your desktop.', { name: shortcutDef.name }),
      'info'
    );
    return false;
  }

  // Calculate placement position
  const nextPos = calculateNextAvailablePosition();

  // Save to saved positions
  try {
    const rawPos = localStorage.getItem(POSITIONS_STORAGE_KEY);
    const posObj = rawPos ? JSON.parse(rawPos) : {};
    // the first spot saved is on today's grid (spots saved before are moved onto it at load)
    if (!Object.keys(posObj).some((k) => k !== GRID_MARK)) stampGrid(posObj);
    posObj[shortcutDef.id] = nextPos;
    localStorage.setItem(POSITIONS_STORAGE_KEY, JSON.stringify(posObj));
  } catch (e) {}

  current.push(shortcutDef);
  saveCustomShortcuts(current);

  // Render on desktop if container exists
  const container = document.getElementById('desktop-icons-container');
  if (container) {
    const el = createShortcutElement(shortcutDef);
    el.style.position = 'fixed';
    el.style.left = `${nextPos.left}px`;
    el.style.top = `${nextPos.top}px`;
    container.appendChild(el);

    // Wire dragging if window.makeDesktopIconDraggable exists
    if (typeof window.makeDesktopIconDraggable === 'function') {
      window.makeDesktopIconDraggable(el, shortcutDef.id);
    }
  }

  showToast(t('toast.added_to_desktop', 'Added "{name}" to desktop!', { name: shortcutDef.name }), 'success');
  return true;
}

/**
 * Removes a shortcut from desktop
 */
export function removeDesktopShortcut(shortcutId) {
  let current = getCustomShortcuts();
  const toRemove = current.find((s) => s.id === shortcutId);
  current = current.filter((s) => s.id !== shortcutId);
  saveCustomShortcuts(current);

  // Remove position
  try {
    const rawPos = localStorage.getItem(POSITIONS_STORAGE_KEY);
    if (rawPos) {
      const posObj = JSON.parse(rawPos) || {};
      delete posObj[shortcutId];
      localStorage.setItem(POSITIONS_STORAGE_KEY, JSON.stringify(posObj));
    }
  } catch (e) {}

  // Remove DOM element
  const el = document.getElementById(shortcutId);
  if (el) {
    el.classList.add('removing');
    setTimeout(() => el.remove(), 120);
  }

  const name = toRemove ? toRemove.name : 'Shortcut';
  showToast(t('toast.removed_from_desktop', 'Removed "{name}" from desktop.', { name: name }), 'info');

  // Update modal toggles if open
  updateAddModalButtons();
  return true;
}

/**
 * Initializes all stored custom desktop shortcuts on boot
 */
export function initDesktopShortcuts() {
  const container = document.getElementById('desktop-icons-container');
  if (!container) return;

  // Cleanup: if containers-desktop-icon is stored as a custom shortcut and the built-in icon is present,
  // remove it from custom shortcuts to prevent duplication
  const builtInContainers = document.getElementById('containers-desktop-icon');
  let shortcuts = getCustomShortcuts();
  if (builtInContainers && !builtInContainers.classList.contains('custom-desktop-shortcut')) {
    if (shortcuts.some((s) => s.id === 'containers-desktop-icon')) {
      shortcuts = shortcuts.filter((s) => s.id !== 'containers-desktop-icon');
      saveCustomShortcuts(shortcuts);
    }
  }

  if (shortcuts.some((s) => GONE_ICONS.includes(s.id) || s.app === 'console')) {
    shortcuts = shortcuts.filter((s) => !GONE_ICONS.includes(s.id) && s.app !== 'console');
    saveCustomShortcuts(shortcuts);
  }

  shortcuts.forEach((sc) => {
    if (!document.getElementById(sc.id)) {
      const el = createShortcutElement(sc);
      container.appendChild(el);
    }
  });
}

/**
 * Open the Add Desktop Shortcut Modal
 */
export function openAddDesktopShortcutModal() {
  let overlay = document.getElementById('add-desktop-shortcut-overlay');
  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = 'add-desktop-shortcut-overlay';
    overlay.className = 'smart-modal-backdrop';
    overlay.style.cssText = 'display:none; z-index:99999;';

    overlay.innerHTML = `
      <div class="smart-modal-window asd-win">
        <!-- Header -->
        <div class="smart-modal-header asd-head">
          <div class="asd-title-row">
            <span class="asd-ico">➕</span>
            <div>
              <div class="asd-title">${escapeHtml(t('ds.title', 'Add a desktop shortcut'))}</div>
              <div class="asd-sub">${escapeHtml(t('ds.sub', 'Put the things you open most on the desktop'))}</div>
            </div>
          </div>
          <button class="win-btn close-btn" id="btn-close-add-shortcut" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn" style="width:16px; height:16px; border-radius:50%; background:#ff5f56; border:none; cursor:pointer;"></button>
        </div>

        <!-- Tab Switcher -->
        <div class="asd-tabs">
          <button class="btn-pill-toggle active" id="tab-btn-system-shortcuts">📦 ${escapeHtml(t('ds.tab_apps', 'Apps and windows'))}</button>
          <button class="btn-pill-toggle" id="tab-btn-custom-shortcut">🔗 ${escapeHtml(t('ds.tab_link', 'A web address'))}</button>
        </div>

        <!-- Body: Tab 1 System Apps -->
        <div id="pane-system-shortcuts" class="asd-pane-sys" style="display:flex;">
          <!-- Dynamically populated -->
        </div>

        <!-- Body: Tab 2 Custom URL -->
        <div id="pane-custom-shortcut" class="asd-pane-custom" style="display:none;">
          <div>
            <label for="input-custom-shortcut-name" class="asd-label">${escapeHtml(t('ds.name', 'Name'))}</label>
            <input type="text" id="input-custom-shortcut-name" class="tz-text-input asd-input" placeholder="${t('ui.e_g_plex_home_assistant', 'e.g. Plex, Home Assistant, Pi-hole, Proxmox…')}">
          </div>
          <div>
            <label for="input-custom-shortcut-url" class="asd-label">${escapeHtml(t('ds.url', 'Web address'))}</label>
            <input type="url" id="input-custom-shortcut-url" class="tz-text-input asd-input-mono" placeholder="${escapeHtml(_words ? _words.addressExample() : 'https://…')}">
          </div>
          <div>
            <label class="asd-label-wide">${escapeHtml(t('ds.icon', 'Icon'))}</label>
            <div class="asd-emojis" id="custom-shortcut-emojis">
              ${['🌐', '🏠', '🎬', '🛡️', '📦', '⚡', '🔌', '🚀', '🎮', '🎵', '💾', '📊', '📡', '🛠️']
                .map(
                  (emoji, idx) => `
                <button type="button" class="btn-emoji-chip ${idx === 0 ? 'active' : ''}" data-emoji="${emoji}" style="padding:6px 10px; font-size:16px; background:${idx === 0 ? 'var(--role-primary-selected, rgba(51,205,184,0.2))' : 'var(--kb-hover, rgba(255,255,255,0.05))'}; border:1px solid ${idx === 0 ? 'var(--role-primary, rgba(51,205,184,0.6))' : 'var(--kb-stroke-4, rgba(255,255,255,0.1))'}; border-radius:6px; cursor:pointer;">${emoji}</button>
              `
                )
                .join('')}
            </div>
          </div>
          <button id="btn-save-custom-shortcut" class="asd-save">
            ✨ ${escapeHtml(t('ds.add', 'Add to the desktop'))}
          </button>
        </div>
      </div>
    `;
    document.body.appendChild(overlay);

    // Wire close
    overlay.querySelector('#btn-close-add-shortcut')?.addEventListener('click', closeAddDesktopShortcutModal);
    overlay.addEventListener('click', (e) => {
      if (e.target === overlay) closeAddDesktopShortcutModal();
    });

    // Wire tab switches
    const tabSystem = overlay.querySelector('#tab-btn-system-shortcuts');
    const tabCustom = overlay.querySelector('#tab-btn-custom-shortcut');
    const paneSystem = overlay.querySelector('#pane-system-shortcuts');
    const paneCustom = overlay.querySelector('#pane-custom-shortcut');

    tabSystem?.addEventListener('click', () => {
      tabSystem.classList.add('active');
      tabCustom.classList.remove('active');
      paneSystem.style.display = 'flex';
      paneCustom.style.display = 'none';
    });

    tabCustom?.addEventListener('click', () => {
      tabCustom.classList.add('active');
      tabSystem.classList.remove('active');
      paneSystem.style.display = 'none';
      paneCustom.style.display = 'flex';
    });

    // Wire emoji picker chips
    let selectedEmoji = '🌐';
    overlay.querySelectorAll('.btn-emoji-chip').forEach((btn) => {
      btn.addEventListener('click', () => {
        overlay.querySelectorAll('.btn-emoji-chip').forEach((b) => {
          b.style.background = 'var(--kb-hover, rgba(255,255,255,0.05))';
          b.style.borderColor = 'var(--kb-stroke-4, rgba(255,255,255,0.1))';
        });
        btn.style.background = 'var(--role-primary-selected, rgba(51,205,184,0.2))';
        btn.style.borderColor = 'var(--role-primary, rgba(51,205,184,0.6))';
        selectedEmoji = btn.dataset.emoji || '🌐';
      });
    });

    // Wire custom shortcut save
    overlay.querySelector('#btn-save-custom-shortcut')?.addEventListener('click', () => {
      const nameInput = /** @type {HTMLInputElement} */ (overlay.querySelector('#input-custom-shortcut-name'));
      const urlInput = /** @type {HTMLInputElement} */ (overlay.querySelector('#input-custom-shortcut-url'));
      const name = nameInput ? nameInput.value.trim() : '';
      const url = urlInput ? urlInput.value.trim() : '';

      if (!name || !url) {
        showToast(
          t('toast.please_provide_both_a_shortcut_name', 'Please provide both a shortcut name and URL.'),
          'warn'
        );
        return;
      }

      const customDef = {
        id: `custom-shortcut-${Date.now()}`,
        type: 'url',
        name,
        title: name,
        url,
        icon: selectedEmoji,
        svg: false,
        color: '#33cdb8',
      };

      addDesktopShortcut(customDef);
      if (nameInput) nameInput.value = '';
      if (urlInput) urlInput.value = '';
      closeAddDesktopShortcutModal();
    });
  }

  // Populate system shortcuts list
  renderSystemShortcutsList(overlay);

  overlay.style.display = 'flex';
  overlay.classList.add('open');
}

export function closeAddDesktopShortcutModal() {
  const overlay = document.getElementById('add-desktop-shortcut-overlay');
  if (overlay) {
    overlay.style.display = 'none';
    overlay.classList.remove('open');
  }
}

/** The dialog's descriptions and tag words in the reader's language (desktop-shortcut-words.js, a locale part
 *  of its own), once loaded. */
let _words = /** @type {null | typeof import('./desktop-shortcut-words.js')} */ (null);

/** Loads the words on the dialog's first opening: the list stays hidden until they are in, then draws
 *  again with them (no card shows without its description); it shows as it is if they fail to load. */
function waitForWords(overlay, container) {
  container.style.visibility = 'hidden';
  import('./desktop-shortcut-words.js')
    .then((m) => {
      _words = m;
      const url = /** @type {HTMLInputElement | null} */ (overlay.querySelector('#input-custom-shortcut-url'));
      if (url) url.placeholder = m.addressExample();
      renderSystemShortcutsList(overlay);
    })
    .catch(() => {})
    .finally(() => {
      container.style.visibility = '';
    });
}

function renderSystemShortcutsList(overlay) {
  const container = overlay.querySelector('#pane-system-shortcuts');
  if (!container) return;
  if (!_words && container.style.visibility !== 'hidden') waitForWords(overlay, container); // once at a time

  const currentShortcuts = getCustomShortcuts();
  const activeIds = new Set(currentShortcuts.map((s) => s.id));

  container.innerHTML = offeredShortcuts()
    .map((s) => {
      const isActive = activeIds.has(s.id);
      const words = _words?.shortcutWords(s.id);
      const desc = words?.desc || s.desc || '';
      const badge = words?.badge || s.badge || '';
      return `
      <div class="shortcut-system-card asd-card">
        <div class="asd-card-main">
          <div style="width:40px; height:40px; border-radius:8px; display:flex; align-items:center; justify-content:center; background:linear-gradient(135deg, var(--lt-b-33cdb81f, rgba(51,205,184,0.12)) 0%, rgba(51,205,184,0.08) 100%); border:1px solid var(--lt-r-33cdb84c, rgba(51,205,184,0.3)); color:var(--role-primary-text, ${s.color}); flex-shrink:0;">
            <svg class="asd-card-svg"><use href="${s.icon}"/></svg>
          </div>
          <div class="asd-card-text">
            <div class="asd-card-row">
              <span class="asd-card-name">${escapeHtml(s.name)}</span>
              ${badge ? `<span style="font-size:var(--kb-fs-xs); padding:1px 5px; border-radius:3px; background:var(--kb-glaze-8); color:var(--muted); font-family:var(--font-mono, monospace); text-transform:uppercase;">${escapeHtml(badge)}</span>` : ''}
            </div>
            <div class="asd-card-desc">${escapeHtml(desc)}</div>
          </div>
        </div>

        <button class="btn-pill-toggle shortcut-toggle-btn ${isActive ? 'active' : ''}" data-shortcut-id="${s.id}" style="flex-shrink:0; padding:5px 12px; font-size:var(--kb-fs-xs); font-weight:700; cursor:pointer; ${isActive ? 'color:var(--lt-t-22c55eff, #22c55e); border-color:rgba(34,197,94,0.4); background:rgba(34,197,94,0.14);' : 'color:var(--kb-text-accent); border-color:rgba(79,216,196,0.4); background:rgba(51,205,184,0.12);'}">
          ${escapeHtml(isActive ? t('ui.on_desktop', '✓ On Desktop') : t('ui.add_to_desktop', '+ Add to Desktop'))}
        </button>
      </div>
    `;
    })
    .join('');

  // Wire toggle buttons
  container.querySelectorAll('.shortcut-toggle-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const scId = btn.dataset.shortcutId;
      const scDef = allShortcuts().find((s) => s.id === scId);
      if (!scDef) return;

      if (isShortcutActive(scId)) {
        removeDesktopShortcut(scId);
        btn.classList.remove('active');
        btn.textContent = t('ui.add_to_desktop', '+ Add to Desktop');
        btn.style.color = 'var(--role-primary-text, #4fd8c4)';
        btn.style.borderColor = 'rgba(79,216,196,0.4)';
        btn.style.background = 'rgba(51,205,184,0.12)';
      } else {
        addDesktopShortcut({
          id: scDef.id,
          type: 'system',
          name: scDef.name,
          title: scDef.title,
          icon: scDef.icon,
          svg: scDef.svg,
          color: scDef.color,
          targetSection: scDef.targetSection,
          targetPane: scDef.targetPane,
          app: scDef.app,
        });
        btn.classList.add('active');
        btn.textContent = t('ui.on_desktop', '✓ On Desktop');
        btn.style.color = 'var(--role-success-text, #22c55e)';
        btn.style.borderColor = 'rgba(34,197,94,0.4)';
        btn.style.background = 'rgba(34,197,94,0.14)';
      }
    });
  });
}

function updateAddModalButtons() {
  const overlay = document.getElementById('add-desktop-shortcut-overlay');
  if (!overlay || overlay.style.display === 'none') return;
  renderSystemShortcutsList(overlay);
}

export function _resetShortcutsForTesting() {
  localStorage.removeItem(SHORTCUTS_STORAGE_KEY);
  const overlay = document.getElementById('add-desktop-shortcut-overlay');
  if (overlay) overlay.remove();
  document.querySelectorAll('.custom-desktop-shortcut').forEach((el) => el.remove());
}
