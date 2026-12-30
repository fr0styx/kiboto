/**
 * Settings' Overview (setui-a; setcv-a: the SettingsHome board): the account card, four tiles of what
 * needs a look (updates, drive health, the last backup, alerts), every group as a card with a live
 * line about it, and what people changed lately. The tiles come from answers the page already reads
 * (the status box's status and protection, the daily update check, the live readings' events); the
 * cards' lines from a few small reads this person may make, at most once in five minutes. No drive
 * is read for any of it.
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { eventView, eventWhen, needsALook } from '../../event-view.js';
import { formatDateTime } from '../../format.js';
import { getLanguage, SUPPORTED_LANGUAGES, t } from '../../i18n.js';
import { canOpen, currentUser, hasScope } from '../../route-access.js';
import { state } from '../../state.js';
import { hiddenFromBell } from '../dock/notifications.js';
import { formatRole, paintAvatar } from '../session.js';
import { awaitingFirstCopy, driveCounts, drivesLook, drivesUnread, noConfirmedCopy } from './status-box.js';
import { addLateIcons } from '../../icons/late-icons.js';
import { openPhoneGroupList } from './settings-nav.js';

addLateIcons(); // the Updates tile's icon is not in the first load (budgetmv)

const WEEK_S = 7 * 24 * 3600;

// a change's area (activity-rows.js AREAS) -> the Settings page that holds it
export const AREA_PAGE = {
  accounts: 'you/account',
  desktop: 'you/look',
  people: 'people',
  family: 'people',
  sharing: 'folders',
  storage: 'storage',
  drives: 'storage',
  backup: 'backup',
  ai: 'apps', // the Apps page: each app's own settings (setui-b)
  vms: 'apps',
  network: 'network',
  security: 'security/security',
  connections: 'security/keys',
  notifications: 'apps', // the Notification Center's own Settings: a row on the Apps page (notifcv-a)
  hardware: 'hardware',
  system: 'system',
};

const el = (root, id) => (/** @type {HTMLElement | null} */ (root.getElementById ? root.getElementById(id) : null));

/** Opens a page of Settings by its address ("you/look", or a group: its first page). */
export function openPage(page) {
  return /** @type {any} */ (window).openManagementSection?.(`settings/${page}`);
}

/** "signed in on 3 devices": the person's sessions, one per device (as My activity counts them). */
export function devicesLine(sessions) {
  const list = Array.isArray(sessions) ? sessions : [];
  const n = new Set(list.map((x) => String(x?.user_agent || x?.id || ''))).size;
  return n
    ? t('setcv.signed_in_on', 'signed in on {devices}', {
        devices: t('actv.n_devices', '{n, plural, one {# device} other {# devices}}', { n }),
      })
    : '';
}

/** The card of the person signed in: picture, name, role, whether two-step sign-in is on, and on how
 *  many devices they are signed in (once that answer is in). On a phone it is one row instead, the
 *  picture and the name opening My account (polish-b, the SettingsPhone board). */
export function paintAccount(root = document, user = currentUser(), devices = '') {
  const card = el(root, 'mgmt-home-account');
  if (!card) return false;
  card.hidden = !user;
  const me = el(root, 'mgmt-home-me');
  if (me) me.hidden = !user;
  if (!user) return false;
  const meName = me?.querySelector('.mgmt-home-row-name');
  if (meName) meName.textContent = user.display_name || user.username || '';
  const mePic = /** @type {HTMLElement | null | undefined} */ (me?.querySelector('.mgmt-home-avatar'));
  if (mePic) paintAvatar(mePic, user);
  const name = el(root, 'mgmt-home-name');
  if (name) name.textContent = user.display_name || user.username || '';
  const line = el(root, 'mgmt-home-account-line');
  const twoStep = user.mfa_enabled
    ? t('setx.two_step_on', 'two-step sign-in on')
    : t('setx.two_step_off', 'two-step sign-in off');
  if (line)
    line.textContent = [formatRole(user.role_id || user.role || ''), twoStep, devices].filter(Boolean).join(' · ');
  const pic = el(root, 'mgmt-home-avatar');
  if (pic) paintAvatar(pic, user);
  return true;
}

