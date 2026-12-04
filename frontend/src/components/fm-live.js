/**
 * Live folders (ADR 0019): a File Explorer window follows the folder it shows. After each listing
 * the window asks the server to watch the folder (only on an awake disk) and renews that every
 * 30 seconds while it stays open; closing the window, or turning "Live folders" off in the View
 * menu, gives the watch back. A change arrives as `dir_changed` on the transfers stream: the
 * window reloads in the background, or, when the folder's disk has gone to sleep, says "This
 * folder changed" with a Refresh button, so nothing wakes the disk unasked. The switch is the
 * person's (account preference `files_live`, on unless turned off).
 */
import '../styles/fm-live-lazy.css';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { t } from '../i18n.js';
import { currentUser } from './fm-view-prefs.js';
import { transferCenter } from './transfer-center.js';

export const RENEW_MS = 30000;

/** Windows that follow a folder in this tab. */
const followers = new Set();
let renewTimer = null;
let unsupported = false;
let busBound = false;
const TAB = `t${Math.random().toString(36).slice(2, 10)}${Date.now().toString(36)}`;

function prefsHolder(user = currentUser()) {
  if (!user) return null;
  return user.preferences ? user : user.user && user.user.preferences ? user.user : user;
}

/** Whether the person wants live folders: their account's choice, else this browser's, else on. */
export function liveEnabled(user = currentUser()) {
  const prefs = prefsHolder(user)?.preferences || {};
  if (typeof prefs.files_live === 'boolean') return prefs.files_live;
  try {
    return localStorage.getItem('kiboto_fm_live') !== '0';
  } catch {
    return true;
  }
}

/** Saves the switch in this browser and the person's account. */
export function saveLiveEnabled(on) {
  try {
    localStorage.setItem('kiboto_fm_live', on ? '1' : '0');
  } catch {
    /* a private window: the account still keeps it */
  }
  const holder = prefsHolder();
  if (!holder) return Promise.resolve(null);
  holder.preferences = { ...(holder.preferences || {}), files_live: Boolean(on) };
  return api.put('/api/auth/me/preferences', { files_live: Boolean(on) }).catch(() => null);
}

/** The id the server knows this window by: this tab and the window's element. */
export function windowKey(fm) {
  return `${TAB}-${fm.windowEl?.id || 'fm'}`.replace(/[^A-Za-z0-9_.:-]/g, '-').slice(0, 80);
}

function trim(d) {
  return String(d || '').replace(/\/+$/, '') || '/';
}

/** The hidden button the View menu presses ("Live folders"), added to the toolbar once. */
export function installLiveToggle(fm) {
  const bar = fm.windowEl?.querySelector('.fm-toolbar');
  if (!bar || bar.querySelector('.fm-btn-live')) return null;
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'fm-tool-btn fm-btn-live fm-moved';
  btn.textContent = t('fmlive.menu', 'Live folders');
  btn.addEventListener('click', () => toggleLive());
  bar.append(btn);
  fm.btnLive = btn;
  showState(fm);
  return btn;
}

/** The button's state and its note (the View menu shows both). */
function showState(fm) {
  const btn = fm.btnLive;
  if (!btn) return;
  const on = liveEnabled();
  btn.classList.toggle('active', on);
  btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  const live = fm._live;
  let note = '';
  if (unsupported) note = t('fmlive.unsupported', "This server can't follow folders. Press Refresh to see changes.");
  else if (on && live?.note === 'unraid_mover')
    note = t(
      'fmlive.unraid_note',
      "On Unraid, files the mover moves between the cache and the array don't show here by themselves. Press Refresh after the mover runs."
    );
  else if (on && live && !live.live && live.reason === 'asleep')
    note = t('fmlive.asleep_note', "Its disk is asleep, so this folder isn't followed. Press Refresh to see changes.");
  else if (on && live && !live.live && live.reason === 'remote')
    note = t('fmlive.remote_note', "Cloud folders and other servers aren't followed. Press Refresh to see changes.");
  else if (on && live && !live.live && /cap$/.test(live.reason || ''))
    note = t('fmlive.cap_note', 'Too many windows follow folders now. Press Refresh to see changes.');
  if (note) btn.dataset.note = note;
  else delete btn.dataset.note;
}

/**
 * After a listing: the window follows its folder now (or stops, when the switch is off). A
 * `renew` keeps the lease and leaves a "This folder changed" bar where it is.
 */
