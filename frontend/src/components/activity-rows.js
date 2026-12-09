/**
 * One entry of the activity timeline as the Activity screen and My activity draw it: a sentence in
 * the reader's language, who, from which device and address, what set it off, and the stored
 * fields when it is opened (backend/services/activity_timeline.py gives the entries).
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { formatDate, formatDateTime, formatTime } from '../format.js';
import { html } from '../html.js';
import { signinSentence } from './history-signins.js';
import { deviceLabel } from '../device-name.js';
import { actionLabel } from './file-activity.js';
import { eventView } from '../event-view.js';
import { dayLabel } from './events.js';
import { placesFrom } from './fm-places.js';
import '../styles/activity-lazy.css'; // the timeline's own sheet loads with the first activity screen

export const CATEGORIES = ['signins', 'settings', 'files', 'apps', 'storage', 'system'];
export const TRIGGERS = ['person', 'app', 'schedule', 'kiboto'];

export function categoryLabel(cat) {
  const words = {
    signins: t('actlog.cat.signins', 'Sign-ins'),
    settings: t('actlog.cat.settings', 'Settings'),
    files: t('actlog.cat.files', 'Files'),
    apps: t('actlog.cat.apps', 'Apps'),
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

/** The entry as one sentence, and a second line where the store has one. A change without a label
 *  or a route start of its own reads "Changed <area> settings" (the server gives most a key). */