// the four tiles: id, icon, name, its button's words and the place its button opens (data-route: the
// tile hides for whoever may not open that place)
const TILES = [
  ['updates', '#i-refresh', 'setx.t_updates', 'Updates', 'setx.t_updates_act', 'See what’s new', ''],
  ['drives', '#i-disk', 'setx.t_drives', 'Storage health', 'setx.t_drives_act', 'Open Drive health', 'storage'],
  ['backup', '#i-save', 'setx.t_backup', 'Last backup', 'mgmt.sidebar_backup', 'Backup', 'backup'],
  ['alerts', '#i-bell', 'setx.t_alerts', 'Alerts', 'setx.t_alerts_act', 'See alerts', ''],
];

/** Draws the four tiles of Needs a look (updates, drive health, last backup, alerts), hidden until each has its answer. */
export function drawTiles(root = document) {
  const box = el(root, 'mgmt-home-tiles');
  if (!box || box.querySelector('.mgmt-home-tile')) return false;
  for (const [id, icon, key, en, actKey, actEn, route] of TILES) {
    const tile = document.createElement('article');
    tile.className = 'mgmt-home-tile';
    tile.id = `mgmt-home-t-${id}`;
    if (route) tile.dataset.route = route;
    tile.hidden = true;
    const kind = document.createElement('span');
    kind.className = 'mgmt-home-kind';
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'ic ic-14');
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', icon);
    svg.append(use);
    const label = document.createElement('span');
    label.setAttribute('data-i18n', key);
    label.textContent = t(key, en);
    kind.append(svg, label);
    const big = document.createElement('strong');
    big.className = 'mgmt-home-big';
    big.id = `mgmt-home-${id}-big`;
    const note = document.createElement('span');
    note.className = 'mgmt-home-note';
    note.id = `mgmt-home-${id}-note`;
    const act = document.createElement('button');
    act.type = 'button';
    act.className = 'btn-pill-toggle mgmt-home-act';
    act.id = `mgmt-home-${id}-act`;
    const words = document.createElement('span');
    words.className = 'mgmt-home-act-tx'; // on a phone the whole tile is the button, its words read out only
    words.textContent = t(actKey, actEn);
    act.append(words);
    tile.append(kind, big, note, act);
    box.append(tile);
  }
  return true;
}

/**
 * One tile: shown or not, its big line, its note, its tone (warn asks for a look) and its button.
 * @param {{ shown: boolean, big?: string, note?: string, warn?: boolean, act?: (() => void) | null, actText?: string }} o
 */
function setTile(root, id, o) {
  const tile = el(root, `mgmt-home-t-${id}`);
  if (!tile) return;
  tile.hidden = !o.shown || tile.dataset.noAccess === '1';
  if (!o.shown) return;
  const big = el(root, `mgmt-home-${id}-big`);
  if (big) big.textContent = o.big || '—';
  const note = el(root, `mgmt-home-${id}-note`);
  if (note) note.textContent = o.note || '';
  tile.dataset.tone = o.warn ? 'warn' : 'ok';
  const btn = el(root, `mgmt-home-${id}-act`);
  if (btn) {
    btn.hidden = !o.act;
    btn.onclick = o.act || null;
    const words = btn.querySelector('.mgmt-home-act-tx');
    if (o.actText && words) words.textContent = o.actText;
  }
}

