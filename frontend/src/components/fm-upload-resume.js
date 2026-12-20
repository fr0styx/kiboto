/**
 * Uploads that carry on after the phone sleeps (ADR 0023): what the upload queue needs to pick up
 * where it stopped. A file is known again by its fingerprint (SHA-256 of its size, first and last
 * MiB, the same as the server's); each piece carries its SHA-256 so a damaged one is sent again;
 * a failed piece is tried again after 2, 5, 15 and 30 seconds, and not while the page is hidden;
 * the unfinished uploads (names, sizes, ids and folders, never contents) are kept in this
 * browser so the next visit can ask for the same files again; while uploading with the page in
 * front the screen is kept on, with a button to let it turn off. When the desktop locks (by itself
 * after a while, or by hand) the upload pauses, and it carries on by itself once it is unlocked:
 * the server refuses a locked session's requests, and those refusals are not counted as failures.
 */
import { t } from '../i18n.js';
import { currentUser } from './fm-view-prefs.js';

export const FINGERPRINT_SPAN = 1024 * 1024;
const STORE = 'kb.uploads';
const KEEP = 50;
const KEEP_MS = 72 * 3600 * 1000; // the server keeps an unfinished upload this long after its last piece

/** How long to wait between tries; tests make it instant. */
export const timing = {
  waits: [2000, 5000, 15000, 30000],
  /** @param {number} ms */
  sleep: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
};

