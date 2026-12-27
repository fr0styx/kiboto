// Notifications: which events were read, checked or cleared, the dock toast and the notification centre.
// Part of dock.js, split out by ARC-5.

import { eventPlace, eventView, eventWhen, needsALook } from '../../event-view.js';
import { setAppBadge } from '../../pwa-badge.js';
import { api } from '../../api.js';
import { state } from '../../state.js';
import { t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { _dockPosition } from './dock-settings.js';
import { bringToFront } from './window-drag.js';
import { saveOpenWindowsState } from './window-state.js';

let lastReadEventTs = parseFloat(localStorage.getItem('kiboto_last_read_event_ts_v2') || '0');
const READER_KEY = 'kiboto_events_reader'; // gitleaks:allow (a storage key name)

// the person's own news (notifcv-d): a folder shared with them, files through their upload link
let myNews = [];
let myNewsAt = 0;
let _signinActionableCount = 0;
const MY_NEWS_EVERY_MS = 60000;

/** Reads the person's own news for the bell (their account's only), at most once a minute unless `now`. */
export function loadMyNews(now = false) {
  if (state.isLcdDirect || (!now && Date.now() - myNewsAt < MY_NEWS_EVERY_MS)) return Promise.resolve(myNews);
  myNewsAt = Date.now();
  return Promise.resolve()
    .then(() => api.get('/api/notifications/notifications/me/news'))
    .then((r) => {
      myNews = (Array.isArray(r?.items) ? r.items : []).map((e) => ({ ...e, mine: true }));
      updateNotificationBadge();
      renderNotificationCenter();
      return myNews;
    })
    .catch(() => myNews);
}

/** What the bell shows: the entries that ask for attention and the person's own news, the newest
 *  report first (SET-13). It listed everything, so a made zip and an emptied Recycle Bin counted
 *  as unread. The whole log is one click away, in the Event Log. */
export function bellEvents(events = state.latestStats?.events, mine = myNews) {
  return [...(Array.isArray(events) ? events : []).filter(needsALook), ...mine].sort(
    (a, b) => eventWhen(b) - eventWhen(a)
  );
}

// the Notification Center's apps (backend/services/notif_prefs.py APPS), by the place an entry leads to
const APP_OF_LINK = { backup: 'backup', drives: 'drives', storage: 'drives', power: 'power', hardware: 'power' };
Object.assign(APP_OF_LINK, { apps: 'apps', ai: 'kib', files: 'files', shares: 'files', users: 'signins' });
const APP_OF_ALERT = { smart: 'drives', storage: 'drives', ups: 'power', temp: 'power', fan: 'power' };
Object.assign(APP_OF_ALERT, { container: 'apps', backup: 'backup', camera: 'cameras', security: 'signins' });
APP_OF_ALERT.calendar_invite = 'calendar'; // an invitation in the person's own news (caldav4)

/** The app an entry belongs to: by its alert kind, else by the place it leads to, else Kiboto's own. */
export function appOfEvent(e) {
  const alert = e?.details?.alert;
  return APP_OF_ALERT[alert] || APP_OF_LINK[e?.link] || 'other';
}

// Files' own kinds (notif_prefs.SUBKINDS), by the entry's alert kind or the name of its text
const SUBKIND_OF = new Map([
  ['files_shared', 'files_shared'],
  ['files_upload', 'files_upload'],
  ['files_received', 'files_upload'],
]);

/** The kind of its app an entry is, with its own bell tick ('' for none). */
export const subKindOf = (e) => SUBKIND_OF.get(e?.details?.alert) || SUBKIND_OF.get(e?.kind) || '';

/** Whether the person took an app or one of its kinds out of their bell (a kind's own tick wins, as
 *  notif_prefs.channel_on), or put this entry off for now (notifcv-a, notifcv-c). */
export function hiddenFromBell(e, choices = globalThis.kibotoUser?.preferences?.notif) {
  if (!choices) return false;
  const own = choices.kinds?.[subKindOf(e)]?.bell;
  if (typeof own === 'boolean' ? !own : choices.apps?.[appOfEvent(e)]?.bell === false) return true;
  return Number(choices.snooze?.[getEventKey(e)] || 0) > Date.now() / 1000;
}

/** Read marks follow the person (SET-13): they were this browser's, so the next person on it
 *  inherited them, and what was read on the laptop was unread on the phone. "Seen up to" is
 *  saved with the account; a different person on this browser starts from their own. */
export function followReader(user) {
  const name = user?.username || '';
  if (!name) return;
  try {
    if (localStorage.getItem(READER_KEY) !== name) {
      resetCheckedEventsState();
      myNews = [];
      localStorage.setItem(READER_KEY, name);
    }
  } catch {
    /* private window */
  }
  const seen = Number(user?.preferences?.events_seen) || 0;
  if (seen > lastReadEventTs) lastReadEventTs = seen;
  updateNotificationBadge();
  loadMyNews(true);
}
KibotoEventBus.on?.('session:user', followReader);
if (typeof window !== 'undefined') {
  window.addEventListener('kiboto:lang-changed', () => {
    updateNotificationBadge();
    renderNotificationCenter(); // its signature carries the language
  });
}

/** "Mark all read": everything up to the newest report and the person's own news, saved with the account. */
export function markAllRead(events = state.latestStats?.events) {
  const list = [...(Array.isArray(events) ? events : []), ...myNews];
  if (!list.length) return 0;
  if (myNews.some((e) => !e.read)) {
    myNews.forEach((e) => (e.read = true));
    api.post('/api/notifications/notifications/me/news/read', { all: true }).catch(() => {});
  }
  lastReadEventTs = Math.max(lastReadEventTs, ...list.map(eventWhen));
  try {
    localStorage.setItem('kiboto_last_read_event_ts_v2', lastReadEventTs.toString());
  } catch {
    /* private window */
  }
  api
    .put('/api/auth/me/preferences', { events_seen: lastReadEventTs })
    .catch((e) => console.warn('[Kiboto] read marks were not saved to the account', e));
  return lastReadEventTs;
}

export const CHECKED_EVENTS_KEY = 'kiboto_checked_events_v1'; // gitleaks:allow (a storage key name)
export const DOCK_PINNED_KEY = 'kiboto_dock_pinned_apps_v1'; // a storage key name, not a secret: gitleaks:allow

let checkedEventKeys = new Set();
try {
  const saved = localStorage.getItem(CHECKED_EVENTS_KEY);
  if (saved) {
    checkedEventKeys = new Set(JSON.parse(saved));
  }
} catch {
  checkedEventKeys = new Set();
}

export function resetCheckedEventsState() {
  checkedEventKeys.clear();
  lastReadEventTs = 0;
  _signinActionableCount = 0;
  try {
    localStorage.removeItem(CHECKED_EVENTS_KEY);
    localStorage.removeItem('kiboto_last_read_event_ts');
    localStorage.removeItem('kiboto_last_read_event_ts_v2');
    localStorage.removeItem('kiboto_cleared_events_ts');
  } catch {}
}

export function getEventKey(e) {
  if (!e) return '';
  // an entry that is reported again is news again: its key carries when it was last reported
  return e.id ? `${e.id}:${e.last_ts || ''}` : `${e.ts || 0}_${e.title || ''}_${e.level || ''}`;
}

export function isEventChecked(e) {
  if (!e) return false;
  const key = getEventKey(e);
  if (checkedEventKeys.has(key) || (e.mine && e.read)) return true;
  if (lastReadEventTs > 0 && eventWhen(e) && eventWhen(e) <= lastReadEventTs) return true;
  return false;
}

export function saveCheckedEvents() {
  try {
    const arr = Array.from(checkedEventKeys).slice(-500);
    localStorage.setItem(CHECKED_EVENTS_KEY, JSON.stringify(arr));
  } catch (err) {
    console.warn('Failed to save checked events', err);
  }
}

export function markEventChecked(e, persist = true) {
  if (!e) return;
  const key = getEventKey(e);
  checkedEventKeys.add(key);
  if (e.mine && !e.read) {
    e.read = true; // read on every device of the person
    api.post('/api/notifications/notifications/me/news/read', { ids: [e.id] }).catch(() => {});
  }
  if (persist) {
    saveCheckedEvents();
  }
}

export function showDockToast(msg, targetId = null) {
  if (typeof document !== 'undefined' && document.body?.classList?.contains('phone-shell')) return;
  let container = document.getElementById('global-toast-container');
  if (!container) {
    container = document.createElement('div');
    container.id = 'global-toast-container';
    document.body.appendChild(container);
  }

  const dock = document.getElementById('os-dock');
  let bottomPos = 84;
  let leftPos = null;

  if (targetId) {
    const item = document.querySelector(`#os-dock [data-window-id="${targetId}"]`);
    if (item) {
      const rect = item.getBoundingClientRect();
      if (rect.top > 0) {
        bottomPos = Math.max(76, Math.round(window.innerHeight - rect.top + 14));
        leftPos = Math.max(120, Math.min(window.innerWidth - 120, Math.round(rect.left + rect.width / 2)));
      }
    }
  }

  if (leftPos == null && dock) {
    const dockRect = dock.getBoundingClientRect();
    if (dockRect.top > 0) {
      bottomPos = Math.max(76, Math.round(window.innerHeight - dockRect.top + 14));
    }
  }

  if (document.body.classList.contains('phone-shell')) {
    // a phone has no dock: the tab bar is where it would be (61px + the safe area), and 76px from the
    // bottom put the message under it. It comes in under the top bar, like the other messages.
    container.style.position = 'fixed';
    container.style.top = 'calc(var(--phone-top-h, calc(52px + env(safe-area-inset-top))) + 8px)';
    container.style.bottom = 'auto';
    container.style.left = '50%';
    container.style.transform = 'translateX(-50%)';
  } else if (_dockPosition === 'left') {
    const dockRect = dock ? dock.getBoundingClientRect() : null;
    const lPos = dockRect ? Math.round(dockRect.right + 24) : 90;
    container.style.position = 'fixed';
    container.style.bottom = '32px';
    container.style.top = 'auto';
    container.style.left = `${lPos}px`;
    container.style.transform = 'none';
  } else if (_dockPosition === 'top') {
    const dockRect = dock ? dock.getBoundingClientRect() : null;
    const tPos = dockRect ? Math.round(dockRect.bottom + 16) : 90;
    container.style.position = 'fixed';
    container.style.top = `${tPos}px`;
    container.style.bottom = 'auto';
    container.style.left = '50%';
    container.style.transform = 'translateX(-50%)';
  } else {
    container.style.position = 'fixed';
    container.style.bottom = `${bottomPos}px`;
    container.style.top = 'auto';
    container.style.left = leftPos != null ? `${leftPos}px` : '50%';
    container.style.transform = 'translateX(-50%)';
  }
  container.style.zIndex = 'var(--z-toast, 200000)';
  container.style.display = 'flex';
  container.style.flexDirection = 'column';
  container.style.alignItems = 'center';
  container.style.gap = '8px';
  container.style.pointerEvents = 'none';

  const toast = document.createElement('div');
  toast.className = 'dock-pin-toast';
  // light mode: white glass, text1 and a level-4 shadow from the light roles; the dark themes keep the fallbacks
  toast.style.cssText =
    'background:rgba(var(--role-n0-rgb, 19,32,34),0.92); border:1px solid var(--kb-stroke-2, rgba(255,255,255,0.22)); backdrop-filter:blur(16px); -webkit-backdrop-filter:blur(16px); color:var(--role-n11, #fff); font-size:var(--kb-fs-xs); font-weight:600; padding:6px 14px; border-radius:18px; box-shadow:var(--kb-elev-4, 0 8px 24px rgba(0,0,0,0.6), 0 0 1px rgba(255,255,255,0.2) inset); pointer-events:none; transition:opacity 0.22s cubic-bezier(0.16, 1, 0.3, 1), transform 0.22s cubic-bezier(0.16, 1, 0.3, 1); transform:translateY(8px) scale(0.96); opacity:0; white-space:nowrap;';
  toast.textContent = msg;
  container.appendChild(toast);

  requestAnimationFrame(() => {
    toast.style.transform = 'translateY(0) scale(1)';
    toast.style.opacity = '1';
  });

  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateY(-6px) scale(0.96)';
    setTimeout(() => toast.remove(), 250);
  }, 2200);
}