/** Updates: from the daily check's answer (null for someone who may not read it: no tile). */
export function updatesTile(watch, about = null) {
  if (!watch) return { shown: false };
  const act = () => openPage('system/about');
  if (watch.available)
    return {
      shown: true,
      warn: true,
      big: t('setx.t_update_ready', 'Kiboto {version} is ready', { version: watch.latest || '' }),
      note: t('setx.t_update_note', 'Nothing installs until you say so.'),
      act,
    };
  const checked = watch.last_check ? formatDateTime(watch.last_check * 1000) : '';
  const rawVer = String(about?.version || watch.current || '').trim();
  const ver = rawVer ? `v${rawVer.replace(/^v/i, '')}` : '';
  return {
    shown: true,
    big: t('setx.t_up_to_date', 'Up to date'),
    note: watch.daily
      ? checked
        ? t('setx.t_checked', 'Checked {when}', { when: checked })
        : ver
      : ver || t('setx.t_daily_off', 'The daily check is off.'),
    act,
  };
}

/** Storage health: the status box's verdict on the drives (driveCounts), beside the drives the
 *  readings list. A drive Kiboto couldn't read is said as such, never "healthy" (drivewords-1). */
export function drivesTile(summary, stats = state.latestStats, user = currentUser()) {
  const counts = driveCounts(summary);
  if (!counts) return { shown: false };
  const disks = Array.isArray(stats?.disks) ? stats.disks.length : 0;
  const drives = canOpen('drives', user);
  const act = drives ? () => KibotoEventBus.emit('modal:smart:open', null) : () => openPage('storage');
  const actText = drives ? t('setx.t_drives_act', 'Open Drive health') : t('mgmt.sidebar_storage', 'Storage');
  if (counts.look)
    return {
      shown: true,
      warn: true,
      big: drivesLook(counts.look),
      note: counts.unread
        ? drivesUnread(counts.unread)
        : t('setx.t_drives_note', 'Drive health says which one and what to do.'),
      act,
      actText,
    };
  if (counts.unread)
    return {
      shown: true,
      warn: true,
      big: drivesUnread(counts.unread),
      note: t('setx.t_drives_unread_note', "Kiboto can't say how they are. Check their cables and power."),
      act,
      actText,
    };
  return {
    shown: true,
    big: disks
      ? t('ov.tile_drives_ok', '{count, plural, one {# drive, healthy} other {# drives, all healthy}}', {
          count: disks,
        })
      : t('setx.t_drives_fine', 'No drive needs a look'),
    note: '',
    act,
    actText,
  };
}

/** Last backup: the newest copy outside this NAS, from the protection answer. */
export function backupTile(p) {
  if (!p || !p.level) return { shown: false };
  const act = () => openPage('backup');
  if (awaitingFirstCopy(p))
    return {
      shown: true,
      warn: true,
      big: noConfirmedCopy(),
      note: t('overview.check_first_copy', 'Check the backup schedule and the last run.'),
      act,
    };
  if (p.level === 'none')
    return {
      shown: true,
      warn: true,
      big: t('ov.tile_backup_none', 'No copy outside this Kiboto yet'),
      note: t('setx.t_backup_none_note', 'A copy on another drive or in the cloud keeps your files safe.'),
      act,
    };
  return {
    shown: true,
    warn: p.level === 'stale',
    big: p.last_good ? formatDateTime(p.last_good * 1000) : t('ov.tile_backup_some', 'Copies outside this Kiboto'),
    note:
      p.level === 'stale'
        ? t('overview.old_copy', 'This copy is out of date. Check the backup schedule and the last run.')
        : t('setx.t_backup_note', 'The newest copy outside this Kiboto.'),
    act,
  };
}

/** Alerts: the entries that ask for a look, from this week's readings; what the person silenced or took out
 *  of their bell is not among them, as in the bell this tile opens. */