/** @param {ArrayBuffer} buf */
async function hex(buf) {
  const h = await crypto.subtle.digest('SHA-256', buf);
  return [...new Uint8Array(h)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

/** @param {any} blob */
function canHash(blob) {
  return (
    typeof crypto !== 'undefined' && Boolean(crypto.subtle) && Boolean(blob) && typeof blob.arrayBuffer === 'function'
  );
}

/** A piece's SHA-256, or '' where the browser can't tell (then the server checks the whole file). */
export async function pieceSha(blob) {
  if (!canHash(blob)) return '';
  try {
    return await hex(await blob.arrayBuffer());
  } catch {
    return '';
  }
}

/**
 * The file's fingerprint: "f1:" + SHA-256 of "<size>:", its first MiB and its last MiB.
 * @param {any} file
 */
export async function fingerprint(file) {
  if (!file || typeof file.slice !== 'function') return '';
  const size = Number(file.size) || 0;
  const head = file.slice(0, Math.min(size, FINGERPRINT_SPAN));
  if (!canHash(head)) return '';
  try {
    const parts = [new TextEncoder().encode(`${size}:`), new Uint8Array(await head.arrayBuffer())];
    if (size > FINGERPRINT_SPAN) {
      parts.push(
        new Uint8Array(await file.slice(Math.max(FINGERPRINT_SPAN, size - FINGERPRINT_SPAN), size).arrayBuffer())
      );
    }
    const all = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
    let at = 0;
    for (const p of parts) {
      all.set(p, at);
      at += p.length;
    }
    return `f1:${await hex(all.buffer)}`;
  } catch {
    return '';
  }
}

/** @typedef {{ id: string, name: string, size: number, lastModified: number, dir: string, fingerprint: string, owner?: string, at?: number }} Kept */

/** The unfinished uploads this browser knows of. @returns {Kept[]} */
export function remembered() {
  try {
    const v = JSON.parse(localStorage.getItem(STORE) || '[]');
    const now = Date.now();
    return Array.isArray(v) ? v.filter((e) => e && e.id && now - (Number(e.at) || 0) < KEEP_MS) : [];
  } catch {
    return [];
  }
}

/** @param {Kept[]} list */
function save(list) {
  try {
    if (list.length) localStorage.setItem(STORE, JSON.stringify(list.slice(-KEEP)));
    else localStorage.removeItem(STORE);
  } catch {
    /* a private window keeps nothing: the server still finds a re-picked file */
  }
}

export function uploadOwner() {
  const user = currentUser();
  return String(user?.username || user?.user?.username || '').toLowerCase();
}

const sending = new Set();
const lockName = (id) => 'kb.upload:' + id;

/** Only the tab holding the transfer may send, finish or cancel its pieces.
 * Web Locks are released by the browser when a page closes. */
export async function withUploadLock(id, send) {
  const busy = () => new Error(t('fmup.in_progress', 'This upload is already running. Check the other window.'));
  if (sending.has(id)) throw busy();
  if (!navigator.locks?.request) return send();
  return navigator.locks.request(lockName(id), { ifAvailable: true }, (lock) => {
    if (!lock) throw busy();
    return send();
  });
}

/** Exclude transfers held by other tabs in this browser too. */
export async function pendingUploadCount() {
  if (!navigator.locks?.query) return unfinishedCount();
  try {
    const { held } = await navigator.locks.query();
    return unfinishedCount(new Set(held?.map((lock) => lock.name)));
  } catch {
    return unfinishedCount();
  }
}

/** Other accounts and old records without an owner stay out of the reminder.
 * The server can still resume a reselected file by fingerprint. */
export function unfinishedCount(held = new Set()) {
  const owner = uploadOwner();
  return owner
    ? remembered().filter((e) => e.owner === owner && !sending.has(e.id) && !held.has(lockName(e.id))).length
    : 0;
}

/** @param {Kept} entry */
export function beginUpload(entry) {
  remember(entry);
  sending.add(entry.id);
  return () => sending.delete(entry.id);
}

/** @param {Kept} entry */
export function remember(entry) {
  save([...remembered().filter((e) => e.id !== entry.id), { owner: uploadOwner(), ...entry, at: Date.now() }]);
}

/** @param {string} id */
export function forgetUpload(id) {
  save(remembered().filter((e) => e.id !== id));
}

export function pageHidden() {
  return typeof document !== 'undefined' && document.visibilityState === 'hidden';
}

/** Resolves once the page is in front again (at once when it is). */
export function whenVisible() {
  if (!pageHidden()) return Promise.resolve();
  return new Promise((resolve) => {
    const on = () => {
      if (pageHidden()) return;
      document.removeEventListener('visibilitychange', on);
      resolve(undefined);
    };
    document.addEventListener('visibilitychange', on);
  });
}

/** Whether the desktop is locked: the server refuses this session's requests until it is unlocked. */
export function desktopLocked() {
  return typeof document !== 'undefined' && document.documentElement.classList.contains('is-desktop-locked');
}

/** Resolves once the desktop is unlocked (at once when it is not locked). */
export function whenUnlocked() {
  if (!desktopLocked()) return Promise.resolve();
  return new Promise((resolve) => {
    const watch = new MutationObserver(() => {
      if (desktopLocked()) return;
      watch.disconnect();
      resolve(undefined);
    });
    watch.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
  });
}

/** The server's "this session is locked" while the lock screen shows: wait for the unlock, then go on. */
export function lockedOut(err) {
  return Boolean(err) && Number(err.status) === 423 && desktopLocked();
}

/**
 * Runs `call` once the desktop is unlocked, and again after the next unlock when the server refused
 * it because the desktop locked meanwhile.
 * @template T
 * @param {() => Promise<T>} call
 * @returns {Promise<T>}
 */
export async function whileUnlocked(call) {
  for (;;) {
    await whenUnlocked();
    try {
      return await call();
    } catch (err) {
      if (!lockedOut(err)) throw err;
    }
  }
}

/** Whether a failed request is worth sending again: the network went, the server was busy or
 * restarting, or a piece arrived damaged. A refusal (no space, no right, name taken) is not. */
export function retryable(err) {
  if (!err) return false;
  if (err instanceof TypeError || err.name === 'AbortError' || err.error === 'timeout') return true;
  if (err.error === 'chunk_checksum') return true;
  const s = Number(err.status) || 0;
  return s === 408 || s === 429 || (s >= 500 && s !== 501 && s !== 507);
}

/** Two pieces at a time; one where the browser says the connection is slow or metered. */
export function lanes() {
  const c = /** @type {any} */ (typeof navigator !== 'undefined' ? navigator : {}).connection;
  if (c && (c.saveData || /(^|-)(2g|3g)$/.test(String(c.effectiveType || '')))) return 1;
  return 2;
}

/**
 * Keeps the screen on while an upload runs with the page in front (Screen Wake Lock), with a
 * small bar to let it turn off. Nothing happens where the browser has no wake lock.
 */
export class ScreenKeeper {
  constructor() {
    /** @type {any} */
    this.lock = null;
    this.on = false;
    this.declined = false;
    /** @type {HTMLElement | null} */
    this.bar = null;
    this._again = () => {
      if (this.on && !this.declined && !pageHidden()) this.request();
    };
  }

  static supported() {
    return typeof navigator !== 'undefined' && Boolean(/** @type {any} */ (navigator).wakeLock);
  }

  async request() {
    try {
      this.lock = await /** @type {any} */ (navigator).wakeLock.request('screen');
    } catch {
      this.lock = null; // refused (low battery, a hidden page): the upload goes on anyway
    }
  }

  start() {
    if (this.on || !ScreenKeeper.supported()) return;
    this.on = true;
    document.addEventListener('visibilitychange', this._again);
    this.request();
    this.showBar();
  }

  showBar() {
    const bar = document.createElement('div');
    bar.className = 'fm-wake-bar';
    bar.setAttribute('role', 'status');
    const text = document.createElement('span');
    text.textContent = t('fmup.wake_on', 'The screen stays on while uploading.');
    const off = document.createElement('button');
    off.type = 'button';
    off.className = 'btn-pill-toggle';
    off.textContent = t('fmup.wake_off', 'Let the screen turn off');
    off.addEventListener('click', () => this.letOff());
    bar.append(text, off);
    document.body.appendChild(bar);
    this.bar = bar;
  }

  letOff() {
    this.declined = true;
    this.release();
    this.bar?.remove();
    this.bar = null;
  }

  release() {
    try {
      this.lock?.release?.();
    } catch {
      /* already let go by the browser */
    }
    this.lock = null;
  }

  stop() {
    this.on = false;
    document.removeEventListener('visibilitychange', this._again);
    this.release();
    this.bar?.remove();
    this.bar = null;
  }
}
