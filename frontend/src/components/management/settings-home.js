/**
 * Settings' Overview (setui-a): the account card, four tiles of what needs a look (updates, drive
 * health, the last backup, alerts), every group with a line about it, and what people changed lately.
 * Everything comes from answers the page already reads (the status box's status and protection, the
 * daily update check, the live readings' events) or one read of the activity record for those who
 * may read it, so nothing new polls and no drive wakes.
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { eventView, eventWhen, needsALook } from '../../event-view.js';
import { formatDateTime } from '../../format.js';
import { t } from '../../i18n.js';
import { canOpen, currentUser, hasScope } from '../../route-access.js';
import { state } from '../../state.js';
import { formatRole, paintAvatar } from '../session.js';
import { driveCounts, drivesLook, drivesUnread } from './status-box.js';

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

/** The card of the person signed in: picture, name, role and whether two-step sign-in is on. */
export function paintAccount(root = document, user = currentUser()) {
  const card = el(root, 'mgmt-home-account');
  if (!card) return false;
  card.hidden = !user;
  if (!user) return false;
  const name = el(root, 'mgmt-home-name');
  if (name) name.textContent = user.display_name || user.username || '';
  const line = el(root, 'mgmt-home-account-line');
  const twoStep = user.mfa_enabled
    ? t('setx.two_step_on', 'two-step sign-in on')
    : t('setx.two_step_off', 'two-step sign-in off');
  if (line) line.textContent = [formatRole(user.role_id || user.role || ''), twoStep].filter(Boolean).join(' · ');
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

/** Draws the four tiles of Needs a look, hidden until each has its answer. */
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
    act.textContent = t(actKey, actEn);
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
    if (o.actText) btn.textContent = o.actText;
  }
}

/** Updates: from the daily check's answer (null for someone who may not read it: no tile). */
export function updatesTile(watch) {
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
  return {
    shown: true,
    big: t('setx.t_up_to_date', 'Up to date'),
    note: watch.daily
      ? checked
        ? t('setx.t_checked', 'Checked {when}', { when: checked })
        : ''
      : t('setx.t_daily_off', 'The daily check is off.'),
    act,
  };
}

/** Storage health: the status box's verdict on the drives (driveCounts), beside the drives the
 *  readings list. A drive Kiboto couldn't read is said as such, never "healthy" (drivewords-1). */
export function drivesTile(summary, stats = state.lastStats, user = currentUser()) {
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
      note: t('setx.t_drives_note', 'Drive health says which one and what to do.'),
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
  if (p.level === 'none')
    return {
      shown: true,
      warn: true,
      big: t('ov.tile_backup_none', 'No copy outside this NAS yet'),
      note: t('setx.t_backup_none_note', 'A copy on another drive or in the cloud keeps your files safe.'),
      act,
    };
  return {
    shown: true,
    big: p.last_good ? formatDateTime(p.last_good * 1000) : t('ov.tile_backup_some', 'Copies outside this NAS'),
    note: t('setx.t_backup_note', 'The newest copy outside this NAS.'),
    act,
  };
}