export function alertsTile(events = state.latestStats?.events, now = Date.now() / 1000) {
  const list = (Array.isArray(events) ? events : [])
    .filter((e) => needsALook(e) && eventWhen(e) > now - WEEK_S && !hiddenFromBell(e))
    .sort((a, b) => eventWhen(b) - eventWhen(a));
  const act = () => /** @type {any} */ (window).toggleNotificationCenter?.();
  if (!list.length) return { shown: true, big: t('setx.t_alerts_none', 'Nothing new this week'), note: '', act };
  return {
    shown: true,
    warn: true,
    big: t('setx.t_alerts_new', '{count, plural, one {# alert this week} other {# alerts this week}}', {
      count: new Set(list.map((e) => e.group || e.id)).size, // repeats of one thing are one, as in the bell
    }),
    note: eventView(list[0]).title || '',
    act,
  };
}

/** "2 of 4" beside Needs a look: the tiles that ask for a look, of those shown. */
export function countLine(root = document) {
  const tiles = [...root.querySelectorAll('.mgmt-home-tile')].filter((x) => !(/** @type {HTMLElement} */ (x).hidden));
  const warn = tiles.filter((x) => /** @type {HTMLElement} */ (x).dataset.tone === 'warn').length;
  const box = el(root, 'mgmt-home-look');
  if (box) box.hidden = !tiles.length;
  const count = el(root, 'mgmt-home-look-count');
  if (count)
    count.textContent = warn
      ? t('setx.look_count', '{warn} of {all}', { warn, all: tiles.length })
      : el(root, 'mgmt-status-summary')?.hidden === false
        ? ''
        : t('setx.look_none', 'all fine');
  return warn;
}

// the line ids overview-tiles.js fills from the live readings (Storage, Apps, Backup, Hardware & power);
// every other group's line is mgmt-home-line-<group>. No line is a fixed sentence (setcv-a): each is
// empty until its answer is in
const LINE_IDS = {
  storage: 'mgmt-hub-storage-line',
  backup: 'mgmt-hub-backup-line',
  apps: 'mgmt-hub-apps-line',
  hardware: 'mgmt-hub-cooling-line',
};

/** Everything: one card per group of the sidebar, in its order, with its icon, name and a live line.
 *  The groups come in the sidebar's clusters (a set each): a phone draws each set as one card of rows. */
export function drawRows(root = document) {
  const box = el(root, 'mgmt-home-rows');
  if (!box || box.querySelector('.mgmt-home-row')) return false;
  /** @type {HTMLElement | null} */
  let set = null;
  for (const g of root.querySelectorAll('.mgmt-sidebar-item[data-settings-group], .mgmt-sidebar-cluster')) {
    if (!set || g.classList.contains('mgmt-sidebar-cluster')) {
      set = document.createElement('div');
      set.className = 'mgmt-home-set';
      box.append(set);
      if (g.classList.contains('mgmt-sidebar-cluster')) continue;
    }
    const group = /** @type {HTMLElement} */ (g).dataset.settingsGroup || '';
    const row = document.createElement('button');
    row.type = 'button';
    row.className = 'mgmt-home-row';
    row.dataset.homeGroup = group;
    row.dataset.settingsOpen = group;
    const ic = document.createElement('span');
    ic.className = 'mgmt-home-row-ic';
    ic.setAttribute('aria-hidden', 'true');
    const icon = g.querySelector('.mgmt-sidebar-svg');
    if (icon) ic.append(icon.cloneNode(true));
    row.append(ic);
    const text = document.createElement('span');
    text.className = 'mgmt-home-row-text';
    const name = document.createElement('span');
    name.className = 'mgmt-home-row-name';
    const own = g.querySelector('.mgmt-sidebar-text');
    name.textContent = own?.textContent || '';
    const nameKey = own?.getAttribute('data-i18n');
    if (nameKey) name.setAttribute('data-i18n', nameKey);
    const line = document.createElement('span');
    line.className = 'mgmt-home-row-line';
    line.id = LINE_IDS[group] || `mgmt-home-line-${group}`;
    text.append(name, line);
    const chev = document.createElement('span');
    chev.className = 'mgmt-home-chev';
    chev.setAttribute('aria-hidden', 'true');
    row.append(text, chev);
    if (!set.firstChild) set.dataset.homeSet = group;
    set.append(row);
  }
  for (const empty of box.querySelectorAll('.mgmt-home-set:empty')) empty.remove();
  return true;
}