export function isActionableEvent(e) {
  if (!e) return false;
  return needsALook(e) || Boolean(e.actionable) || e.details?.alert === 'calendar_invite';
}

export function updateNotificationBadge() {
  if (!state.latestStats) return; // a kid has no household entries, only their own news

  const unread = bellEvents().filter((e) => !isEventChecked(e) && !hiddenFromBell(e));
  const unreadCount = unread.length;
  const totalWithSignins = unreadCount + _signinActionableCount;
  const actionableCount = unread.filter(isActionableEvent).length + _signinActionableCount;
  setAppBadge(unreadCount); // the installed app's icon shows it too (COMP-02)
  KibotoEventBus.emit('notif:unread', unreadCount);
  KibotoEventBus.emit('notif:counts', { total: totalWithSignins, actionable: actionableCount });

  const badge = document.getElementById('dock-notif-badge');
  if (!badge) return;
  badge.dataset.total = String(totalWithSignins);
  badge.dataset.actionable = String(actionableCount);
  if (unreadCount > 0) {
    badge.textContent = unreadCount > 99 ? '99+' : String(unreadCount);
    badge.style.display = 'block';
  } else {
    badge.style.display = 'none';
  }
  // The badge is visual only; the count is part of the button's name for screen readers
  const btn = badge.closest('.dock-notif-btn');
  if (btn) {
    btn.setAttribute(
      'aria-label',
      unreadCount > 0
        ? t('dock.notifications_unread', 'Notifications, {count} unread', { count: unreadCount })
        : t('dock.notifications', 'Notifications')
    );
  }
}

