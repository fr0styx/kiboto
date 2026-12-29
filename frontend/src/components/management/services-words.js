/**
 * What the page Services and logs calls things: the services by name, what each is for, what is missing
 * while one is stopped, and times as the log needs them (services-page.js and services-log.js).
 */
import { clockPrefs, formatDate, formatTime, toDate } from '../../format.js';
import { t } from '../../i18n.js';
import { serverSaid } from '../../server-text.js';

const SECOND = 1e6; // the log's times are millionths of a second

/**
 * A service: [its name, what it is for, what does not work while it is stopped]. `since` = the line ends
 * with since when it runs; `off` = where it is switched, for a part that runs without doing its work.
 * @type {Record<string, { name: () => string, note: () => string, lost?: (more: any) => string, since?: boolean, off?: () => string }>}
 */
export const PARTS = {
  kiboto: { name: () => 'Kiboto', note: () => t('svl.d_kiboto', 'This page and its apps'), since: true },
  'kiboto-door': {
    name: () => t('svl.n_door', 'Root service'),
    note: () => t('svl.d_door', 'Does what needs full rights'),
    lost: () => t('svl.l_door', 'Kiboto can’t change anything on the system.'),
    since: true,
  },
  'kiboto-screen': {
    name: () => t('svl.n_screen', 'The machine’s own screen'),
    note: () => t('svl.d_screen', 'The picture on a connected monitor'),
    lost: () => t('svl.l_screen', 'A connected monitor shows only the sign-in line.'),
  },
  smbd: {
    name: () => t('svl.n_smbd', 'Windows and Mac'),
    note: () => 'Samba',
    lost: () => t('svl.l_smbd', 'Windows and Mac computers can’t open the shared folders.'),
    since: true,
  },
  nmbd: {
    name: () => t('svl.n_nmbd', 'Windows names'),
    note: () => t('svl.d_nmbd', 'Older Windows computers find this machine by name'),
    lost: () => t('svl.l_nmbd', 'Older Windows computers may not find this machine by its name.'),
  },
  'nfs-server': {
    name: () => 'Linux',
    note: () => 'NFS',
    lost: () => t('svl.l_nfs', 'Linux computers can’t open the shared folders.'),
    since: true,
  },
  docker: {
    name: () => 'Docker',
    note: () => t('svl.d_docker', 'Runs your apps'),
    lost: () => t('svl.l_docker', 'Kiboto can’t start, stop or show apps, and some may not run.'),
    since: true,
  },
  'kiboto-pools': {
    name: () => t('mgmt.topo_title', 'Pools'),
    note: () => t('svl.d_pools', 'All open since the start'),
    lost: () => t('svl.l_pools', 'At least one pool did not open. The shared folders and apps on it are missing.'),
  },
  'zfs-zed': {
    name: () => t('svl.n_zed', 'ZFS watcher'),
    note: () => t('svl.d_zed', 'Reports a pool’s faults'),
    lost: () => t('svl.l_zed', 'Kiboto may hear of a pool’s fault later than usual.'),
  },
  smartmontools: {
    name: () => t('svl.n_smart', 'Drive health'),
    note: () => t('svl.d_smart', 'Reads the drives’ own records'),
    lost: () => t('svl.l_smart', 'A warning from a drive itself may come late.'),
  },
  'kiboto-name': {
    name: () => t('svl.n_name', 'Name on the network'),
    note: () => t('svl.d_name', 'Other devices find this machine by its name'),
    lost: (more) =>
      more?.address
        ? t('svl.l_name_at', 'The address {address} does not work. The number address still does.', more)
        : t('svl.l_name', 'The name address does not work. The number address still does.'),
  },
  'systemd-resolved': {
    name: () => t('svl.n_resolved', 'Name lookup'),
    note: () => t('svl.d_resolved', 'Finds addresses on the internet'),
    lost: () => t('svl.l_resolved', 'Addresses on the internet may not be found, so updates and apps can fail.'),
  },
  'kiboto-firewall': {
    name: () => t('svl.n_firewall', 'Firewall'),
    note: () => t('svl.d_firewall', 'On since the start'),
    lost: () => t('svl.l_firewall', 'The rules you set for the network may not apply.'),
    off: () => t('svl.firewall_off', 'Turned off under Security'),
  },
  ssh: {
    name: () => t('svl.n_ssh', 'Remote shell (SSH)'),
    note: () => t('svl.d_ssh', 'Turned on under Security'),
    lost: () => t('svl.l_ssh', 'Nobody can sign in over SSH.'),
  },
  'systemd-timesyncd': {
    name: () => t('svl.n_clock', 'Clock'),
    note: () => t('svl.d_clock', 'Set from the internet'),
    lost: () => t('svl.l_clock', 'The clock may slowly go wrong.'),
  },
  'unattended-upgrades': {
    name: () => t('svl.n_fixes', 'Security fixes'),
    note: () => t('svl.d_fixes', 'Installs them every night'),
    lost: () => t('svl.l_fixes', 'Debian’s security fixes are not installed by themselves.'),
    off: () => t('svl.fixes_off', 'Turned off under Updates'),
  },
};