/** Alerts: the entries that ask for a look (the bell's), from this week's readings. */
export function alertsTile(events = state.latestStats?.events, now = Date.now() / 1000) {
  const list = (Array.isArray(events) ? events : [])
    .filter((e) => needsALook(e) && eventWhen(e) > now - WEEK_S)
    .sort((a, b) => eventWhen(b) - eventWhen(a));
  const act = () => /** @type {any} */ (window).toggleNotificationCenter?.();
  if (!list.length) return { shown: true, big: t('setx.t_alerts_none', 'Nothing new this week'), note: '', act };
  return {
    shown: true,
    warn: true,
    big: t('setx.t_alerts_new', '{count, plural, one {# alert this week} other {# alerts this week}}', {
      count: list.length,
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
      : t('setx.look_none', 'all fine');
  return warn;
}

// each group's line until the page knows more (the rows of Storage, Apps, Backup and Hardware & power
// keep the ids the Overview's tiles had, so overview-tiles.js fills them from the live readings)
const GROUP_LINES = {
  you: ['setx.you_line', 'Your account, look, language and notifications'],
  people: ['setx.people_line', 'Who uses this NAS and what each may do'],
  storage: ['setx.storage_line', 'Drives, pools and cloud drives', 'mgmt-hub-storage-line'],
  folders: ['setx.folders_line', 'Folders on the network and who may open them'],
  backup: ['setx.backup_line', 'Copies, snapshots and restores', 'mgmt-hub-backup-line'],
  apps: ['setx.apps_line', 'Kib, virtual machines and Performance', 'mgmt-hub-apps-line'],
  network: ['setx.network_line', 'Addresses, services and sharing on the network'],
  away: ['setx.away_line', 'Reaching this NAS from outside'],
  security: ['setx.security_line', 'The security check, sign-in and connections'],
  notifications: ['setx.notifications_line', 'Where alerts go and which ones'],
  hardware: ['setx.hardware_line', 'Fans, lights, front screen and power', 'mgmt-hub-cooling-line'],
  system: ['setx.system_line', 'Version, updates and this machine'],
};

/** Everything: one row per group of the sidebar, in its order, with its icon, name and a line. */
export function drawRows(root = document) {
  const box = el(root, 'mgmt-home-rows');
  if (!box || box.querySelector('.mgmt-home-row')) return false;
  for (const g of root.querySelectorAll('.mgmt-sidebar-item[data-settings-group]')) {
    const group = /** @type {HTMLElement} */ (g).dataset.settingsGroup || '';
    const [lineKey, lineEn, lineId] = GROUP_LINES[group] || ['', ''];
    const row = document.createElement('button');
    row.type = 'button';
    row.className = 'mgmt-home-row';
    row.dataset.homeGroup = group;
    row.dataset.settingsOpen = group;
    const icon = g.querySelector('.mgmt-sidebar-svg');
    if (icon) row.append(icon.cloneNode(true));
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
    line.id = lineId || `mgmt-home-line-${group}`;
    if (lineKey) {
      line.setAttribute('data-i18n', lineKey);
      line.textContent = t(lineKey, lineEn);
    }
    text.append(name, line);
    row.append(text);
    box.append(row);
  }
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

function setRowLine(root, id, text) {
  const line = el(root, id);
  if (line && text) line.textContent = text;
}

/** Lines that need no extra read: People from its count, System from the daily check. */
export function paintRowLines(root, { watch = null, people = null } = {}) {
  if (people != null)
    setRowLine(
      root,
      'mgmt-home-line-people',
      t('setx.people_count', '{count, plural, one {# person} other {# people}}', { count: people })
    );
  if (watch)
    setRowLine(
      root,
      'mgmt-home-line-system',
      watch.available
        ? t('setx.t_update_ready', 'Kiboto {version} is ready', { version: watch.latest || '' })
        : t('setx.t_up_to_date', 'Up to date')
    );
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

let _wired = false;
/** One click handler for the Overview's buttons that open a page; the alerts tile follows the readings. */
export function wireHome(root = document) {
  const hub = el(root, 'management-hub-view');
  if (!hub || hub.dataset.homeWired) return false;
  hub.dataset.homeWired = '1';
  hub.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement | null} */ (/** @type {Element} */ (e.target).closest('[data-settings-open]'));
    if (btn && !(/** @type {HTMLButtonElement} */ (btn).disabled)) openPage(btn.dataset.settingsOpen || '');
  });
  if (!_wired) {
    _wired = true;
    KibotoEventBus.on('stats:updated', () => {
      setTile(root, 'alerts', alertsTile());
      countLine(root);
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
  setTile(root, 'updates', updatesTile(user && !hasScope(user.scopes, 'system:view') ? null : watch));
  setTile(root, 'drives', drivesTile(summary));
  setTile(root, 'backup', backupTile(protection));
  setTile(root, 'alerts', alertsTile());
  countLine(root);
  drawRows(root);
  syncRows(root);
  let people = null;
  if (user && canOpen('people', user))
    // nothing is asked before the account is known
    people = await api
      .get('/api/users')
      .then((r) => (Array.isArray(r) ? r : r?.users || []).length)
      .catch(() => null);
  paintRowLines(root, { watch, people });
  await renderChanges(root, user);
  return true;
}