/** A group's row shows while its sidebar group does (rights, parts this machine lacks). */
export function syncRows(root = document) {
  for (const row of root.querySelectorAll('.mgmt-home-row[data-home-group]')) {
    const g = /** @type {HTMLElement} */ (row).dataset.homeGroup;
    const side = /** @type {HTMLElement | null} */ (
      root.querySelector(`.mgmt-sidebar-item[data-settings-group="${g}"]`)
    );
    /** @type {HTMLElement} */ (row).hidden = Boolean(side?.hidden);
  }
}

/** A card's line, and its dot: ok (green), warn (amber) or none. */
export function setRowLine(root, id, text, tone = '') {
  const line = el(root, id);
  if (!line || !text) return;
  line.textContent = text;
  line.title = text; // a line too long for its card ends in "…": the whole of it on hover
  if (tone) line.dataset.tone = tone;
  else delete line.dataset.tone;
}

const unit = (n, u) =>
  new Intl.NumberFormat(getLanguage(), { style: 'unit', unit: u, unitDisplay: 'narrow' }).format(n);

/** "Lagoon theme · English · lock after 4h": this person's look, language and auto-lock. */
export function youLine(theme = state.desktopTheme || 'lagoon', lang = getLanguage(), lockMs = lockAfter()) {
  const name = t('look.theme_' + theme, theme.charAt(0).toUpperCase() + theme.slice(1));
  const h = lockMs / 3600000;
  const lock =
    lockMs > 0
      ? t('setcv.lock_after', 'lock after {time}', {
          time:
            h >= 24
              ? unit(Math.round(h / 24), 'day')
              : h >= 1
                ? unit(Math.round(h), 'hour')
                : unit(Math.round(lockMs / 60000), 'minute'),
        })
      : '';
  return [
    t('setcv.theme_named', '{theme} theme', { theme: name }),
    SUPPORTED_LANGUAGES.find((l) => l.code === lang)?.name || '',
    lock,
  ]
    .filter(Boolean)
    .join(' · ');
}

function lockAfter() {
  const raw = globalThis.localStorage?.getItem('kiboto_auto_lock_timeout_ms');
  return raw == null ? 4 * 3600000 : Number(raw) || 0; // auth.js's default: 4 hours
}

/** "4 people · Kid: 1 · Guest: 1". */
export function peopleLine(users) {
  const list = Array.isArray(users) ? users : users?.users || [];
  const roles = ['kid', 'guest']
    .map((r) => [r, list.filter((u) => (u.role_id || u.role) === r).length])
    .filter(([, n]) => n)
    .map(([r, n]) => t('setcv.role_n', '{role}: {n}', { role: formatRole(String(r)), n }));
  return [
    t('setx.people_count', '{count, plural, one {# person} other {# people}}', { count: list.length }),
    ...roles,
  ].join(' · ');
}

/** "Firewall on" or "Firewall off". */
const onOff = (what, on) => (on ? t('setcv.is_on', '{what} on', { what }) : t('setcv.is_off', '{what} off', { what }));

/** "Reachable from outside" through Tailscale, or not. */
export function awayLine(ra) {
  if (!ra || !ra.state) return '';
  return onOff('Tailscale', ra.state === 'Running');
}

