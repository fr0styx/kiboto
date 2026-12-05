// A signed-in device by its browser and system ("Chrome on Windows") instead of the raw
// User-Agent line; the same reading as backend/services/known_devices.py (re-audit R1).
import { t } from './i18n.js';

// Edge, Opera and Samsung's browser also say "Chrome"; Chrome also says "Safari"
const BROWSERS = [
  ['Edg', 'Edge'],
  ['OPR/', 'Opera'],
  ['SamsungBrowser/', 'Samsung Internet'],
  ['FxiOS/', 'Firefox'],
  ['Firefox/', 'Firefox'],
  ['CriOS/', 'Chrome'],
  ['Chrome/', 'Chrome'],
  ['Safari/', 'Safari'],
];
const SYSTEMS = [
  ['iPhone', 'iPhone'],
  ['iPad', 'iPad'],
  ['Android', 'Android'],
  ['Windows', 'Windows'],
  ['Macintosh', 'Mac'],
  ['CrOS', 'ChromeOS'],
  ['Linux', 'Linux'],
];

/** "Chrome on Windows" for a User-Agent; the line itself when it names neither; '' when empty. */
export function deviceName(userAgent) {
  const ua = String(userAgent || '');
  const system = (SYSTEMS.find(([mark]) => ua.includes(mark)) || [])[1] || '';
  const browser = (BROWSERS.find(([mark]) => ua.includes(mark)) || [])[1] || '';
  if (browser && system) return t('device.on', '{browser} on {system}', { browser, system });
  return browser || system || ua;
}

const SYSTEM_NAMES = new Set(SYSTEMS.map(([, name]) => name));

/** A device as the server stores it (backend/services/known_devices.py describe: "Chrome on Linux",
 *  always in English) in the reader's language; any other text (a program's name, a system alone)
 *  as it is. Rows stored before and after read the same way. */
export function deviceLabel(text) {
  const s = String(text || '');
  const at = s.lastIndexOf(' on ');
  const system = at > 0 ? s.slice(at + 4) : '';
  if (!SYSTEM_NAMES.has(system)) return s;
  return t('device.on', '{browser} on {system}', { browser: s.slice(0, at), system });
}