export async function followFolder(fm, { renew = false } = {}) {
  if (!renew) liveBar(fm, false);
  bindBus();
  if (!fm?.windowEl || !fm.currentPath || unsupported || !liveEnabled() || fm._inBin) {
    if (fm?._live?.live) stopFollowing(fm);
    showState(fm);
    return null;
  }
  followers.add(fm);
  const path = fm.currentPath;
  try {
    transferCenter.connect(); // the stream the changes arrive on
    const res = await api.post('/api/fs/live/watch', { path, window: windowKey(fm) });
    if (fm.currentPath !== path) return res; // the window moved on while it asked
    fm._live = { path, ...res };
    if (res?.reason === 'unsupported') unsupported = true;
  } catch {
    fm._live = { path, live: false, reason: 'failed' };
  }
  showState(fm);
  armRenew();
  return fm._live;
}

/** The window closed, or the switch went off: the server gives the watch back. */
export function stopFollowing(fm) {
  followers.delete(fm);
  const was = fm?._live;
  if (fm) fm._live = null;
  if (!followers.size && renewTimer) {
    clearInterval(renewTimer);
    renewTimer = null;
  }
  if (!was?.live) return null;
  return api.post('/api/fs/live/unwatch', { window: windowKey(fm) }).catch(() => null);
}

function armRenew() {
  if (renewTimer || !followers.size) return;
  renewTimer = setInterval(renewAll, RENEW_MS);
}

/** Every following window asks again, so its lease does not run out. */
export function renewAll() {
  for (const fm of [...followers]) {
    if (!fm.windowEl?.isConnected) {
      stopFollowing(fm);
      continue;
    }
    if (fm._live?.live) followFolder(fm, { renew: true });
  }
}

/** The View menu's switch: every window follows, or stops following, at once. */
export function toggleLive() {
  const on = !liveEnabled();
  saveLiveEnabled(on);
  for (const fm of [...followers, ...windowsWithButton()]) {
    if (on) followFolder(fm);
    else stopFollowing(fm);
    showState(fm);
  }
  return on;
}

const buttons = new Set();
function windowsWithButton() {
  return [...buttons].filter((fm) => fm.windowEl?.isConnected);
}

/** Registers a window whose View menu has the switch (so turning it on reaches windows not following). */
export function trackWindow(fm) {
  buttons.add(fm);
}

export function untrackWindow(fm) {
  buttons.delete(fm);
  stopFollowing(fm);
}

/**
 * A followed folder changed: the windows showing it reload in the background (each time: a second
 * change soon after the first must not pass for an echo of it), or offer Refresh while its disk sleeps.
 */
export function onDirChanged(data) {
  const dirs = (data && Array.isArray(data.dirs) ? data.dirs : []).map(trim);
  if (!dirs.length) return;
  for (const fm of followers) {
    if (!dirs.includes(trim(fm.currentPath)) || !fm.windowEl?.isConnected) continue;
    if (data.asleep) liveBar(fm, true);
    else fm.refresh({ background: true });
  }
}

function bindBus() {
  if (busBound) return;
  busBound = true;
  KibotoEventBus.on('fm:live', onDirChanged);
}

/** "This folder changed. Refresh": a bar above the list, for a folder on a sleeping disk. */
export function liveBar(fm, show) {
  let bar = fm?.windowEl?.querySelector('.fm-live-bar');
  if (!show) {
    if (bar) bar.hidden = true;
    return bar || null;
  }
  const header = fm.colMtime && fm.colMtime.closest('.fm-header-row');
  if (!bar && header) {
    bar = document.createElement('div');
    bar.className = 'fm-bin-bar fm-live-bar';
    bar.setAttribute('role', 'status');
    const note = document.createElement('span');
    note.textContent = t('fmlive.changed', 'This folder changed.');
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-pill-toggle is-small fm-live-refresh';
    btn.textContent = t('fmlive.refresh', 'Refresh');
    btn.title = t('fmlive.refresh_hint', 'Its disk is asleep: refreshing wakes it');
    btn.addEventListener('click', () => {
      bar.hidden = true;
      fm.refresh();
    });
    bar.append(note, btn);
    header.before(bar);
  }
  if (bar) bar.hidden = false;
  return bar || null;
}

/** For tests: forget this tab's state. */
export function _resetLive() {
  followers.clear();
  buttons.clear();
  if (renewTimer) clearInterval(renewTimer);
  renewTimer = null;
  unsupported = false;
  busBound = false;
}