window.toggleNotificationCenter = function () {
  const panel = document.getElementById('notif-center-panel');
  if (!panel) return;
  if (panel.style.display === 'none' || panel.style.display === '') {
    panel.style.display = 'flex';
    panel.classList.add('is-open');

    if (document.body.classList.contains('phone-shell')) {
      // a phone: the Alerts tab's page, placed by its sheet (notif-lazy.css)
      for (const k of ['position', 'left', 'top', 'width', 'height', 'right', 'bottom']) panel.style.removeProperty(k);
    } else {
      // a sheet along the right edge, from under the top to above the dock (the board)
      const panelW = Math.min(412, window.innerWidth - 24);
      const panelH = Math.max(320, window.innerHeight - 140);
      const defaultLeft = Math.max(12, window.innerWidth - panelW - 12);
      const defaultTop = 48;
      panel.style.position = 'fixed';
      panel.style.margin = '0';
      panel.style.bottom = 'auto';
      panel.style.right = 'auto';
      panel.style.left = `${defaultLeft}px`;
      panel.style.top = `${defaultTop}px`;
      panel.style.width = `${panelW}px`;
      panel.style.height = `${panelH}px`;
    }

    bringToFront(panel);
    renderNotificationCenter();
    loadMyNews(true);
    saveOpenWindowsState();
  } else {
    panel.classList.remove('is-open');
    panel.style.display = 'none';
    saveOpenWindowsState();
  }
};

