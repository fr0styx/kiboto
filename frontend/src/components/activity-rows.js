/**
 * One entry of the activity timeline as the Activity screen and My activity draw it: a sentence in
 * the reader's language, who, from which device and address, what set it off, and the stored
 * fields when it is opened (backend/services/activity_timeline.py gives the entries).
 */
import { api } from '../api.js';
import { getLanguage, t } from '../i18n.js';
import { formatDate, formatDateTime, formatTime } from '../format.js';
import { html } from '../html.js';
import { signinSentence } from './history-signins.js';
import { deviceLabel } from '../device-name.js';
import { actionLabel } from './file-activity.js';
import { eventView } from '../event-view.js';
import { dayLabel } from './events.js';
import { placesFrom } from './fm-places.js';
import '../styles/activity-lazy.css'; // the timeline's own sheet loads with the first activity screen

// the Kind chips, as the server files entries (change_labels.CATEGORIES); Settings includes Storage
export const CATEGORIES = ['signins', 'files', 'sharing', 'settings', 'apps', 'kib', 'storage', 'system'];
export const TRIGGERS = ['person', 'app', 'schedule', 'kiboto'];

export function categoryLabel(cat) {
  const words = {
    signins: t('actlog.cat.signins', 'Sign-ins'),
    settings: t('actlog.cat.settings', 'Settings'),
    files: t('actlog.cat.files', 'Files'),
    sharing: t('actlog.cat.sharing', 'Sharing'),
    apps: t('actlog.cat.apps', 'Apps'),
    kib: t('actlog.cat.kib', 'Kib'),
    storage: t('actlog.cat.storage', 'Storage'),
    system: t('actlog.cat.system', 'System'),
  };
  return words[cat] || cat || '';
}

export function triggerLabel(trigger) {
  const words = {
    person: t('actlog.by.person', 'A person'),
    app: t('actlog.by.app', 'An app or token'),
    schedule: t('actlog.by.schedule', 'A schedule'),
    kiboto: t('actlog.by.kiboto', 'Kiboto itself'),
  };
  return words[trigger] || trigger || '';
}

export function resultLabel(result) {
  const words = {
    ok: t('actlog.res.ok', 'Done'),
    refused: t('actlog.res.refused', 'Refused'),
    failed: t('actlog.res.failed', 'Failed'),
    warning: t('actlog.res.warning', 'Needs a look'),
  };
  return words[result] || result || '';
}

const AREAS = {
  accounts: 'sign-in and accounts',
  people: 'people and groups',
  security: 'security',
  network: 'network',
  notifications: 'notifications',
  connections: 'connections',
  desktop: 'the desktop',
  ai: 'Kib',
  family: 'family access',
  files: 'files',
  media: 'photos and videos',
  sharing: 'sharing',
  apps: 'apps',
  vms: 'virtual machines',
  storage: 'storage',
  drives: 'drives',
  backup: 'backups',
  system: 'system settings',
  hardware: 'hardware',
  other: 'something',
};

/** The words of a change's area ("storage"), for "Changed {area}". */
export function areaWord(area) {
  return t(`actlog.area.${area}`, AREAS[area] || area || AREAS.other);
}

/** How long entries are kept, in words: "a year", "two years", "90 days". */
export function keepWords(days) {
  if (days === 365) return t('actv.a_year', 'a year');
  if (days === 730) return t('actv.two_years', 'two years');
  return t('actlog.days', '{n, plural, one {# day} other {# days}}', { n: days });
}

/**
 * The keep line, the same words in My activity and the household's (GET /api/activity and
 * /mine `retention`; signins 0 = until deleted). They had said "kept for 730 days" in one and "two
 * years" in the other, and "settings" for what the other called "changes".
 * @param {{ signins?: number, files?: number, events?: number } | undefined} r
 * @param {boolean} [mine] My activity: no system events, and the home folder is never recorded
 */
export function keptText(r, mine = false) {
  if (!r) return '';
  const files = keepWords(r.files || 90);
  const events = keepWords(r.events || r.files || 90);
  const signins = r.signins ? keepWords(r.signins) : '';
  if (mine)
    return signins
      ? t(
          'actv.mine_kept',
          'Sign-ins and changes are kept for {signins}, file changes for {files}. Your home folder is never recorded.',
          { signins, files }
        )
      : t(
          'actv.mine_kept_forever',
          'Sign-ins and changes are kept until they are deleted, file changes for {files}. Your home folder is never recorded.',
          { files }
        );
  return signins
    ? t(
        'actlog.kept',
        'Sign-ins and changes are kept for {signins}, file changes for {files} and system events for {events}.',
        { signins, files, events }
      )
    : t(
        'actlog.kept_forever',
        'Sign-ins and changes are kept until they are deleted, file changes for {files} and system events for {events}.',
        { files, events }
      );
}

