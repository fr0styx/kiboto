/**
 * The player's per-person settings: subtitle look, sync offsets, the languages picked last, the
 * quality, surround and night mode choices, how styled subtitles show, skipping intros by
 * themselves, volume and speed. They follow the person to every device: kept with
 * their account (preferences.player, Videos P1-9) and in this browser under their id, so the player
 * starts at once. Each file's subtitle timing stays in this browser only.
 */
import { api } from '../../api.js';

const BASE = 'kiboto_player'; // gitleaks:allow (a storage key name)
const MAX_SYNC = 100;
const MAX_LANGS = 40;
export const SEND_DELAY_MS = 1000; // a burst of changes (dragging the volume) is sent once

export const SUB_SIZES = ['s', 'm', 'l', 'xl'];
export const SUB_BGS = ['shadow', 'box', 'none'];
export const SUB_POSITIONS = ['bottom', 'raised', 'top'];
export const SUB_STYLES = ['made', 'mine']; // styled tracks: as the film made them, or in the person's look
const QUALITIES = ['original', '1080', '720', 'phone'];
const LANG = /^[A-Za-z]{2,3}([-_][A-Za-z0-9]{2,8})?$/;

export const DEFAULTS = Object.freeze({
  subSize: 'm',
  subBg: 'shadow',
  subPos: 'bottom',
  subsByAudio: {}, // audio language -> subtitle language or 'off'
  subsLang: null, // the last subtitle language picked (any audio)
  audioLang: null,
  quality: null,
  surround: false,
  night: false, // night mode: loud scenes quieter, voices clearer
  subStyle: 'made',
  autoSkip: false, // a known intro is skipped without pressing Skip intro (off unless turned on)
  allAudio: false, // all audio tracks in one stream: the sound switches at once (off unless turned on)
  volume: 1,
  speed: 1,
  sync: {}, // file path -> seconds (+ later, - earlier); this browser only
  audioDelayMs: 0, // per-browser Bluetooth/output audio delay in ms
});

/** The names kept with the account (everything but the per-browser timing). */
export const ACCOUNT_NAMES = Object.freeze(Object.keys(DEFAULTS).filter((k) => k !== 'sync' && k !== 'audioDelayMs'));

let _timer = /** @type {any} */ (null);

const signedIn = () => /** @type {any} */ (globalThis).kibotoUser || null;

function storageKey(user = signedIn()) {
  const id = user && (user.id || (user.user && user.user.id));
  return id ? `${BASE}:${id}` : BASE;
}

function holderOf(user) {
  if (!user) return null;
  return user.preferences ? user : user.user && user.user.preferences ? user.user : user;
}

/** The account's player settings (only the names it keeps, without empty ones). */
export function accountPrefs(user = signedIn()) {
  const p = holderOf(user)?.preferences?.player;
  if (!p || typeof p !== 'object') return {};
  return Object.fromEntries(Object.entries(p).filter(([k, v]) => ACCOUNT_NAMES.includes(k) && v != null));
}

const short = (v) => (typeof v === 'string' && v.length <= 16 ? v : null);

/** What the account takes: the same settings, each within what the NAS accepts. */
export function forAccount(prefs) {
  const byAudio = Object.entries(prefs.subsByAudio || {})
    .filter(([k, v]) => short(k) && short(v))
    .slice(-MAX_LANGS);
  return {
    subSize: SUB_SIZES.includes(prefs.subSize) ? prefs.subSize : null,
    subBg: SUB_BGS.includes(prefs.subBg) ? prefs.subBg : null,
    subPos: SUB_POSITIONS.includes(prefs.subPos) ? prefs.subPos : null,
    subsByAudio: Object.fromEntries(byAudio),
    subsLang: short(prefs.subsLang),
    audioLang: LANG.test(String(prefs.audioLang || '')) ? prefs.audioLang : null,
    quality: QUALITIES.includes(prefs.quality) ? prefs.quality : null,
    surround: Boolean(prefs.surround),
    night: Boolean(prefs.night),
    subStyle: SUB_STYLES.includes(prefs.subStyle) ? prefs.subStyle : null,
    autoSkip: Boolean(prefs.autoSkip),
    allAudio: Boolean(prefs.allAudio),
    volume: Math.max(0, Math.min(1, Number(prefs.volume ?? 1) || 0)),
    speed: Math.max(0.25, Math.min(4, Number(prefs.speed) || 1)),
  };
}

export function loadPrefs(storage = globalThis.localStorage, user = undefined) {
  const who = user === undefined ? signedIn() : user;
  let saved;
  try {
    const parsed = JSON.parse(storage.getItem(storageKey(who)) || '{}');
    saved = parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    saved = {};
  }
  const out = { ...DEFAULTS, ...saved, ...accountPrefs(who) };
  // "Automatic" is kept as null: an account that says so wins over this browser's older pick (FM-25)
  const kept = holderOf(who)?.preferences?.player;
  if (kept && typeof kept === 'object' && 'quality' in kept && kept.quality == null) out.quality = null;
  return out;
}

/** Sends the account's copy a moment after the last change (only for the person signed in). */
function send(next, who) {
  const holder = holderOf(who);
  if (!holder || who !== signedIn()) return;
  const player = forAccount(next);
  holder.preferences = { ...(holder.preferences || {}), player };
  clearTimeout(_timer);
  _timer = setTimeout(() => {
    Promise.resolve()
      .then(() => api.put('/api/auth/me/preferences', { player }))
      .catch(() => {}); // offline: this browser still has it, the next change sends it
  }, SEND_DELAY_MS);
}

export function savePrefs(patch, storage = globalThis.localStorage, user = undefined) {
  const who = user === undefined ? signedIn() : user;
  const next = { ...loadPrefs(storage, who), ...patch };
  const keys = Object.keys(next.sync || {});
  if (keys.length > MAX_SYNC) {
    const sync = { ...next.sync };
    keys.slice(0, keys.length - MAX_SYNC).forEach((k) => delete sync[k]);
    next.sync = sync;
  }
  try {
    storage.setItem(storageKey(who), JSON.stringify(next));
  } catch {
    // private mode or full storage: the choice lasts for this visit (and the account keeps it)
  }
  if (Object.keys(patch).some((k) => ACCOUNT_NAMES.includes(k))) send(next, who);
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