/** What the panel's code (components/notif-center/center.js, loaded when the bell opens) uses of this page. */
export const centerContext = {
  bellEvents: () => bellEvents(),
  hiddenFromBell: (e, choices) => hiddenFromBell(e, choices),
  appOfEvent,
  getEventKey,
  isEventChecked,
  markEventChecked,
  markAllRead: () => markAllRead(),
  updateNotificationBadge,
  isActionableEvent,
  reportCounts: (counts) => {
    if (counts && typeof counts.signins === 'number') {
      _signinActionableCount = Math.max(0, counts.signins);
    }
    KibotoEventBus.emit('notif:counts', counts);
  },
  eventView,
  eventPlace,
  openApp: (id) => KibotoEventBus.emit('app:open', { id }),
  close: () => {
    const panel = document.getElementById('notif-center-panel');
    if (panel) {
      panel.classList.remove('is-open');
      panel.style.display = 'none';
    }
    saveOpenWindowsState();
  },
};

export const warmNotifCenter = () => import('../notif-center/center.js');

/** Draws the panel: its code loads the first time the bell opens (never with the page). */
export function renderNotificationCenter() {
  const panel = document.getElementById('notif-center-panel');
  if (!panel || !state.latestStats) return Promise.resolve(false);
  if (panel.style.display === 'none' || panel.style.display === '') return Promise.resolve(false);
  return warmNotifCenter()
    .then((m) => {
      m.renderCenter(panel, centerContext);
      return true;
    })
    .catch((err) => {
      console.warn('[Kiboto] the Notification Center could not load', err);
      return false;
    });
}

document.addEventListener('DOMContentLoaded', () => {
  const notifCloseBtn = document.getElementById('notif-close-btn');
  if (notifCloseBtn) {
    notifCloseBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      const panel = document.getElementById('notif-center-panel');
      if (panel) {
        panel.classList.remove('is-open');
        panel.style.display = 'none';
        saveOpenWindowsState();
      }
    });
  }

  KibotoEventBus.on('stats:updated', () => {
    updateNotificationBadge();
    loadMyNews();
    const panel = document.getElementById('notif-center-panel');
    if (panel && panel.style.display !== 'none') {
      renderNotificationCenter();
    }
    const tooltip = document.getElementById('dock-hover-tooltip');
    if (tooltip && tooltip.classList.contains('visible') && tooltip.dataset.currentWindowId === 'notif') {
      const notifBtn = document.querySelector('.dock-notif-btn');
      if (notifBtn && window.DockManager && window.DockManager.showTooltip) {
        window.DockManager.showTooltip(notifBtn, 'notif', t('dock.notifications', 'Notifications'), '#i-bell', false);
      }
    }
  });
});