/** The groups in the page's order, in two columns on a wide page. @type {Array<Array<[string, () => string]>>} */
export const COLUMNS = [
  [
    ['core', () => 'Kiboto'],
    ['shares', () => t('svl.g_shares', 'Shared folders')],
    ['system', () => t('svl.g_system', 'System')],
  ],
  [
    ['apps', () => t('svl.g_apps', 'Apps')],
    ['network', () => t('svl.g_network', 'Network')],
    ['storage', () => t('svl.g_drives', 'Drives')],
  ],
];

/** Who wrote a line: a service's name here, Linux itself, or the unit as the system calls it. */
export function partName(part, who = '') {
  if (part === 'kernel') return t('svl.n_kernel', 'Core (kernel)');
  return PARTS[part]?.name() || who.replace(/\.service$/, '') || t('svl.n_other', 'System');
}

/** The part's words in a name for the selection: "Samba" and "Linux" alone say too little there. */
export function partChoice(part) {
  if (part === 'smbd') return t('svl.c_smbd', 'Shared folders: Windows and Mac');
  if (part === 'nfs-server') return t('svl.c_nfs', 'Shared folders: Linux');
  return partName(part);
}

const ms = (at) => at / 1000;

/** "14:14:06": a line's time, to the second. */
export const clock = (at) => formatTime(ms(at), { hour: '2-digit', minute: '2-digit', second: '2-digit' });

/** "14:14": for a span of time. */
export const hour = (at) => formatTime(ms(at));

/** "12 December", with the year when it is another one. */
export function day(at) {
  const year = toDate(ms(at))?.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' };
  return formatDate(ms(at), /** @type {Intl.DateTimeFormatOptions} */ ({ day: 'numeric', month: 'long', ...year }));
}

export const sameDay = (a, b) => formatDate(ms(a)) === formatDate(ms(b));

/** "Today", "Yesterday" or the date. */
export function dayWord(at, now = Date.now() * 1000) {
  if (sameDay(at, now)) return t('svl.today', 'Today');
  return sameDay(at, now - 86400 * SECOND) ? t('svl.yesterday', 'Yesterday') : day(at);
}

/** "14:12" today, "12 December, 14:12" before. */
export const moment = (at) => (sameDay(at, Date.now() * 1000) ? hour(at) : `${day(at)}, ${hour(at)}`);

/** The same after "since": a language may want its own words around a time and a date ("desde las 14:12", "seit
 *  dem 12. Dezember, 14:12"). */
export const from = (at) =>
  sameDay(at, Date.now() * 1000)
    ? t('svl.from_time', '{time}', { time: hour(at) })
    : t('svl.from_date', '{date}, {time}', { date: day(at), time: hour(at) });

/** "12 Dec": under the bars, where three of them stand beside each other. */
export const dayShort = (at) =>
  formatDate(ms(at), /** @type {Intl.DateTimeFormatOptions} */ ({ day: 'numeric', month: 'short' }));

/** Seconds since midnight, as the person's clock shows them. */
function shown(at) {
  const zone = clockPrefs().timeZone || undefined;
  const parts = new Intl.DateTimeFormat('en', {
    hour: 'numeric',
    minute: 'numeric',
    second: 'numeric',
    hourCycle: 'h23',
    timeZone: zone,
  }).formatToParts(new Date(ms(at)));
  const n = (type) => Number(parts.find((p) => p.type === type)?.value || 0);
  return n('hour') * 3600 + n('minute') * 60 + n('second');
}

/** The first moment of the day `at` is in, on the person's clock (its zone may not be this browser's). On a day the
 *  clocks change, midnight is an hour nearer or farther than the clock says. */
export function midnight(at) {
  const guess = (Math.floor(at / SECOND) - shown(at)) * SECOND;
  const off = shown(guess);
  return guess + (off > 43200 ? 86400 - off : -off) * SECOND;
}

/** Why the server did not do it, in the page's own words where it says how. */
export function whyOf(err) {
  const known = {
    log_busy: () => t('svl.err_busy', 'The log is being read already. Try again in a moment.'),
    log_not_read: () => t('svl.err_not_read', 'The system’s log did not answer.'),
    service_not_restarted: () => t('svl.err_not_started', 'Its log says why.'),
  }[err?.error];
  return known ? known() : serverSaid(err?.body, err instanceof Error ? err.message : String(err));
}
