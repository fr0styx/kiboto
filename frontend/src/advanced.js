/**
 * Advanced (UX-2, B11 UX-23): one switch per person, kept on the server, that hides the places
 * a household rarely needs (virtual machines, network, hardware) everywhere:
 * Mission Control, the desktop icons, the dock, the phone launcher and Spotlight.
 * Off for family roles and new accounts; on for accounts that had everything before.
 */
import { KibotoEventBus } from './event-bus.js';
import { ADVANCED_OFF, mark } from './hide-marks.js';

// Power (UPS, the night schedule, drive sleep, Wake-on-LAN) is for every admin: a household uses it,
// and its rights still keep it from family roles. Activity's History is for everyone (SET-27).
export const ADVANCED_SECTIONS = ['mgmt-sec-vms', 'mgmt-sec-network', 'mgmt-sec-hardware'];
export const ADVANCED_ROUTES = ['network', 'vms', 'hardware'];
export const ADVANCED_DOCK_APPS = ['vm'];
export const ADVANCED_SPOTLIGHT = [
  'act-quiet-fans',
  'act-perf-fans',
  'act-fan-pct',
  'act-spindown',
  'act-locate-drive',
  'act-isolate-container',
];
const PREF = 'kiboto_advanced';

let _server = null; // the person's setting from /api/auth/me, once known

export function advancedOn() {
  if (typeof _server === 'boolean') return _server;
  try {
    return localStorage.getItem(PREF) !== '0'; // before sign-in: what this browser last showed
  } catch {
    return true;
  }
}

function remember(on) {
  try {
    localStorage.setItem(PREF, on ? '1' : '0');
  } catch {
    /* private window */
  }
}

/** The signed-in person's setting arrived (users.js). */
export function setServerAdvanced(value) {
  if (typeof value !== 'boolean') return;
  _server = value;
  remember(value);
  applyAdvancedEverywhere(value);
}

/** The person flipped the switch: shown at once, saved to their account. */
export async function saveAdvanced(on, api) {
  _server = Boolean(on);
  remember(_server);
  applyAdvancedEverywhere(_server);
  if (typeof api?.put !== 'function') return true;
  try {
    await api.put('/api/auth/me/preferences', { advanced: _server });
    return true;
  } catch {
    return false; // the choice applies here; the caller says that it was not saved
  }
}

export const isAdvancedSection = (s) => ADVANCED_SECTIONS.includes(s);
export const isAdvancedRoute = (r) => ADVANCED_ROUTES.includes(r);

/** Hides or shows the advanced places that are already on screen, and tells the rest. */
export function applyAdvancedEverywhere(on = advancedOn(), root = document) {
  // a page-wide class, so parts drawn later can follow the switch with data-advanced-only (SET-22)
  root.documentElement?.classList.toggle('kb-advanced-off', !on);
  root.querySelectorAll('[data-advanced-section]').forEach((el) => {
    const s = el.dataset.advancedSection;
    if (ADVANCED_SECTIONS.includes(s)) mark(el, ADVANCED_OFF, !on && isAdvancedSection(s));
  });
  root.querySelectorAll('[data-phone-open]').forEach((el) => {
    const r = el.dataset.phoneOpen;
    if (ADVANCED_ROUTES.includes(r)) mark(el, ADVANCED_OFF, !on && isAdvancedRoute(r)); // never over the person's rights
  });
  root.querySelectorAll('[data-advanced-only]').forEach((el) => {
    mark(el, ADVANCED_OFF, !on && !el.classList.contains('is-alert'));
  });
  KibotoEventBus.emit('advanced:changed', { on });
}