/** [line, tone]: the security check's findings (from the status answer) and the firewall. */
export function securityLine(summary, fw, expected = false) {
  const look = (summary?.items || []).find((i) => i.kind === 'security_look');
  const first = summary?.items?.some((i) => i.kind === 'default_password');
  const missed =
    (!summary && expected) || summary?.unchecked?.some((name) => name === 'security' || name === 'password');
  let text = '';
  if (first) text = t('overview.default_password', 'The first-time password is still in use.');
  else if (missed) text = t('setcv.check_unknown', 'Security check incomplete. Try again in Overview.');
  else if (look) text = t('setcv.findings', 'Security check: {n} to look at', { n: look.subject || '' });
  else if (summary) text = t('setcv.check_ok', 'Security check passed');
  const firewall = fw && fw.possible !== false ? onOff(t('fw.title', 'Firewall'), Boolean(fw.enabled)) : '';
  return [[text, firewall].filter(Boolean).join(' · '), first || look || missed ? 'warn' : summary ? 'ok' : ''];
}

/** "E-mail and phone · Quiet from 22:00 to 07:00": where this person's alerts go. */
export function notificationsLine(route, user = currentUser()) {
  if (!route) return '';
  const to = [
    route.email ? t('notifc.col_email', 'E-mail') : '',
    route.ntfy_topic ? t('notifc.col_phone', 'Phone') : '',
  ].filter(Boolean);
  const prefs = /** @type {any} */ (user)?.preferences?.notif?.quiet;
  return [
    to.length ? to.join(' · ') : t('notifc.col_bell', 'In the bell'),
    prefs?.on
      ? t('notifc.quiet_from', 'Quiet from {start} to {end}', {
          start: prefs.start || '22:00',
          end: prefs.end || '07:00',
        })
      : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

/** "Kiboto OS 2.1.3 · Kiboto 2.1.4 is ready": the version running and the daily check's answer. */
export function systemLine(about, watch) {
  const running = about?.version ? `${about.edition || 'Kiboto'} ${about.version}` : '';
  const said = watch
    ? watch.available
      ? t('setx.t_update_ready', 'Kiboto {version} is ready', { version: watch.latest || '' })
      : t('setx.t_up_to_date', 'Up to date')
    : '';
  return [running, said].filter(Boolean).join(' · ');
}

/** "192.0.2.20 · ↓ 1.2 MB/s ↑ 20 KB/s": the address and the traffic now, from the live readings. */
export function networkLine(stats = state.latestStats) {
  if (!stats?.ip || stats.ip === '?') return ''; // '?': the host found no address, not one to show
  const net = stats.net || {};
  return [stats.ip, net.rx || net.tx ? `↓ ${net.rx || '0'} ↑ ${net.tx || '0'}` : ''].filter(Boolean).join(' · ');
}

const LINES_EVERY_MS = 5 * 60 * 1000;
let _linesAt = 0;
let _firewall = null;
let _about = null;
/** The next drawing reads the cards' lines again (a new sign-in; tests). */
export const forgetLines = () => {
  _linesAt = 0;
  _firewall = null;
  _about = null;
};

/**
 * The cards' lines that need a read of their own, each only for who may make it; at most once in
 * five minutes (the Overview's status is read every minute).
 */
export async function paintRowLines(
  root,
  { watch = null, summary = null, protection = null } = {},
  user = currentUser()
) {
  setRowLine(root, 'mgmt-home-line-you', youLine());
  setRowLine(root, 'mgmt-home-line-network', networkLine());
  const counts = driveCounts(summary);
  const storage = el(root, 'mgmt-hub-storage-line');
  if (storage) {
    if (counts) storage.dataset.tone = counts.look + counts.unread ? 'warn' : 'ok';
    else delete storage.dataset.tone;
  }
  const backup = el(root, 'mgmt-hub-backup-line');
  if (backup) {
    if (protection?.level) backup.dataset.tone = protection.level === 'good' ? 'ok' : 'warn';
    else delete backup.dataset.tone;
  }
  const system = hasScope(user?.scopes, 'system:view');
  // Repaint every status response, even while the extra firewall read is cached.
  const paintSecurity = () => {
    if (system) setRowLine(root, 'mgmt-home-line-security', ...securityLine(summary, _firewall, true));
  };
  paintSecurity();
  if (Date.now() - _linesAt < LINES_EVERY_MS) return false;
  _linesAt = Date.now();
  const get = (ok, url) => (ok ? api.get(url).catch(() => null) : Promise.resolve(null));
  const [sessions, people, shares, away, fw, alerts, about] = await Promise.all([
    get(Boolean(user), '/api/auth/sessions'),
    get(Boolean(user) && canOpen('people', user), '/api/users'),
    get(Boolean(user) && canOpen('folders', user), '/api/storage/shares'),
    get(system, '/api/network/remote-access'),
    get(system, '/api/security/firewall'),
    get(Boolean(user), '/api/notifications/notifications/me'),
    get(Boolean(user), '/api/system/about'),
  ]);
  paintAccount(root, user, devicesLine(sessions?.sessions));
  if (people) setRowLine(root, 'mgmt-home-line-people', peopleLine(people));
  const folders = Array.isArray(shares) ? shares : shares?.shares;
  if (Array.isArray(folders))
    setRowLine(
      root,
      'mgmt-home-line-folders',
      t('offsite.folders_n', '{n, plural, one {# folder} other {# folders}}', { n: folders.length })
    );
  setRowLine(root, 'mgmt-home-line-away', awayLine(away));
  _firewall = fw;
  _about = about;
  paintSecurity();
  setRowLine(root, 'mgmt-home-line-notifications', notificationsLine(alerts?.route, user));
  if (_about?.version && watch && !watch.available && (!user || system)) {
    setTile(root, 'updates', updatesTile(watch, _about));
  }
  setRowLine(
    root,
    'mgmt-home-line-system',
    systemLine(about, system ? watch : null),
    watch ? (watch.available ? 'warn' : 'ok') : ''
  );
  return true;
}

// a change in words, as the Activity app says it (activity-rows.js entrySentence; not imported, so the
// Overview's chunk does not split the shared helpers out of the first load)
const areaWord = (area) => t(`actlog.area.${area || 'other'}`, String(area || ''));
export const changeText = (r) =>
  r.kind
    ? t(`actlog.l.${r.kind}`, String(r.text || ''))
    : t('actlog.changed', 'Changed {area}', { area: areaWord(r.area) });

/** Changed lately: the last settings changes people made, each opening the page that holds it. */
export async function renderChanges(root = document, user = currentUser()) {
  const box = el(root, 'mgmt-home-changes');
  const list = el(root, 'mgmt-home-changes-list');
  if (!box || !list) return 0;
  if (!user || !hasScope(user.scopes, 'audit:read')) {
    box.hidden = true;
    return 0;
  }
  const res = await api.get('/api/activity?trigger=person&limit=40').catch(() => null);
  const rows = (res?.items || []).filter((r) => r && r.source === 'change').slice(0, 5);
  if (!rows.length) {
    box.hidden = true;
    return 0;
  }
  list.replaceChildren(
    ...rows.map((r) => {
      const li = document.createElement('li');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'mgmt-home-change';
      const page = AREA_PAGE[r.area] || '';
      if (page) btn.dataset.settingsOpen = page;
      else btn.disabled = true;
      const who = document.createElement('span');
      who.className = 'mgmt-home-ini';
      who.setAttribute('aria-hidden', 'true');
      who.textContent = String(r.person || '?')
        .slice(0, 1)
        .toUpperCase();
      const what = document.createElement('span');
      what.className = 'mgmt-home-row-text';
      const name = document.createElement('span');
      name.className = 'mgmt-home-row-name';
      name.textContent = changeText(r);
      const where = document.createElement('span');
      where.className = 'mgmt-home-row-line';
      where.textContent = [r.person, areaWord(r.area), r.ts ? formatDateTime(r.ts * 1000) : '']
        .filter(Boolean)
        .join(' · ');
      what.append(name, where);
      btn.append(who, what);
      li.append(btn);
      return li;
    })
  );
  box.hidden = false;
  return rows.length;
}

function isManagementVisible(root = document) {
  const overlay = el(root, 'management-modal-overlay');
  if (!overlay) return true;
  return (
    overlay.classList.contains('open') &&
    !overlay.classList.contains('window-minimized') &&
    overlay.style.display !== 'none'
  );
}

let _wired = false;
/** One click handler for the Overview's buttons that open a page; the alerts tile follows the readings. */
export function wireHome(root = document) {
  const hub = el(root, 'management-hub-view');
  if (!hub || hub.dataset.homeWired) return false;
  hub.dataset.homeWired = '1';
  hub.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement | null} */ (/** @type {Element} */ (e.target).closest('[data-settings-open]'));
    if (!btn || /** @type {HTMLButtonElement} */ (btn).disabled) return;
    if (
      document.body?.classList.contains('phone-shell') &&
      btn.dataset.homeGroup &&
      openPhoneGroupList(btn.dataset.homeGroup, root)
    ) {
      return;
    }
    openPage(btn.dataset.settingsOpen || '');
  });
  if (!_wired) {
    _wired = true;
    KibotoEventBus.on('stats:updated', () => {
      if (!isManagementVisible(root)) return;
      setTile(root, 'alerts', alertsTile());
      countLine(root);
    });
    KibotoEventBus.on('window:state-changed', (d) => {
      if (d?.id === 'management' && d?.action === 'restore') {
        setTile(root, 'alerts', alertsTile());
        countLine(root);
      }
    });
  }
  return true;
}

