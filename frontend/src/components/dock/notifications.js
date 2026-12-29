// Notifications: which events were read, checked or cleared, the dock toast and the notification centre.
// Part of dock.js, split out by ARC-5.

import { eventPlace, eventView, eventWhen, needsALook } from '../../event-view.js';
import { setAppBadge } from '../../pwa-badge.js';
import { api } from '../../api.js';
import { serverNow } from '../../signed-url.js';
import { state } from '../../state.js';
import { t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { _dockAutohide, _dockPosition } from './dock-settings.js';
import { bringToFront } from './window-drag.js';
import { saveOpenWindowsState } from './window-state.js';

let lastReadEventTs = parseFloat(localStorage.getItem('kiboto_last_read_event_ts_v2') || '0');
const READER_KEY = 'kiboto_events_reader'; // gitleaks:allow (a storage key name)

// the person's own news (notifcv-d): a folder shared with them, files through their upload link
let myNews = [];
let myNewsAt = 0;
// their own sign-ins that need a look, as the server found them with the news; and whose all of this is
let mySignins = null;
let reader = '';
const MY_NEWS_EVERY_MS = 60000;
const PREFS_API = '/api/auth/me/preferences';
const NEWS_READ_API = '/api/notifications/notifications/me/news/read';

// "read up to here" by what the entries are about (their group, backend/event_groups.py), kept with the
// account: a card marked read is read on every device, and a newer report makes a card again
let readMarks = {};
function takeMarks(marks, seen = 0) {
  for (const [g, ts] of Object.entries(marks || {})) readMarks[g] = Math.max(readMarks[g] || 0, Number(ts) || 0);
  lastReadEventTs = Math.max(lastReadEventTs, Number(seen) || 0);
}

// what was marked read and the account does not have yet: sent again with the next mark or look at the news
let owed = { marks: {}, seen: 0, ids: [] };
function saveMarks(more = {}, all = false) {
  const now = (owed = {
    ...owed,
    ...more,
    marks: { ...owed.marks, ...more.marks },
    ids: [...owed.ids, ...(more.ids || [])],
  });
  const saved = (/** @type {() => void} */ done) => () => now === owed && done();
  const failed = (/** @type {any} */ e) => console.warn('[Kiboto] read marks were not saved to the account', e);
  const { marks, seen, ids } = now;
  const cards = Object.entries(marks).slice(-100); // the server takes no more at a time
  const prefs = { ...(seen && { events_seen: seen }), ...(cards.length && { events_read: Object.fromEntries(cards) }) };
  if (seen || cards.length)
    api.put(PREFS_API, prefs).then(
      saved(() => Object.assign(owed, { marks: {}, seen: 0 })),
      failed
    );
  if (ids.length)
    api.post(NEWS_READ_API, all ? { all } : { ids: ids.slice(-200) }).then(
      saved(() => Object.assign(owed, { ids: [] })),
      failed
    );
}

/** The person's own sign-ins that need a look: not marked as theirs, here or on another device, nor silenced. */
export function openSignins() {
  const quiet = silenced();
  const ok = globalThis.kibotoUser?.preferences?.activity?.ok || [];
  const wrong = mySignins?.wrong_passwords;
  return {
    new_devices: (quiet['signin.device'] ? [] : mySignins?.new_devices || []).filter(
      (/** @type {any} */ d) => !ok.includes(d.key)
    ),
    wrong_passwords: wrong && !quiet['signin.wrong'] && !ok.includes(wrong.key) ? wrong : null,
  };
}
const signinCount = () => openSignins().new_devices.length + (openSignins().wrong_passwords ? 1 : 0);

/** Reads the person's own news for the bell (their account's only), at most once a minute unless `now`. */
export function loadMyNews(now = false) {
  if (state.isLcdDirect || (!now && Date.now() - myNewsAt < MY_NEWS_EVERY_MS)) return Promise.resolve(myNews);
  myNewsAt = Date.now();
  const asked = reader;
  return Promise.resolve()
    .then(() => api.get('/api/notifications/notifications/me/news'))
    .then((r) => {
      if (asked !== reader) return myNews; // the answer for the person who was signed in before
      mySignins = r?.signins || null;
      myNews = (Array.isArray(r?.items) ? r.items : []).map((e) => ({
        ...e,
        mine: true,
        read: e.read || owed.ids.includes(e.id),
      }));
      takeMarks(r?.events_read, r?.events_seen); // what was read on another device since
      setSilenced(r?.silenced);
      if (owed.seen || owed.ids.length || Object.keys(owed.marks).length) saveMarks();
      updateNotificationBadge();
      renderNotificationCenter();
      return myNews;
    })
    .catch(() => myNews);
}

/** What the bell shows: the entries that ask for attention and the person's own news, the newest
 *  report first (SET-13). It listed everything, so a made zip and an emptied Recycle Bin counted
 *  as unread. The whole log is one click away, in the Event Log. An entry the server marks (`bell`) shows
 *  too, under its app: it tells how something ended and asks for nothing, so it never counts as unread. */
export function bellEvents(events = state.latestStats?.events, mine = myNews) {
  return [...(Array.isArray(events) ? events : []).filter((e) => needsALook(e) || e.details?.bell), ...mine].sort(
    (a, b) => eventWhen(b) - eventWhen(a)
  );
}

/** Entries as cards: those about the same thing (`group`, given by the server) are one, the newest first.
 *  Everything that counts what is unread counts these, so the numbers agree. */
export function foldEvents(events) {
  const cards = new Map();
  for (const e of events) {
    const key = e.group || getEventKey(e);
    if (cards.has(key)) cards.get(key).push(e);
    else cards.set(key, [e]);
  }
  return [...cards.values()];
}

/** The bell's cards, read or not, without what the person took out of it or silenced. */
export const bellCards = () => foldEvents(bellEvents().filter((e) => !hiddenFromBell(e)));
const unreadCards = () => foldEvents(bellEvents().filter((e) => !isEventChecked(e) && !hiddenFromBell(e)));
/** The number on the bell: the unread cards, with the person's own sign-ins that need a look, as the
 *  panel counts them. */
export const unreadCount = () => unreadCards().length + signinCount();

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
 *  notif_prefs.channel_on), or silenced what this entry is about (notifui-2); their own silenced news
 *  is read. */
