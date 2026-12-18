/**
 * The lock screen in every tab of this browser. The tabs share one session, which the server
 * locks and unlocks (backend/session_lock.py), but each tab found out only at its next request:
 * a tab left open stayed on the desktop after another tab locked, and on the lock screen after
 * another tab unlocked, until its password was typed there too.
 *
 * A tab that locks or unlocks now says so to the others ("locked" or "unlocked", nothing else:
 * never a password or a token). A tab told "unlocked" asks the server before it opens the desktop
 * (auth.js), so the message alone unlocks nothing.
 */
const CHANNEL = 'kiboto-lock';
// where a browser without BroadcastChannel says it (a storage event reaches the other tabs)
const STORE = 'kiboto_lock_said';
const SAID = ['locked', 'unlocked', 'logout'];

let _channel = null;
let _listening = false;

/**
 * Calls onSaid('locked' | 'unlocked') when another tab of this browser locks or unlocks.
 * @param {(what: string) => void} onSaid
 */
export function listenLockSync(onSaid) {
  if (_listening || typeof window === 'undefined') return;
  _listening = true;
  const said = (what) => {
    if (SAID.includes(what)) onSaid(what);
  };
  if (typeof BroadcastChannel === 'function') {
    try {
      _channel = new BroadcastChannel(CHANNEL);
      _channel.onmessage = (e) => said(e.data);
    } catch {
      _channel = null;
    }
  }
  window.addEventListener('storage', (e) => {
    if (e.key === STORE && e.newValue) said(String(e.newValue).split(':')[0]);
  });
}

/** Tells the other tabs that this one locked, unlocked, or signed out. @param {'locked' | 'unlocked' | 'logout'} what */
export function sayLock(what) {
  if (!SAID.includes(what)) return;
  if (_channel) {
    try {
      _channel.postMessage(what);
      return;
    } catch {
      // closed: the storage event below still reaches them
    }
  }
  try {
    localStorage.setItem(STORE, `${what}:${Date.now()}`); // the time makes each one a change
  } catch {
    // private mode without storage: the other tabs find out at their next request
  }
}