export function entrySentence(row) {
  if (row.source === 'change') {
    let text = row.kind ? t(`actlog.l.${row.kind}`, row.text) : '';
    if (!text)
      text =
        !row.area || row.area === 'other'
          ? t('actlog.changed_other', 'Changed something')
          : t('actlog.changed', 'Changed {area} settings', { area: areaWord(row.area) });
    return { text, more: '' };
  }
  if (row.source === 'security') {
    return {
      text: signinSentence({
        event_type: row.kind,
        actor_username: row.person,
        actor_ip: row.address,
        details: row.details || {},
      }),
      more: '',
    };
  }
  if (row.source === 'file') {
    const f = row.fields || {};
    const where = folderOf(f.path);
    const text = t('actv.file_row', '{action}: {name}', { action: actionLabel(row.kind), name: nameOf(f.path) || '—' });
    if (f.target) {
      const place = row.kind === 'rename' ? nameOf(f.target) : folderOf(f.target) || nameOf(f.target);
      return { text, more: t('actv.file_to', 'to {place}', { place }) };
    }
    return { text, more: where ? t('actv.file_in', 'in {place}', { place: where }) : f.detail || '' };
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

/** The icon of an entry: what kind of thing it is, or a shield when it needs a look. */
export function iconOf(row) {
  if (row.result === 'refused' || row.result === 'failed' || row.result === 'warning') return 'i-shield';
  if (row.source === 'event') return 'i-clock';
  const icons = {
    signins: 'i-key',
    settings: 'i-sliders',
    files: 'i-save',
    apps: 'i-docker',
    storage: 'i-storage',
    system: 'i-management',
  };
  return icons[row.category] || 'i-activity';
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

/** Repeats merged: one entry for the same thing by the same person from the same device in a row
 *  (six sign-ins from one laptop), carrying how many it stands for and the keys it holds. */
export function mergeRepeats(items) {
  const out = [];
  for (const row of items || []) {
    const last = out[out.length - 1];
    const same =
      last &&
      last.source === row.source &&
      last.kind === row.kind &&
      last.person === row.person &&
      last.device === row.device &&
      last.address === row.address &&
      last.result === row.result &&
      new Date(last.ts * 1000).toDateString() === new Date(row.ts * 1000).toDateString() &&
      (row.source !== 'file' || last.fields?.path === row.fields?.path);
    if (same) {
      last.count = (last.count || 1) + 1;
      last.keys.push(row.key);
    } else out.push({ ...row, count: 1, keys: [row.key] });
  }
  return out;
}

/** The second line of a row in plain words: who (household), on what, at home or from outside. */
export function subLine(row, { mine = false, plain = false, admin = false } = {}) {
  const parts = [];
  if (!mine) parts.push(row.person || triggerLabel(row.trigger));
  if (!plain && row.device) parts.push(deviceLabel(row.device));
  if (!plain && row.address) parts.push(placeWord(row.address));
  if (!plain && admin && row.address) parts.push(row.address); // an administrator blocks by it
  if (row.person && (row.trigger === 'schedule' || row.trigger === 'app')) parts.push(triggerLabel(row.trigger));
  if (row.count > 1) parts.push(t('actv.times', 'Times: {n}', { n: row.count }));
  return parts.filter(Boolean).join(' · ');
}

/** One row (an <li>): the line opens the details in place, facts in words. Only an administrator
 *  gets the stored fields (route, method, status, correlation id), folded under "Technical details"
 *  (Activity audit). `plain` (a kid's own list) leaves out devices and addresses.
 *  @param {any} row
 *  @param {{ mine?: boolean, actions?: boolean, admin?: boolean, plain?: boolean, friendly?: boolean, full?: boolean }} [opts]
 *    `full`: the reader sees the whole household (Only this address is offered). */
export function entryRow(
  row,
  { mine = false, actions = true, admin = false, plain = false, friendly = false, full = true } = {}
) {
  const { text, more } = entrySentence(row);
  const li = document.createElement('li');
  li.className = `actlog-row is-${row.result || 'ok'} is-${row.category || 'system'}`;
  li.dataset.key = row.key;
  const detailId = `actlog-d-${String(row.key).replace(/[^a-z0-9]/gi, '-')}`;
  const look =
    row.result === 'failed' || row.result === 'refused' ? 'crit' : row.result === 'warning' ? 'warn' : 'plain';
  const sub = subLine(row, { mine, plain, admin });
  const how = [triggerLabel(row.trigger), row.via, row.fields?.protocol].filter(Boolean).join(' · ');
  li.innerHTML = html`
    <button type="button" class="actlog-line" aria-expanded="false" aria-controls="${detailId}">
      <span class="actlog-ic" aria-hidden="true"><svg class="ic"><use href="#${iconOf(row)}"/></svg></span>
      <span class="actlog-main">
        <span class="actlog-what">${text}</span>
        ${more ? html`<span class="actlog-more">${more}</span>` : ''}
        ${sub ? html`<span class="actlog-sub">${sub}</span>` : ''}
      </span>
      <span class="actlog-tags">
        ${row.result && row.result !== 'ok' ? html`<span class="kb-tag kb-tag--${look}">${resultLabel(row.result)}</span>` : ''}
        ${row.count > 1 ? html`<span class="actlog-count">${row.count}</span>` : ''}
        <span class="actlog-time">${timeText(row.ts, friendly)}</span>
      </span>
    </button>
    <div class="actlog-details" id="${detailId}" hidden>
      <dl class="actlog-facts">
        <dt>${t('actlog.when', 'When')}</dt><dd>${formatDateTime(row.ts)}</dd>
        ${mine ? '' : html`<dt>${t('actlog.who', 'Who')}</dt><dd>${row.person || '—'}</dd>`}
        <dt>${t('actv.how', 'How')}</dt><dd>${how || '—'}</dd>
        <dt>${t('actlog.category', 'Category')}</dt><dd>${categoryLabel(row.category)}</dd>
        ${plain ? '' : html`<dt>${t('actlog.device', 'Device')}</dt><dd>${row.device ? deviceLabel(row.device) : '—'}</dd>`}
        ${plain ? '' : html`<dt>${t('actlog.address', 'Address')}</dt><dd>${row.address ? `${row.address} (${placeWord(row.address)})` : '—'}</dd>`}
        <dt>${t('actlog.result', 'Result')}</dt><dd>${resultLabel(row.result)}</dd>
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
              ${row.person ? html`<button type="button" class="btn-pill-toggle" data-act="person">${t('actv.only_person', 'Only {name}', { name: row.person })}</button>` : ''}
              ${full && row.address ? html`<button type="button" class="btn-pill-toggle" data-act="address">${t('actlog.only_address', 'Only this address')}</button>` : ''}
              ${admin && isAddress(row.address) && !row.no_block ? html`<button type="button" class="btn-pill-toggle is-danger" data-act="block">${t('actlog.block', 'Block this address')}</button>` : ''}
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
  ['year', 'actv.when_year', 'A year'],
  ['all', 'actv.when_all', 'Everything kept'],
];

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