export function hiddenFromBell(e, choices = globalThis.kibotoUser?.preferences?.notif) {
  const silence = e.mine ? null : silenced()[e.group];
  if (silence && covers(silence, e)) return true;
  if (!choices) return false;
  const own = choices.kinds?.[subKindOf(e)]?.bell;
  return typeof own === 'boolean' ? !own : choices.apps?.[appOfEvent(e)]?.bell === false;
}

// a silence as the server judges it (services/silences.py covers, _runs; tests/silence_cases.json holds both to it)
const RANKS = { warning: 1, warn: 1, error: 2, critical: 3, alert: 3 };
const WEEK_S = 7 * 86400;
const AHEAD_S = 300;
/** Whether a silence includes an entry: no worse than the card was, or reported before the card was silenced. */
function covers(silence, e) {
  const when = eventWhen(e);
  return (RANKS[e.level] || 0) <= silence.rank || (when > 0 && when < Math.floor(silence.at));
}
/** Whether it holds now: not one made while a clock ran ahead, and none with an end for more than a week. */
function runs({ at, until, week }, now) {
  if (at > now + AHEAD_S) return false;
  const end = week || until ? Math.min(until || Infinity, at + WEEK_S) : 0;
  return !end || now < end;
}
/** What the person silenced and still is, by an entry's group; kept with the account. */
const silenced = () => {
  const now = serverNow() / 1000;
  return Object.fromEntries(
    Object.entries(globalThis.kibotoUser?.preferences?.silenced || {}).filter(([, s]) => runs(s, now))
  );
};
function setSilenced(map) {
  const user = globalThis.kibotoUser;
  if (user && map) user.preferences = { ...user.preferences, silenced: map };
}

/** Read marks follow the person (SET-13): they were this browser's, so the next person on it
 *  inherited them, and what was read on the laptop was unread on the phone. "Seen up to" is
 *  saved with the account; a different person on this browser starts from their own. */
