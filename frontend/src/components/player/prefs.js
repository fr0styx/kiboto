/**
 * The player's per-person settings: subtitle look, sync offsets, the languages picked last, the
 * quality and surround choice. Kept in this browser under the signed-in person's id (the account
 * preferences take only named keys, and none is meant for the player yet).
 */
const BASE = 'kiboto_player'; // gitleaks:allow (a storage key name)
const MAX_SYNC = 100;

export const SUB_SIZES = ['s', 'm', 'l', 'xl'];
export const SUB_BGS = ['shadow', 'box', 'none'];
export const SUB_POSITIONS = ['bottom', 'raised', 'top'];

export const DEFAULTS = Object.freeze({
  subSize: 'm',
  subBg: 'shadow',
  subPos: 'bottom',
  subsByAudio: {}, // audio language -> subtitle language or 'off'
  subsLang: null, // the last subtitle language picked (any audio)
  audioLang: null,
  quality: null,
  surround: false,
  volume: 1,
  sync: {}, // file path -> seconds (+ later, - earlier)
});

function storageKey(user = /** @type {any} */ (globalThis).kibotoUser) {
  const id = user && (user.id || (user.user && user.user.id));
  return id ? `${BASE}:${id}` : BASE;
}

export function loadPrefs(storage = globalThis.localStorage, user) {
  try {
    const saved = JSON.parse(storage.getItem(storageKey(user)) || '{}');
    return { ...DEFAULTS, ...(saved && typeof saved === 'object' ? saved : {}) };
  } catch {
    return { ...DEFAULTS };
  }
}

export function savePrefs(patch, storage = globalThis.localStorage, user) {
  const next = { ...loadPrefs(storage, user), ...patch };
  const keys = Object.keys(next.sync || {});
  if (keys.length > MAX_SYNC) {
    const sync = { ...next.sync };
    keys.slice(0, keys.length - MAX_SYNC).forEach((k) => delete sync[k]);
    next.sync = sync;
  }
  try {
    storage.setItem(storageKey(user), JSON.stringify(next));
  } catch {
    // private mode or full storage: the choice lasts for this visit
  }
  return next;
}

export function syncFor(prefs, path) {
  const v = Number(prefs && prefs.sync && prefs.sync[path]);
  return Number.isFinite(v) ? v : 0;
}

/** The next value in a list, wrapping around (Size: S, M, L, XL, S …). */
export function cycle(list, value) {
  const i = list.indexOf(value);
  return list[(i + 1) % list.length];
}