/** Hides a tile this person may not open (its data-route), as hideUnusable does elsewhere. */
function markTileAccess(root, user) {
  for (const tile of root.querySelectorAll('.mgmt-home-tile[data-route]')) {
    const route = /** @type {HTMLElement} */ (tile).dataset.route || '';
    /** @type {HTMLElement} */ (tile).dataset.noAccess = canOpen(route, user) ? '' : '1';
  }
}

/** Paints synchronous home structure immediately so async hydration does not shift layout. */
export function primeHome(root = document) {
  const user = currentUser();
  wireHome(root);
  paintAccount(root, user);
  drawTiles(root);
  markTileAccess(root, user);
  setTile(root, 'alerts', alertsTile());
  for (const id of ['updates', 'drives', 'backup']) {
    const tile = el(root, `mgmt-home-t-${id}`);
    if (tile && tile.dataset.noAccess !== '1' && tile.hidden) {
      const big = el(root, `mgmt-home-${id}-big`);
      if (big && !big.textContent) big.textContent = '—';
      tile.hidden = false;
    }
  }
  const look = el(root, 'mgmt-home-look');
  if (look) {
    const anyTile = [...root.querySelectorAll('.mgmt-home-tile')].some((x) => !(/** @type {HTMLElement} */ (x).hidden));
    look.hidden = !anyTile;
  }
  drawRows(root);
  syncRows(root);
}

/**
 * Draws the Overview from the status box's answers.
 * @param {Document} root
 * @param {{ summary?: any, protection?: any, watch?: any }} answers
 */
export async function renderHome(root = document, { summary = null, protection = null, watch = null } = {}) {
  const user = currentUser();
  wireHome(root);
  paintAccount(root, user);
  drawTiles(root);
  markTileAccess(root, user);
  setTile(root, 'updates', updatesTile(user && !hasScope(user.scopes, 'system:view') ? null : watch, _about));
  setTile(root, 'drives', drivesTile(summary));
  setTile(root, 'backup', backupTile(protection));
  setTile(root, 'alerts', alertsTile());
  countLine(root);
  drawRows(root);
  syncRows(root);
  await paintRowLines(root, { watch, summary, protection }, user).catch(() => false);
  await renderChanges(root, user);
  return true;
}