export function followReader(user) {
  const name = user?.username || '';
  if (!name) return;
  if (reader && reader !== name) resetCheckedEventsState();
  reader = name;
  try {
    if (localStorage.getItem(READER_KEY) !== name) {
      resetCheckedEventsState();
      localStorage.setItem(READER_KEY, name);
    }
  } catch {
    /* private window */
  }
  takeMarks(user?.preferences?.events_read, user?.preferences?.events_seen);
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
  const ids = myNews.filter((e) => !e.read).map((e) => e.id); // sent again, they are these: not what came since
  myNews.forEach((e) => (e.read = true));
  lastReadEventTs = Math.max(lastReadEventTs, ...list.map(eventWhen));
  try {
    localStorage.setItem('kiboto_last_read_event_ts_v2', lastReadEventTs.toString());
  } catch {
    /* private window */
  }
  saveMarks({ seen: lastReadEventTs, ids }, true);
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

/** Nothing of the person before stays on the page for the next one. */
export function resetCheckedEventsState() {
  myNews = [];
  mySignins = null;
  owed = { marks: {}, seen: 0, ids: [] };
  checkedEventKeys.clear();
  readMarks = {};
  lastReadEventTs = 0;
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
  if (checkedEventKeys.has(key) || (e.mine && e.read) || (e.details?.bell && !needsALook(e))) return true;
  const upTo = Math.max(lastReadEventTs, (!e.mine && readMarks[e.group]) || 0);
  return Boolean(eventWhen(e) && eventWhen(e) <= upTo);
}

export function saveCheckedEvents() {
  try {
    const arr = Array.from(checkedEventKeys).slice(-500);
    localStorage.setItem(CHECKED_EVENTS_KEY, JSON.stringify(arr));
  } catch (err) {
    console.warn('Failed to save checked events', err);
  }
}

/** Marks a card read, every entry of it, with the account. */
export function markRead(events) {
  const ids = [];
  const marks = {};
  for (const e of events) {
    if (!e) continue;
    checkedEventKeys.add(getEventKey(e));
    if (e.mine && !e.read) {
      e.read = true;
      ids.push(e.id);
    } else if (!e.mine && e.group && eventWhen(e) > (readMarks[e.group] || 0))
      marks[e.group] = Math.max(marks[e.group] || 0, eventWhen(e));
  }
  saveCheckedEvents();
  takeMarks(marks);
  if (ids.length || Object.keys(marks).length) saveMarks({ marks, ids });
}

export const markEventChecked = (e) => markRead([e]);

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

  const unread = unreadCards();
  const count = unread.length + signinCount();
  const actionable = unread.filter((card) => card.some(isActionableEvent)).length + signinCount();
  setAppBadge(count); // the installed app's icon shows it too (COMP-02)
  KibotoEventBus.emit('notif:unread', count);
  KibotoEventBus.emit('notif:counts', { total: count, actionable });

  const badge = document.getElementById('dock-notif-badge');
  if (!badge) return;
  badge.dataset.total = String(count);
  badge.dataset.actionable = String(actionable);
  if (count > 0) {
    badge.textContent = count > 99 ? '99+' : String(count);
    badge.style.display = 'block';
  } else {
    badge.textContent = '';
    badge.style.display = 'none';
  }
  // The badge is visual only; the count is part of the button's name for screen readers
  const btn = badge.closest('.dock-notif-btn');
  if (btn) {
    btn.removeAttribute('data-i18n-aria-label'); // the page's translation would write the name without the number
    btn.setAttribute(
      'aria-label',
      count > 0
        ? t('dock.notifications_unread', 'Notifications, {count} unread', { count: count })
        : t('dock.notifications', 'Notifications')
    );
  }
}

const isShown = (panel) => Boolean(panel) && panel.style.display !== 'none' && panel.style.display !== '';
const theBell = () => /** @type {HTMLElement | null} */ (document.querySelector('.dock-notif-btn'));

