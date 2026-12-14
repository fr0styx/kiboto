/**
 * Drive Health's "For me" settings (drivecv-b): kept with the person's account, so they follow
 * them to every device. Temperatures in °C or °F (every temperature Drive Health shows follows it;
 * what is stored and what is typed into a limit stay °C underneath), a drive's Technical details
 * open by themselves, and the days a drive's charts start with.
 */
import { api } from '../api.js';

export const DRIVE_PREFS = Object.freeze({ unit: 'c', technical: false, range: 1 });

function holder() {
  const u = /** @type {any} */ (globalThis).kibotoUser;
  if (!u) return null;
  return u.preferences ? u : u.user && u.user.preferences ? u.user : u;
}

/** The person's own settings, with the defaults filled in. */
export function myDrivePrefs() {
  const own = holder()?.preferences?.drives || {};
  return { ...DRIVE_PREFS, ...own };
}

/** Saves a change (the server keeps the whole set at once); back as it was when the save fails. */
export async function saveMyDrives(change) {
  const before = myDrivePrefs();
  const next = { ...before, ...change };
  const keep = (p) => {
    const h = holder();
    if (h) h.preferences = { ...(h.preferences || {}), drives: p };
  };
  keep(next);
  try {
    await api.put('/api/auth/me/preferences', { drives: next });
  } catch (err) {
    keep(before);
    throw err;
  }
  return next;
}

const isF = (unit) => (unit || myDrivePrefs().unit) === 'f';

/** A temperature in °C as the person reads it: °C, or °F. */
export const inUnit = (c, unit = '') => (isF(unit) ? (Number(c) * 9) / 5 + 32 : Number(c));

/** Back to °C from what the person typed in their unit. */
export const fromUnit = (v, unit = '') => (isF(unit) ? ((Number(v) - 32) * 5) / 9 : Number(v));

/** "°C" or "°F". */
export const unitMark = (unit = '') => (isF(unit) ? '°F' : '°C');

/** "41 °C" or "106 °F", from °C. */
export const degrees = (c, unit = '') => `${Math.round(inUnit(c, unit))} ${unitMark(unit)}`;

/**
 * A translated sentence that says °C ("Temperature: 33–41 °C, average 37.5 °C", "38→41 °C"), in the
 * person's unit: in °F every number before a °C mark is converted and the mark becomes °F. The
 * sentences given here hold only temperatures before their marks.
 */
export function unitText(text, unit = '') {
  const s = String(text);
  if (!isF(unit)) return s;
  const parts = s.split('°C');
  const last = parts.pop();
  const conv = (n) => String(Math.round(inUnit(Number(n.replace(',', '.')), 'f')));
  return parts.map((p) => p.replace(/\d+(?:[.,]\d+)?/g, conv)).join('°F') + (parts.length ? '°F' : '') + last;
}