/** @type {Array<{ path: string, name: string }>} Files' named places, from /fs/roots */
let places = [];
/** @type {Promise<void> | null} */
let placesAsked = null;

/** Files' places by name, asked once per page: a role that may not read them gets the plain
 *  folder names instead. Resolves when the rows can be drawn. */
export function loadPlaces() {
  placesAsked ||= api
    .get('/api/fs/roots')
    .then((roots) => setActivityPlaces(roots))
    .catch(() => {});
  return placesAsked;
}

/** Keeps the places of one /fs/roots answer (tests hand them in). */
export function setActivityPlaces(roots) {
  places = placesFrom(roots);
  placesAsked = Promise.resolve();
}

/** Where a file is, in the reader's words, as Files names it: "Shared folders › Documents" for
 *  /mnt/user/Documents/a.pdf, "School › Year 5" inside a shared folder School (the file itself left
 *  out); without Files' places, the folders under the pool ("Documents"). */
export function folderOf(path) {
  const p = String(path || '');
  const at = places.find((n) => p.startsWith(`${n.path}/`));
  if (at) {
    const rest = p.slice(at.path.length).split('/').filter(Boolean);
    rest.pop();
    return [at.name, ...rest].join(' › ');
  }
  const parts = p
    .replace(/^\/mnt\/(user|[^/]+)\//, '')
    .split('/')
    .filter(Boolean);
  parts.pop();
  return parts.join(' › ');
}

/** The last part of a path: the file or folder's own name. */
export function nameOf(path) {
  const parts = String(path || '')
    .split('/')
    .filter(Boolean);
  return parts[parts.length - 1] || '';
}

/** A sentence with its doer in front: "You installed Jellyfin" in My activity, "Sam installed
 *  Jellyfin" in the household's list. `what` is the label ("Installed Jellyfin"); each language
 *  puts the doer its own way (German and Spanish leave "you" out, Chinese puts 你 in front). */
export function withDoer(what, { mine = false, name = '' } = {}) {
  // the verb after the doer starts small where the language does: English always, Spanish and
  // French after a name (their "you" sentences have no subject, so they keep the capital)
  const lang = getLanguage();
  const small = mine ? lang === 'en' : ['en', 'es', 'fr'].includes(lang);
  const said = small && /^\p{Lu}\p{Ll}/u.test(what) ? what.charAt(0).toLocaleLowerCase() + what.slice(1) : what;
  if (mine) return t('actv.you_did', 'You {what}', { what: said });
  return name ? t('actv.they_did', '{name} {what}', { name, what: said }) : what;
}

// My activity's own words for the sign-ins and account changes it shows most ("You signed in");
// every other kind keeps the security log's sentence with the name in it
const MINE_WORDS = {
  'auth.login.success': ['actyou.signed_in', 'You signed in'],
  'auth.login.new_device': ['actyou.new_device', 'You signed in on a new device: {device}'],
  'auth.logout': ['actyou.signed_out', 'You signed out'],
  'auth.mfa.enabled': ['actyou.mfa_on', 'You turned on two-step sign-in'],
  'auth.mfa.disabled': ['actyou.mfa_off', 'Two-step sign-in was turned off for you'],
  'auth.passkey.added': ['actyou.passkey_added', 'You added a passkey'],
  'auth.passkey.removed': ['actyou.passkey_removed', 'You removed a passkey'],
  'auth.session.revoked': ['actyou.signed_out_one', 'You signed out {device}'],
  'auth.session.locked': ['actyou.locked', 'You locked the desktop'],
  'auth.session.unlocked': ['actyou.unlocked', 'You unlocked the desktop'],
  'user.avatar.changed': ['actyou.picture', 'You changed your picture'],
  'user.profile.changed': ['actyou.profile', 'You changed your name or e-mail address'],
  'activity.exported': ['actyou.exported', 'You saved your activity as a file'],
  'ai.tool.call': ['actyou.kib_tool', 'Kib used a tool for you'],
  'ai.tool.confirmed': ['actyou.kib_confirmed', 'You let Kib make a change'],
};
const WRONG = new Set(['auth.login.failure', 'auth.mfa.failure', 'auth.passkey.failure']);

/** A security entry in My activity's words; '' for a kind it has none for. */
function mineSecurity(row, count) {
  const d = row.details || {};
  if (WRONG.has(row.kind))
    return count > 1
      ? t('actyou.wrong_n', '{many} wrong passwords for your account', { many: count })
      : t('actyou.wrong_1', 'A wrong password for your account');
  if (row.kind === 'user.password.changed') {
    const me = /** @type {any} */ (globalThis).kibotoUser?.id;
    return !d.target_user_id || d.target_user_id === me
      ? t('actyou.password', 'You changed your password')
      : t('actyou.password_other', "You changed someone's password");
  }
  const words = MINE_WORDS[row.kind];
  return words ? t(words[0], words[1], { device: deviceLabel(d.device) || '?' }) : '';
}

// what each file action says, for one file (its name) and for several merged (how many)
const FILE_WORDS = {
  upload: [
    ['actfile.upload_1', 'Added {name} to {place}'],
    ['actfile.upload_n', 'Added {many} files to {place}'],
  ],
  delete: [
    ['actfile.delete_1', 'Moved {name} to the Recycle Bin'],
    ['actfile.delete_n', 'Moved {many} files to the Recycle Bin'],
  ],
  delete_permanent: [
    ['actfile.gone_1', 'Deleted {name} for good'],
    ['actfile.gone_n', 'Deleted {many} files for good'],
  ],
  rename: [
    ['actfile.rename_1', 'Renamed {name}'],
    ['actfile.rename_n', 'Renamed {many} files'],
  ],
  move: [
    ['actfile.move_1', 'Moved {name} to {place}'],
    ['actfile.move_n', 'Moved {many} files to {place}'],
  ],
  copy: [
    ['actfile.copy_1', 'Copied {name} to {place}'],
    ['actfile.copy_n', 'Copied {many} files to {place}'],
  ],
  restore: [
    ['actfile.restore_1', 'Restored {name}'],
    ['actfile.restore_n', 'Restored {many} files'],
  ],
  write: [
    ['actfile.write_1', 'Saved {name}'],
    ['actfile.write_n', 'Saved {many} files'],
  ],
  create: [
    ['actfile.create_1', 'Made {name}'],
    ['actfile.create_n', 'Made {many} files'],
  ],
  mkdir: [
    ['actfile.mkdir_1', 'Made the folder {name}'],
    ['actfile.mkdir_n', 'Made {many} folders'],
  ],
};
const PHOTO = /\.(jpe?g|png|heic|heif|webp|gif|avif|dng|raw|cr2|nef|arw|jxl|tiff?)$/i;

/** A file entry as a sentence (merged ones count their files: "Added 23 photos to Photos › Phone
 *  camera"); the place is where the file went for a move or a copy. */
function fileSentence(row, count) {
  const f = row.fields || {};
  const name = nameOf(f.path) || '—';
  const target = f.target ? folderOf(f.target) || nameOf(f.target) : '';
  const place = (row.kind === 'move' || row.kind === 'copy' ? target : '') || folderOf(f.path) || name;
  const words = FILE_WORDS[row.kind];
  if (!words)
    return { text: t('actv.file_row', '{action}: {name}', { action: actionLabel(row.kind), name }), place: '' };
  const photos = count > 1 && (row.names || [f.path]).every((n) => PHOTO.test(String(n || '')));
  if (count > 1 && photos && row.kind === 'upload')
    return {
      text: t('actfile.photos_up', 'Added {many} photos to {place}', {
        many: count,
        place,
      }),
      place: '',
    };
  if (count > 1 && photos && row.kind === 'rename')
    return {
      text: t('actfile.photos_rn', 'Renamed {many} photos', { many: count }),
      place: '',
    };
  const [key, en] = words[count > 1 ? 1 : 0];
  const text = t(key, en, { name, many: count, place }); // the _n sentences are only for two or more
  // a rename names what it became; the others say where, when the sentence does not
  const more =
    row.kind === 'rename' && f.target && count === 1
      ? t('actv.file_to', 'to {place}', { place: nameOf(f.target) })
      : en.includes('{place}')
        ? ''
        : folderOf(f.path)
          ? t('actv.file_in', 'in {place}', { place: folderOf(f.path) })
          : f.detail || '';
  return { text, place: more };
}

/** The entry as one sentence with its doer ("You …" with `mine`, the person's name otherwise), and
 *  a second line where the store has one. A change without words of its own reads "Changed <area>
 *  settings" (the server gives most a key); one the server refused says what was tried. */
export function entrySentence(row, { mine = false } = {}) {
  const count = row.count || 1;
  const name = row.name || row.person || triggerLabel(row.trigger);
  if (row.source === 'change') {
    let text = row.kind ? t(`actlog.l.${row.kind}`, row.text, row.details || {}) : '';
    if (!text)
      text =
        !row.area || row.area === 'other'
          ? t('actlog.changed_other', 'Changed something')
          : row.area === 'system'
            ? t('actlog.changed_system', 'Changed a system setting')
            : t('actlog.changed', 'Changed {area} settings', { area: areaWord(row.area) });
    return { text: withDoer(text, { mine, name }), more: '' };
  }
  if (row.source === 'security') {
    const own = mine ? mineSecurity(row, count) : '';
    return {
      text:
        own ||
        signinSentence({
          event_type: row.kind,
          actor_username: mine ? t('actv.you', 'You') : row.name || row.person,
          actor_ip: row.address,
          details: row.details || {},
        }),
      more: '',
    };
  }
  if (row.source === 'file') {
    const { text, place } = fileSentence(row, count);
    return { text: withDoer(text, { mine, name }), more: place };
  }
  const v = eventView(row.event || {});
  return { text: v.title || row.text, more: v.message || '' };
}

/** Whether a text is an address that can be blocked (IPv4 or IPv6). */
export function isAddress(text) {
  const s = String(text || '');
  return /^(\d{1,3}\.){3}\d{1,3}$/.test(s) || (/^[0-9a-f:]+$/i.test(s) && s.includes(':'));
}

/** What the entry stores, as the details show it (and as the export has it). */
export function storedFields(row) {
  const out = {
    store: row.source,
    kind: row.kind,
    category: row.category,
    person: row.person,
    triggered_by: row.trigger,
    via: row.via,
    address: row.address,
    device: row.device,
    result: row.result,
    ...(row.fields || {}),
  };
  if (row.details && Object.keys(row.details).length) out.details = row.details;
  for (const k of Object.keys(out)) if (out[k] === '' || out[k] === undefined || out[k] === null) delete out[k];
  return out;
}

/** The second line of a row: who, on what, from where, through what. */
export function whoLine(row, { mine = false } = {}) {
  const parts = [];
  if (!mine) parts.push(row.person || triggerLabel(row.trigger));
  if (row.helper) parts.push(t('actv.helper', 'as a helper')); // a helper account's doing (mkt-g)
  if (row.via) parts.push(row.via);
  if (row.device) parts.push(deviceLabel(row.device));
  if (row.address) parts.push(row.address);
  // a schedule or an app with a name of its own says what it is; without one the first part already did
  if (row.person && (row.trigger === 'schedule' || row.trigger === 'app')) parts.push(triggerLabel(row.trigger));
  return parts.filter(Boolean).join(' · ');
}

/** May this account block an address, change syslog and see an entry's stored fields (administrators)? */
export function isAdmin(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return scopes.includes('*') || scopes.includes('system:config');
}

/** Whether an address is on the home network (or a VPN, or this machine) rather than the internet. */
export function atHome(address) {
  const a = String(address || '').toLowerCase();
  if (!a) return true;
  if (/^(10\.|127\.|192\.168\.|169\.254\.|::1$|fe80:|f[cd][0-9a-f]{2}:)/.test(a)) return true;
  const m = /^(\d+)\.(\d+)\./.exec(a);
  return Boolean(
    m && ((m[1] === '172' && +m[2] >= 16 && +m[2] < 32) || (m[1] === '100' && +m[2] >= 64 && +m[2] < 128))
  );
}

/** "at home" or "from outside the home", for an entry's address. */
export function placeWord(address) {
  return atHome(address) ? t('actv.at_home', 'at home') : t('actv.outside', 'from outside the home');
}

/** The time column: "5 min ago" for today when the person chose friendly times, else the clock. */
export function timeText(ts, friendly = false, now = Date.now()) {
  const secs = Math.max(0, Math.round(now / 1000 - ts));
  const today = new Date(ts * 1000).toDateString() === new Date(now).toDateString();
  if (!friendly || !today) return formatTime(ts);
  if (secs < 60) return t('actv.just_now', 'just now');
  if (secs < 3600) return t('actv.min_ago', '{n} min ago', { n: Math.floor(secs / 60) });
  return t('actv.h_ago', '{n} h ago', { n: Math.floor(secs / 3600) });
}

const NEW_DEVICE = 'auth.login.new_device';

/** A sign-in and the new-device entry the same sign-in wrote (same person, device and address,
 *  seconds apart; a merged row counts from its oldest): the list shows them as one row. */
function signinTwins(a, b) {
  const kinds = [a.kind, b.kind].sort().join(' ');
  return (
    kinds === `${NEW_DEVICE} auth.login.success` &&
    a.person === b.person &&
    a.device === b.device &&
    a.address === b.address &&
    Math.abs(Number(a.oldest ?? a.ts) - Number(b.ts)) <= 10
  );
}

// "Many at once": one person deleted at least this many files within an hour (the server's
// activity_timeline.MANY_AT_ONCE: the This week tile and the admins' alert count the same)
export const MANY_AT_ONCE = 20;
const DELETES = new Set(['delete', 'delete_permanent']);

/** How many files a file entry stands for: what a deleted folder held, where the protocol told. */
function filesIn(row) {
  const n = Number(row.fields?.items);
  return Number.isInteger(n) && n > 1 ? n : 1;
}

/** A merged delete of MANY_AT_ONCE files or more: the row says "Many at once" and offers a copy. */
export function manyAtOnce(row) {
  return row.source === 'file' && DELETES.has(String(row.kind)) && (row.files || filesIn(row)) >= MANY_AT_ONCE;
}

/** The folder a file entry's path is in, as stored ('' for one inside a private home: never shown). */
export function folderPath(row) {
  const p = String(row.fields?.path || '');
  if (row.source !== 'file' || !p.startsWith('/') || p.includes('/…')) return '';
  return p.slice(0, p.lastIndexOf('/')) || '/';
}

/** Repeats merged: one entry for the same thing by the same person from the same device in a row
 *  (six sign-ins from one laptop; 23 photos added to one folder), carrying how many it stands for
 *  and the keys it holds. */
export function mergeRepeats(items) {
  const out = [];
  for (const row of items || []) {
    const last = out[out.length - 1];
    if (last && !last.twinned && signinTwins(last, row)) {
      // one sign-in from a new device is two log entries: the row that says "new device" stands for both
      const one = { count: 1, names: [], twinned: true };
      if (row.kind !== NEW_DEVICE) Object.assign(last, { twinned: true, keys: [...last.keys, row.key] });
      else if (last.count > 1) {
        last.count -= 1;
        out.push({ ...row, ...one, keys: [/** @type {string} */ (last.keys.pop()), row.key] });
      } else out[out.length - 1] = { ...row, ...one, keys: [...last.keys, row.key] };
      continue;
    }
    const same =
      last &&
      last.source === row.source &&
      last.kind === row.kind &&
      last.person === row.person &&
      last.device === row.device &&
      last.address === row.address &&
      last.result === row.result &&
      new Date(last.ts * 1000).toDateString() === new Date(row.ts * 1000).toDateString() &&
      (row.source !== 'file' || folderOf(last.fields?.path) === folderOf(row.fields?.path)) &&
      (row.source !== 'change' || JSON.stringify(last.details || {}) === JSON.stringify(row.details || {}));
    if (same) {
      last.count = (last.count || 1) + 1;
      last.keys.push(row.key);
      last.oldest = row.ts;
      if (row.source === 'file') {
        last.names.push(row.fields?.path || '');
        last.files += filesIn(row);
      }
    } else
      out.push({
        ...row,
        count: 1,
        keys: [row.key],
        names: row.source === 'file' ? [row.fields?.path || ''] : [],
        files: filesIn(row),
      });
  }
  return out;
}

/** The second line of a row in plain words: who (household), on what, at home or from outside,
 *  what set it off. Never the address itself: an administrator finds it under Technical details.
 *  A repeat shows once, as the count beside the time. */
export function subLine(row, { mine = false, plain = false } = {}) {
  const parts = [];
  if (!mine && row.source === 'event') parts.push(triggerLabel(row.trigger));
  if (!plain && row.device) parts.push(deviceLabel(row.device));
  if (!plain && row.address) parts.push(placeWord(row.address));
  if (row.person && (row.trigger === 'schedule' || row.trigger === 'app')) parts.push(triggerLabel(row.trigger));
  if (row.details?.ends)
    parts.push(t('actv.link_ends', 'link ends {date}', { date: formatDate(row.details.ends * 1000) }));
  return parts.filter(Boolean).join(' · ');
}

// the icons of the kinds (24-unit strokes, drawn in the row's own tint)
const PATHS = {
  signin: 'M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4 M10 17l5-5-5-5 M15 12H3',
  file: 'M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z M14 3v6h6',
  share: 'M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1 M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1',
  set: 'M4 6h10 M18 6h2 M4 12h4 M12 12h8 M4 18h12',
  app: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  kib: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z',
  lock: 'M5 11h14v10H5z M8 11V8a4 4 0 0 1 8 0v3',
  phone: 'M8 2h8a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z M11 18h2',
  laptop: 'M4 5h16v10H4z M2 19h20',
  tv: 'M3 5h18v12H3z M8 21h8',
  clock: 'M12 7v5l3 2 M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18',
  shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z',
  stop: 'M6 6l12 12 M18 6L6 18',
  search: 'M11 4a7 7 0 1 0 0 14a7 7 0 1 0 0-14 M20 20l-4-4',
  download: 'M12 4v11 M7 10l5 5 5-5 M5 20h14',
  gear: 'M12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6 M12 2v3 M12 19v3 M4.9 4.9l2.1 2.1 M17 17l2.1 2.1 M2 12h3 M19 12h3 M4.9 19.1L7 17 M17 7l2.1-2.1',
  back: 'M15 18l-6-6 6-6',
  filter: 'M4 5h16 M7 12h10 M10 19h4',
  down: 'M6 9l6 6 6-6',
  folder: 'M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z',
};

/** An icon of the kinds as inline SVG (the page's own sprite has none of these). */
export function svgIcon(name, cls = 'actlog-svg') {
  // an html`` result, so the templates it goes into keep it as markup (a plain string is escaped)
  return html`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${PATHS[name] || PATHS.set}"/></svg>`;
}

/** The look of an entry: its kind's tint and icon (sign-in, password, share link, photos and files,
 *  apps, Kib, settings), amber when it needs a look, red when it was refused or failed. */
export function lookOf(row) {
  const kind = String(row.kind || '');
  let tint = { signins: 'signin', files: 'file', sharing: 'share', apps: 'app', kib: 'kib' }[row.category] || 'set';
  let icon = tint;
  if (row.source === 'event') icon = 'clock';
  if (row.category === 'signins' && (WRONG.has(kind) || kind.startsWith('user.password'))) icon = 'lock';
  if (kind === 'auth.login.new_device') icon = /iPhone|Android/.test(row.device || '') ? 'phone' : 'laptop';
  // a wrong password needs a look (amber), as a new device does; it is no refused change of the person's
  if (row.result === 'warning' || kind === 'auth.login.new_device' || WRONG.has(kind)) tint = 'warn';
  if ((row.result === 'refused' || row.result === 'failed') && !WRONG.has(kind)) {
    tint = 'crit';
    icon = kind.startsWith('auth.') ? 'lock' : 'stop';
  }
  return { tint, icon };
}

const FACE_LOOKS = ['teal', 'violet', 'amber', 'blue', 'coral', 'green'];

/** A person's face colour, the same for the same name everywhere in the list. */
export function faceLook(name) {
  let h = 0;
  for (const ch of String(name || '')) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return FACE_LOOKS[h % FACE_LOOKS.length];
}

/** One row (an <li>): the line opens the details in place, facts in words. Only an administrator
 *  gets the stored fields (route, method, status, correlation id, the address), folded under
 *  "Technical details" (Activity audit). `plain` (a kid's own list) leaves out devices and places;
 *  `faces` (the household's list) puts the person's initial in front, with the kind's badge.
 *  @param {any} row
 *  @param {{ mine?: boolean, actions?: boolean, admin?: boolean, plain?: boolean, friendly?: boolean, full?: boolean, faces?: boolean }} [opts]
 *    `full`: the reader sees the whole household (Only this address is offered). */
export function entryRow(
  row,
  { mine = false, actions = true, admin = false, plain = false, friendly = false, full = true, faces = false } = {}
) {
  const { text, more } = entrySentence(row, { mine });
  const { tint, icon } = lookOf(row);
  const li = document.createElement('li');
  li.className = `actlog-row is-${row.result || 'ok'} is-${row.category || 'system'} is-${tint}`;
  li.dataset.key = row.key;
  const detailId = `actlog-d-${String(row.key).replace(/[^a-z0-9]/gi, '-')}`;
  const look =
    row.result === 'failed' || row.result === 'refused' ? 'crit' : row.result === 'warning' ? 'warn' : 'plain';
  // a refused change that says what was tried ("Tried to sign out a device") needs no tag
  // the sentence says it already for a refused change ("Tried to …") and a wrong password
  const tagged =
    row.result && row.result !== 'ok' && !String(row.kind || '').startsWith('r_') && !WRONG.has(String(row.kind || ''));
  const sub = [more, subLine(row, { mine, plain })].filter(Boolean).join(' · ');
  const many = manyAtOnce(row);
  const folder = folderPath(row);
  const how = [triggerLabel(row.trigger), row.via, row.fields?.protocol].filter(Boolean).join(' · ');
  const who = row.name || row.person || (row.source === 'event' ? triggerLabel('kiboto') : '');
  const face =
    faces && who
      ? html`<span class="actlog-av is-${faceLook(who)}" aria-hidden="true">${String(who).slice(0, 1).toUpperCase()}<span class="actlog-badge is-${tint}">${svgIcon(icon)}</span></span>`
      : '';
  li.innerHTML = html`
    <button type="button" class="actlog-line" aria-expanded="false" aria-controls="${detailId}">
      ${face || html`<span class="actlog-ic is-${tint}" aria-hidden="true">${svgIcon(icon)}</span>`}
      <span class="actlog-main">
        <span class="actlog-what">${text}</span>
        ${sub ? html`<span class="actlog-sub">${sub}</span>` : ''}
      </span>
      <span class="actlog-tags">
        ${tagged ? html`<span class="kb-tag kb-tag--${look}">${resultLabel(row.result)}</span>` : ''}
        ${many ? html`<span class="kb-tag kb-tag--warn">${t('actv.many_tag', 'Many at once')}</span>` : ''}
        ${row.count > 1 ? html`<span class="actlog-count">${row.count}</span>` : ''}
        <span class="actlog-time">${timeText(row.ts, friendly)}</span>
      </span>
    </button>
    <div class="actlog-details" id="${detailId}" hidden>
      <dl class="actlog-facts">
        <div><dt>${t('actlog.when', 'When')}</dt><dd>${formatDateTime(row.ts)}</dd></div>
        ${mine ? '' : html`<div><dt>${t('actlog.who', 'Who')}</dt><dd>${row.name || row.person || triggerLabel(row.trigger) || '—'}</dd></div>`}
        <div><dt>${t('actv.how', 'How')}</dt><dd>${how || '—'}</dd></div>
        ${plain ? '' : html`<div><dt>${t('actlog.device', 'Device')}</dt><dd>${[row.device ? deviceLabel(row.device) : '', row.address ? placeWord(row.address) : ''].filter(Boolean).join(' · ') || '—'}</dd></div>`}
        <div><dt>${t('actv.what', 'What')}</dt><dd>${[categoryLabel(row.category), more].filter(Boolean).join(' · ')}</dd></div>
        <div><dt>${t('actlog.result', 'Result')}</dt><dd>${resultLabel(row.result)}</dd></div>
      </dl>
      ${
        admin
          ? html`<details class="actlog-tech">
              <summary>${t('actlog.tech', 'Technical details')}</summary>
              <pre class="actlog-json" tabindex="0" data-i18n-aria-label="actlog.stored" aria-label="${t('actlog.stored', 'What is stored')}">${JSON.stringify(storedFields(row), null, 2)}</pre>
            </details>`
          : ''
      }
      ${
        actions
          ? html`<div class="actlog-actions">
              ${many && folder ? html`<button type="button" class="btn-pill-toggle is-primary" data-act="restore">${t('actv.restore_copy', 'Restore from a copy…')}</button>` : ''}
              ${row.person ? html`<button type="button" class="btn-pill-toggle" data-act="person">${t('actv.only_person', 'Only {name}', { name: row.name || row.person })}</button>` : ''}
              ${folder ? html`<button type="button" class="btn-pill-toggle" data-act="folder">${t('actv.open_folder', 'Open the folder')}</button>` : ''}
              ${many && admin ? html`<button type="button" class="btn-pill-toggle" data-act="tell">${t('actv.tell_me', 'Tell me when this happens')}</button>` : ''}
              ${full && row.address ? html`<button type="button" class="btn-pill-toggle" data-act="address">${t('actlog.only_address', 'Only this address')}</button>` : ''}
              ${admin && isAddress(row.address) && !row.no_block ? html`<button type="button" class="btn-pill-toggle is-danger" data-act="block">${t('actlog.block', 'Block this address')}</button>` : ''}
              ${
                many && (row.names || []).length > 1
                  ? html`<details class="actlog-names"><summary>${t('actv.file_names', '{n} file names', { n: row.names.length })}</summary>
                      <ul tabindex="0" aria-label="${t('actv.file_names', '{n} file names', { n: row.names.length })}">${row.names.slice(0, 200).map((n) => html`<li>${nameOf(n) || '—'}</li>`)}</ul></details>`
                  : ''
              }
            </div>`
          : ''
      }
    </div>`;
  const line = /** @type {HTMLButtonElement} */ (li.querySelector('.actlog-line'));
  const details = /** @type {HTMLElement} */ (li.querySelector('.actlog-details'));
  line.addEventListener('click', () => {
    const open = details.hidden;
    details.hidden = !open;
    line.setAttribute('aria-expanded', open ? 'true' : 'false');
    li.classList.toggle('is-open', open);
  });
  return li;
}

/** A day's heading: "Today" with its date, "Yesterday", or the date. */
export function dayHeading(ts, now = new Date()) {
  const li = document.createElement('li');
  li.className = 'actlog-day';
  li.setAttribute('role', 'presentation');
  const label = dayLabel(ts, now);
  const date = formatDate(ts * 1000, { weekday: 'short', day: 'numeric', month: 'short' });
  li.innerHTML = html`<span class="actlog-day-t">${label}</span>${label === date ? '' : html` <span class="actlog-day-d">${date}</span>`}`;
  return li;
}

/** Draws merged rows into a list under day headings, going on from what `list` already holds. */
export function drawDays(list, items, rowOpts = {}) {
  let day = list.dataset.day || '';
  for (const row of mergeRepeats(items)) {
    const label = new Date(row.ts * 1000).toDateString();
    if (label !== day) {
      day = label;
      list.append(dayHeading(row.ts));
    }
    list.append(entryRow(row, rowOpts));
  }
  list.dataset.day = day;
}

/** The When chips: how far back the list looks. */
export const WHEN = [
  ['day', 'actv.when_day', 'Today'],
  ['week', 'actv.when_week', '7 days'],
  ['month', 'actv.when_month', '30 days'],
  ['pick', 'actv.when_pick', 'Pick dates…'],
];
/** How far back each When looks, in seconds ('all' and picked dates: none). */
export const SPAN_SECS = { day: 86400, week: 7 * 86400, month: 30 * 86400, year: 365 * 86400, all: 0, pick: 0 };

/** A row of chips (one pressed): [value, key, English][]. */
export function chipRow(name, label, chips, value, dot = false) {
  return html`<div class="actlog-chips" role="group" aria-label="${label}" data-chips="${name}">
    ${chips.map(
      ([v, key, en]) =>
        html`<button type="button" class="actlog-chip${v === value ? ' active' : ''}${dot && v ? ' has-dot' : ''}" data-${name}="${v}" aria-pressed="${v === value ? 'true' : 'false'}">${dot && v ? html`<span class="actlog-dot is-${v}" aria-hidden="true"></span>` : ''}${t(key, en)}</button>`
    )}
  </div>`;
}

/** Presses one chip of a row and lets go of the others. */
export function pressChip(host, name, value) {
  host.querySelectorAll(`[data-${name}]`).forEach((c) => {
    const on = /** @type {HTMLElement} */ (c).getAttribute(`data-${name}`) === value;
    c.classList.toggle('active', on);
    c.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

/** The list's state line: loading, empty with a way to look further back, or an error with Try again. */
export function stateHtml(kind, text, action = '') {
  return html`<div class="actlog-state is-${kind}" role="${kind === 'error' ? 'alert' : 'status'}"><p>${text}</p>${
    action ? html`<button type="button" class="btn-pill-toggle" data-state-act>${action}</button>` : ''
  }</div>`;
}