// what belongs to the open panel although it is drawn outside it: the bell and its little window, the
// notes and questions its buttons bring up, an entry opened from it
const PANEL_KIN =
  '#notif-center-panel, .dock-notif-btn, #dock-hover-tooltip[data-current-window-id="notif"], #global-toast-container, #top-toast-container, #confirm-toast-backdrop, #confirm-toast-modal, #event-detail-modal-overlay, [aria-modal="true"]';

/** A press beside the open panel closes it, and still does what it was for there. */
function onPressBeside(ev) {
  const at = /** @type {Element} */ (ev.target);
  if (document.body.classList.contains('phone-shell') || at.closest?.(PANEL_KIN)) return;
  closeNotificationCenter({ focus: false });
  // what was pressed gets the focus; where nothing takes it, the bell has it back
  setTimeout(() => {
    if (!_dockAutohide && (!document.activeElement || document.activeElement === document.body)) theBell()?.focus();
  });
}

/** Closes the panel: its ×, Esc, the bell, a press beside it, a phone's way back. With `focus`, the bell
 *  has the focus again (a phone has no bell). */
export function closeNotificationCenter({ focus = true } = {}) {
  const panel = document.getElementById('notif-center-panel');
  document.removeEventListener('pointerdown', onPressBeside, true);
  if (!isShown(panel)) return;
  /** @type {any} */ (panel).pageBack?.(); // an open menu of a card goes with it
  panel.classList.remove('is-open');
  panel.style.display = 'none';
  saveOpenWindowsState();
  if (focus && !document.body.classList.contains('phone-shell')) theBell()?.focus();
}

/** The bell: opens the panel or closes it. Where it stands is the stylesheet's alone (65-index-markup.css,
 *  a phone: notif-lazy.css), so it follows the browser window at every size. */
window.toggleNotificationCenter = function () {
  const panel = document.getElementById('notif-center-panel');
  if (!panel) return;
  if (isShown(panel)) return closeNotificationCenter();
  panel.style.display = 'flex';
  panel.classList.add('is-open');
  document.addEventListener('pointerdown', onPressBeside, true);
  bringToFront(panel);
  renderNotificationCenter();
  loadMyNews(true);
  saveOpenWindowsState();
};

/** What the panel's code (components/notif-center/center.js, loaded when the bell opens) uses of this page. */
export const centerContext = {
  bellEvents: () => bellEvents(),
  hiddenFromBell: (e) => hiddenFromBell(e),
  silenced,
  setSilenced,
  appOfEvent,
  getEventKey,
  isEventChecked,
  foldEvents,
  markRead,
  markAllRead: () => markAllRead(),
  updateNotificationBadge,
  openSignins,
  loadMyNews,
  eventView,
  eventWhen,
  eventPlace,
  openApp: (id) => KibotoEventBus.emit('app:open', { id }),
  close: (opts) => closeNotificationCenter(opts),
};

export const warmNotifCenter = () => import('../notif-center/center.js');

/** Draws the panel: its code loads the first time the bell opens (never with the page). */
export function renderNotificationCenter() {
  const panel = document.getElementById('notif-center-panel');
  if (!isShown(panel) || !state.latestStats) return Promise.resolve(false);
  return warmNotifCenter()
    .then(async (m) => {
      await m.readySignins(centerContext);
      m.renderCenter(panel, centerContext);
      return true;
    })
    .catch((err) => {
      console.warn('[Kiboto] the Notification Center could not load', err);
      return false;
    });
}

document.addEventListener('DOMContentLoaded', () => {
  // never shown: what a phone's Back and tabs press to close a page (phone-shell.js closePage)
  document.getElementById('notif-close-btn')?.addEventListener('click', () => closeNotificationCenter());

  KibotoEventBus.on('stats:updated', () => {
    updateNotificationBadge();
    loadMyNews();
    renderNotificationCenter();
    const tooltip = document.getElementById('dock-hover-tooltip');
    if (tooltip && tooltip.classList.contains('visible') && tooltip.dataset.currentWindowId === 'notif') {
      const notifBtn = document.querySelector('.dock-notif-btn');
      if (notifBtn && window.DockManager && window.DockManager.showTooltip) {
        window.DockManager.showTooltip(notifBtn, 'notif', t('dock.notifications', 'Notifications'), '#i-bell', false);
      }
    }
  });
});
