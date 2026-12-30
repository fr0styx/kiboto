/**
 * Activity's Household view: one timeline of everything Kiboto records, for administrators and
 * Viewers (audit:read); a Storage admin (activity:files) reads file changes in shared folders only.
 * Sign-ins and security events, every change made through Kiboto, file activity and, with the
 * System kind or the household's switch, the event log; newest first, filtered with chips (When,
 * Kind, Who) and exported on the server (/api/activity). Loaded with the Activity app, never on
 * first paint.
 */
import { api, ApiError } from '../api.js';
import { invalidateSwrPrefix, isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { t } from '../i18n.js';
import { formatDate } from '../format.js';
import { html } from '../html.js';
import { showToast, showDangerConfirm } from '../toast.js';
import { attachFilterChipBar } from '../ui/mobile-primitives.js';
import {
  chipRow,
  drawDays,
  faceLook,
  folderPath,
  isAdmin,
  keepWords,
  keptText,
  loadPlaces,
  nameOf,
  pressChip,
  stateHtml,
  svgIcon,
} from './activity-rows.js';
import { KibotoEventBus } from '../event-bus.js';

const DAY = 86400;
export const SPANS = { day: DAY, week: 7 * DAY, month: 30 * DAY, quarter: 90 * DAY, year: 365 * DAY, all: 0 };

function scopesOf(user) {
  return (user && (user.scopes || user.user?.scopes)) || [];
}

/** May this account read the whole household's activity (administrators and Viewers)? */
export function mayReadAll(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = scopesOf(user);
  return scopes.includes('*') || scopes.includes('audit:read') || scopes.includes('audit:*');
}

/** May this account open the Household view at all: the whole of it, or file changes in shared
 *  folders only (Storage admins, activity:files)? */
export function maySeeActivity(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = scopesOf(user);
  return mayReadAll(user) || scopes.includes('activity:files') || scopes.includes('activity:*');
}

export { isAdmin };

export { keptText }; // the keep line lives with the rows: My activity says it in the same words

/**
 * Settings → Security → Activity: the timeline opens in the Activity app, a window of its own (as
 * Apps and Kib's chat do), so the card says what it holds and opens it.
 * @param {HTMLElement | null} host
 */
export function renderActivityLink(host = document.getElementById('activity-log-mount')) {
  if (!host) return null;
  host.hidden = false;
  host.innerHTML = html`<div class="kb-title">${t('actapp.title', 'History')}</div>
    <div class="kb-sub is-spaced">${t('actv.link_security', 'Sign-ins, every change made through Kiboto, file activity and system events live in the History app. Its Settings hold what is recorded, how long it is kept, alerts and the copy to a syslog server.')}</div>
    <button type="button" class="btn-pill-toggle is-primary" data-actapp-open>${t('actapp.open', 'Open History')}</button>`;
  host
    .querySelector('[data-actapp-open]')
    ?.addEventListener('click', () => KibotoEventBus.emit('app:open', { id: 'activity' }));
  return host;
}

/** The window the date filter shows: [since, until) in seconds; null for "all". */
export function windowOf(span, end) {
  const len = SPANS[span];
  if (!len) return { since: null, until: null };
  return { since: end - len, until: end };
}

/** The query string for the filters (the same for the list, the groups and the export). */
export function activityParams(f, now = Date.now() / 1000) {
  const p = new URLSearchParams();
  const { since, until } = windowOf(f.span, f.end || now);
  if (since !== null) p.set('since', String(Math.floor(since)));
  if (until !== null && f.end && f.end < now - 60) p.set('until', String(Math.floor(until)));
  for (const k of ['person', 'address', 'category', 'trigger', 'q']) {
    const v = String(f[k] || '').trim();
    if (v) p.set(k, v);
  }
  return p;
}

/** "1 Dec – 7 Dec 2026", or "Everything kept". */
export function rangeLabel(f, now = Date.now() / 1000) {
  const { since, until } = windowOf(f.span, f.end || now);
  if (since === null) return t('actlog.all_kept', 'Everything kept');
  return t('actlog.range', '{from} – {to}', {
    from: formatDate(since * 1000),
    to: formatDate(Math.min(until, now) * 1000),
  });
}

/** Who reads the household's activity, in one line: "Seen by administrators and Viewers; Storage
 *  admins: file changes only" (from GET /api/activity/options `readers`). */
export function seenByText(readers, names) {
  // Kiboto's own roles by their people ("admins", "Viewers"); a role the household made, by its name
  const many = {
    superadmin: ['actv.many.superadmin', 'admins'],
    auditor: ['actv.many.auditor', 'Viewers'],
    storage_admin: ['actv.many.storage_admin', 'storage admins'],
  };
  const word = (r) => (many[r.id] ? t(many[r.id][0], many[r.id][1]) : names(r));
  const list = (words) =>
    words.length < 2
      ? words.join('')
      : t('actv.list_and', '{first} and {last}', { first: words.slice(0, -1).join(', '), last: words.at(-1) });
  // the household's admins first, as people read it
  const order = (r) => (r.id === 'superadmin' ? 0 : 1);
  const all = (readers || [])
    .filter((r) => !r.files_only)
    .sort((a, b) => order(a) - order(b))
    .map(word);
  const files = (readers || []).filter((r) => r.files_only).map(word);
  if (!all.length && !files.length) return '';
  const first = t('actv.seen_by', 'Seen by {roles}', { roles: list(all) });
  return files.length ? `${first}; ${t('actv.seen_files_only', '{roles}: files only', { roles: list(files) })}` : first;
}

/** The "This week" card's figures, in words (GET /api/activity/summary `counts`). */
export function weekFigures(c, filesOnly = false) {
  if (!c) return [];
  // a Storage admin reads file changes only: no sign-in figures, not even "0 sign-ins"
  // one person deleting many files within an hour (activity_timeline.MANY_AT_ONCE) needs a look
  const many = [c.many_at_once, t('actv.wk_many', 'many files at once'), c.many_at_once ? 'warn' : ''];
  if (filesOnly) return [many, [c.files, t('actv.wk_files', 'files changed')]];
  return [
    [c.signins, t('actv.wk_signins', 'sign-ins')],
    [c.new_devices, t('actv.wk_devices', 'new devices'), c.new_devices ? 'warn' : ''],
    [c.failed_signins, t('actv.wk_wrong', 'wrong passwords'), c.failed_signins >= 3 ? 'warn' : ''],
    many,
    [c.files, t('actv.wk_files', 'files changed')],
    [c.settings, t('actv.wk_settings', 'settings changed')],
  ];
}

export function weekCardHtml(counts, title = t('actv.this_week', 'This week'), filesOnly = false) {
  const figures = weekFigures(counts, filesOnly);
  if (!figures.length) return '';
  return html`<section class="actlog-week" aria-label="${title}"><h3 class="actlog-h">${title}</h3><ul>${figures.map(
    ([n, word, look]) => html`<li class="${look ? `is-${look}` : ''}"><b>${n || 0}</b> <span>${word}</span></li>`
  )}</ul></section>`;
}

/** The Kind chips: everything, each kind (Settings includes Storage); System only in the household view. */
export function kindChips(withSystem) {
  return [
    ['', 'actlog.cat.any', 'Everything'],
    ['signins', 'actlog.cat.signins', 'Sign-ins'],
    ['files', 'actlog.cat.files', 'Files'],
    ['sharing', 'actlog.cat.sharing', 'Sharing'],
    ['settings', 'actlog.cat.settings', 'Settings'],
    ['apps', 'actlog.cat.apps', 'Apps'],
    ['kib', 'actlog.cat.kib', 'Kib'],
    ...(withSystem ? [['system', 'actlog.cat.system', 'System']] : []),
  ];
}

// the household's When: the chips' spans and the longer ones, in one drop-down
const WHEN_ALL = [
  ['day', 'actv.when_day', 'Today'],
  ['week', 'actv.when_week', '7 days'],
  ['month', 'actv.when_month', '30 days'],
  ['quarter', 'actv.when_quarter', '90 days'],
  ['year', 'actv.when_year', 'A year'],
  ['all', 'actv.when_all', 'Everything kept'],
];

/** "What this list covers": what is recorded, in the household's own settings. */
export function coversHtml({ shares = null, retention = null, filesOnly = false } = {}) {
  const lines = [];
  if (!filesOnly)
    lines.push(['shield', t('actv.covers_all', 'Sign-ins, settings, apps and sharing for everyone in the household.')]);
  if (shares) {
    const on = shares.filter((r) => r.on && !r.private).map((r) => r.name);
    const all = shares.filter((r) => !r.private).length;
    lines.push([
      'file',
      on.length
        ? t('actv.covers_files', 'File changes in {n} of {all} shared folders: {names}.', {
            n: on.length,
            all,
            names: on.join(', '),
          })
        : t('actv.covers_no_files', 'No shared folder records file changes yet.'),
    ]);
  }
  lines.push(['lock', t('actv.covers_homes', 'Home folders are never recorded.')]);
  if (retention)
    lines.push([
      'clock',
      t('actv.covers_kept', 'Kept {signins}; file changes and system events {files}.', {
        signins: retention.signins ? keepWords(retention.signins) : t('actv.until_deleted', 'until deleted'),
        files: keepWords(retention.files || 90),
      }),
    ]);
  return html`<section class="actlog-covers" aria-labelledby="actlog-covers-h">
    <h3 class="actlog-h" id="actlog-covers-h">${t('actv.covers', 'What this list covers')}</h3>
    <ul>${lines.map(([icon, words]) => html`<li>${svgIcon(icon)}<span>${words}</span></li>`)}</ul>
    <button type="button" class="actlog-link" data-recorded>${t('actv.change_in_settings', 'Change in History settings')} ›</button>
  </section>`;
}

/** "Person: sam ×" marks for the filters that are on beyond the chips (person, address, search). */
function marksHtml(f) {
  const marks = [];
  if (f.person) marks.push(['person', t('actv.mark_person', 'Person: {v}', { v: f.person })]);
  if (f.address) marks.push(['address', t('actv.mark_address', 'Address: {v}', { v: f.address })]);
  if (f.q) marks.push(['q', t('actv.mark_q', 'Search: {v}', { v: f.q })]);
  return marks
    .map(
      ([k, words]) =>
        html`<button type="button" class="actlog-mark" data-unmark="${k}" aria-label="${t('actv.unmark', 'Remove the filter {what}', { what: words })}">${words} <span aria-hidden="true">×</span></button>`
    )
    .join('');
}

/** The Who drop-down with the faces of the people with the most entries
 *  (GET /api/activity/groups?by=person). */
function whoHtml(groups, chosen) {
  const people = (groups || []).filter((g) => g.key).slice(0, 12);
  if (!people.length) return '';
  return html`<label class="actlog-select${chosen ? ' active' : ''}">
    <span class="actlog-faces" aria-hidden="true">${people.slice(0, 3).map(
      (g) =>
        html`<span class="actlog-face is-${faceLook(g.key)}">${String(g.name || g.key)
          .slice(0, 1)
          .toUpperCase()}</span>`
    )}</span>
    <span class="actlog-select-l">${t('actv.who', 'Who')}:</span>
    <select data-who-select aria-label="${t('actv.who', 'Who')}" data-i18n-aria-label="actv.who">
      <option value="">${t('actv.who_all', 'Everyone')}</option>
      ${people.map((g) => html`<option value="${g.key}"${g.key === chosen ? ' selected' : ''}>${g.name || g.key}</option>`)}
    </select>
  </label>`;
}

/** The people with entries under the filters, each with how many: Group by person. */
function byPersonHtml(groups) {
  const people = (groups || []).filter((g) => g.key);
  if (!people.length) return stateHtml('empty', t('actv.none_match', 'Nothing matches these filters.'));
  return html`<ul class="actlog-people">${people.map(
    (g) => html`<li><button type="button" class="actlog-line" data-person-pick="${g.key}">
      <span class="actlog-av is-${faceLook(g.key)}" aria-hidden="true">${String(g.name || g.key)
        .slice(0, 1)
        .toUpperCase()}</span>
      <span class="actlog-main"><span class="actlog-what">${g.name || g.key}</span></span>
      <span class="actlog-count">${g.count}</span>
    </button></li>`
  )}</ul>`;
}

/**
 * Draws the Household view into `host`.
 * @param {HTMLElement | null} host
 * @param {{ category?: string, span?: string, person?: string, friendly?: boolean, now?: () => number, roleName?: (r: any) => string, tools?: HTMLElement | null, openSettings?: () => void }} [opts]
 *   `tools` is where who sees it, the search box and Download go (the window's bar).
 */

/** Client-side free-text match across actor, target, IP, filename, container, and summary. */
function flattenFieldValues(val) {
  if (val == null || val === '') return [];
  if (typeof val === 'string' || typeof val === 'number' || typeof val === 'boolean') return [String(val)];
  if (Array.isArray(val)) return val.flatMap(flattenFieldValues);
  if (typeof val === 'object') return Object.values(val).flatMap(flattenFieldValues);
  return [];
}

export function matchesActivityQuery(row, rawQuery) {
  const q = String(rawQuery || '')
    .trim()
    .toLowerCase();
  if (!q) return true;
  if (!row || typeof row !== 'object') return false;
  const hay = [
    row.name,
    row.person,
    row.actor,
    row.actor_username,
    row.address,
    row.ip,
    row.actor_ip,
    row.target,
    row.path,
    row.file,
    row.filename,
    row.container,
    row.app,
    row.summary,
    row.title,
    row.message,
    row.detail,
    row.what,
    row.kind,
    row.category,
    row.text,
    row.device,
    row.via,
    row.label,
    row.area,
    ...flattenFieldValues(row.details),
    ...flattenFieldValues(row.fields),
  ]
    .filter((v) => v != null && v !== '')
    .join(' ')
    .toLowerCase();
  return hay.includes(q);
}

export async function renderActivityLog(host = document.getElementById('activity-log-mount'), opts = {}) {
  if (!host) return null;
  const now = opts.now || (() => Date.now() / 1000);
  const f = {
    span: opts.span || 'week',
    end: 0,
    category: opts.category || '',
    person: opts.person || '',
    address: '',
    q: '',
  };
  const DEFAULTS = { span: 'week', category: '', person: '', address: '', q: '' };
  const admin = isAdmin();
  const all = mayReadAll();
  const rowOpts = { admin, full: all, friendly: Boolean(opts.friendly), faces: true };
  const tools = opts.tools || null;
  const toolsHtml = html`<span class="actapp-pill" data-actlog-seen hidden>${svgIcon('shield')}<span></span></span>
    <label class="actlog-search">${svgIcon('search')}<input type="search" class="actlog-q" placeholder="${t('actv.search_hint', 'Search person, file, IP, app…')}" aria-label="${t('actlog.search', 'Search the activity')}" data-i18n-aria-label="actlog.search"></label>
    <button type="button" class="actlog-btn actlog-live-btn" data-actlog-live aria-pressed="false" title="${t('actv.live_tip', 'Auto-refresh activity while this window is open')}"><span class="actlog-live-dot" aria-hidden="true"></span><span>${t('actv.live', 'Live')}</span></button>
    <details class="actlog-dl">
      <summary class="actlog-btn">${svgIcon('download')}<span data-dl-label>${t('actv.download', 'Download these')}</span>${svgIcon('down', 'actlog-svg actlog-chev')}</summary>
      <div class="actlog-dl-menu">
        <button type="button" class="actlog-btn" data-save="csv">${t('actlog.export_csv', 'Save as CSV')}</button>
        <button type="button" class="actlog-btn" data-save="json">${t('actlog.export_json', 'Save as JSON')}</button>
      </div>
    </details>`;
  if (tools) tools.innerHTML = toolsHtml;
  host.hidden = false;
  host.classList.add('actlog', 'actlog--household');
  host.innerHTML = html`
    ${tools ? '' : html`<div class="actlog-tools">${toolsHtml}</div>`}
    <div class="actlog-filters">
      <label class="actlog-select" data-when-box>
        <span class="actlog-select-l">${t('actv.when', 'When')}:</span>
        <select data-when-select aria-label="${t('actv.when', 'When')}" data-i18n-aria-label="actv.when">
          ${WHEN_ALL.map(([v, key, en]) => html`<option value="${v}"${v === f.span ? ' selected' : ''}>${t(key, en)}</option>`)}
        </select>
      </label>
      <div class="actlog-who-mount"></div>
      ${all ? html`<span class="actlog-fsep" aria-hidden="true"></span>${chipRow('cat', t('actv.kind', 'Type'), kindChips(true), f.category, true)}` : ''}
      <span class="actlog-marks"></span>
      <button type="button" class="actlog-link actlog-clear" hidden>${t('actv.clear', 'Clear')}</button>
      <button type="button" class="actlog-link actlog-group" aria-pressed="false">${t('actv.group_person', 'Group by person')}</button>
    </div>
    <div class="actlog-mine-grid">
      <div class="actlog-mine-main actlog-card">
        <div class="actlog-state-mount"></div>
        <ol class="actlog-list" aria-label="${t('actv.household', 'Household')}" data-i18n-aria-label="actv.household"></ol>
        <div class="actlog-people-mount" hidden></div>
        <div class="actlog-foot">
          ${svgIcon('clock')}
          <p class="actlog-kept" data-actlog-kept></p>
          <button type="button" class="actlog-btn actlog-older" hidden>${t('actv.older', 'Show older')}</button>
        </div>
      </div>
      <aside class="actlog-mine-side">
        <div class="actlog-week-mount"></div>
        <div class="actlog-covers-mount"></div>
      </aside>
    </div>`;
  const $ = (sel) => /** @type {HTMLElement} */ (host.querySelector(sel));
  const inTools = (sel) => /** @type {HTMLElement} */ ((tools || host).querySelector(sel));
  const filterBar = /** @type {HTMLElement | null} */ (host.querySelector('.actlog-filters'));
  if (filterBar) attachFilterChipBar(filterBar);
  const list = $('.actlog-list');
  const state = $('.actlog-state-mount');
  const older = /** @type {HTMLButtonElement} */ ($('.actlog-older'));
  const q = /** @type {HTMLInputElement} */ (inTools('.actlog-q'));
  const people = $('.actlog-people-mount');
  const rowsByKey = new Map();
  let cursor = null;
  let ticket = 0;
  let grouped = false;
  let lastGroups = [];
  /** @type {any} */
  let lastDefaultRes = null;
  /** @type {any[]} */
  let lastDisplayItems = [];
  let loading = false;
  let liveOn = false;
  /** @type {ReturnType<typeof setInterval> | null} */
  let liveTimer = null;
  const liveIntervalMs = Math.max(250, Number(opts.liveIntervalMs) || 5000);
  const covers = { shares: null, retention: null, filesOnly: false };
  const isDefaultFilter = () => f.span === 'week' && !f.category && !f.person && !f.address && !f.q;
  const drawCovers = () => ($('.actlog-covers-mount').innerHTML = coversHtml(covers));

  function drawFilters() {
    pressChip(host, 'cat', f.category);
    const when = /** @type {HTMLSelectElement} */ ($('[data-when-select]'));
    when.value = f.span;
    $('[data-when-box]').classList.toggle('active', f.span !== 'week');
    const who = /** @type {HTMLSelectElement | null} */ (host.querySelector('[data-who-select]'));
    if (who) who.value = f.person;
    $('.actlog-marks').innerHTML = marksHtml({
      ...f,
      person: who && [...who.options].some((o) => o.value === f.person) ? '' : f.person,
    });
    $('.actlog-clear').hidden = Object.entries(DEFAULTS).every(([k, v]) => f[k] === v);
  }

  async function loadWho() {
    try {
      const p = activityParams({ ...f, person: '' }, now());
      p.set('by', 'person');
      const res = await api.get(`/api/activity/groups?${p}`);
      lastGroups = (res.groups || []).map((g) => ({ ...g, name: res.names?.[g.key] || g.key }));
      $('.actlog-who-mount').innerHTML = whoHtml(lastGroups, f.person);
      const total = lastGroups
        .filter((g) => !f.person || g.key === f.person)
        .reduce((n, g) => n + (Number(g.count) || 0), 0);
      inTools('[data-dl-label]').textContent = total
        ? t('actv.download_n', 'Download these {n}', { n: total })
        : t('actv.download', 'Download these');
      if (grouped) people.innerHTML = byPersonHtml(lastGroups);
      drawFilters();
    } catch {
      $('.actlog-who-mount').innerHTML = '';
    }
  }

  async function loadWeek() {
    try {
      const res = await api.get('/api/activity/summary');
      covers.filesOnly = Boolean(res.files_only);
      $('.actlog-week-mount').innerHTML = weekCardHtml(res.counts, undefined, covers.filesOnly);
    } catch {
      $('.actlog-week-mount').innerHTML = '';
    }
    covers.shares = await api
      .get('/api/storage/shares')
      .then((r) =>
        Promise.all(
          ((r && r.shares) || [])
            .map((x) => x.name)
            .filter(Boolean)
            .map((n) =>
              api
                .get(`/api/storage/shares/${encodeURIComponent(n)}/activity`)
                .then((st) => ({ ...st, name: n }))
                .catch(() => null)
            )
        )
      )
      .then((rows) => rows.filter(Boolean))
      .catch(() => null);
    drawCovers();
  }

  function applyActivityData(res, append = false) {
    $('.actlog-foot').hidden = false;
    if (res.files_only)
      seen(t('actv.files_only_me', 'You see file changes in shared folders only: no sign-ins, devices or addresses.'));
    const kept = keptText(res.retention);
    if (kept) host.querySelectorAll('[data-actlog-kept]').forEach((k) => (k.textContent = kept));
    if (res.retention && !covers.retention) {
      covers.retention = res.retention;
      drawCovers();
    }
    if (!append) {
      list.replaceChildren();
      list.dataset.day = '';
      rowsByKey.clear();
    }
    // Clone rows with display names ("Sam", not "sam") without mutating cached SWR items in place.
    const displayItems = (res.items || []).map((item) =>
      res.names?.[item.person] ? { ...item, name: res.names[item.person] } : item
    );
    if (!append) lastDisplayItems = displayItems;
    else lastDisplayItems = [...lastDisplayItems, ...displayItems];
    const visibleItems = displayItems;
    for (const row of displayItems) rowsByKey.set(row.key, row);
    drawDays(list, visibleItems, rowOpts);
    cursor = res.next || null;
    older.hidden = !cursor;
    state.innerHTML =
      !append && !visibleItems.length
        ? stateHtml('empty', emptyText(f), f.span === 'all' ? '' : t('actv.further', 'Look further back'))
        : '';
  }

  async function load(append = false) {
    drawFilters();
    const mine = ++ticket;
    loading = true;
    const isDef = !append && isDefaultFilter();
    const p = activityParams(f, now());
    p.set('limit', '100');
    if (append && cursor) p.set('cursor', cursor);
    if (!append) {
      list.setAttribute('aria-busy', 'true');
      list.classList.add('is-loading');
      state.innerHTML =
        list.children.length || lastDefaultRes ? '' : stateHtml('loading', t('actv.loading', 'Loading the activity…'));
    }
    try {
      const [res] = await Promise.all([api.get(`/api/activity?${p}`), loadPlaces()]); // places: Files' names
      if (mine !== ticket) return;
      if (isDef) writeSwr('activity:all', res);
      if (isDef && lastDefaultRes !== null && isSwrSame(lastDefaultRes, res)) {
        cursor = res.next || null;
        older.hidden = !cursor;
        return;
      }
      lastDefaultRes = isDef ? res : null;
      applyActivityData(res, append);
    } catch (err) {
      if (mine !== ticket) return;
      const isAuth =
        (err instanceof ApiError && (err.error === 'activity_password' || err.status === 403 || err.status === 401)) ||
        err?.status === 401 ||
        err?.status === 403;
      if (isAuth) {
        invalidateSwrPrefix('activity:');
      }
      if (!isAuth && isDef && lastDefaultRes !== null) {
        return;
      }
      lastDefaultRes = null;
      list.replaceChildren();
      older.hidden = true;
      if (err instanceof ApiError && err.error === 'activity_password') {
        $('.actlog-foot').hidden = true; // nothing to say how long it is kept until the list shows
        state.innerHTML = lockedHtml();
        /** @type {HTMLInputElement | null} */ (state.querySelector('input'))?.focus();
        return;
      }
      state.innerHTML =
        err instanceof ApiError && err.status === 403
          ? stateHtml(
              'denied',
              t(
                'actv.denied',
                "Only administrators and Viewers see the household's activity. Your own is under My activity."
              )
            )
          : stateHtml(
              'error',
              t('actlog.load_failed', "Couldn't load the activity: {error}", { error: err?.message || '' }),
              t('actv.retry', 'Try again')
            );
    } finally {
      if (mine === ticket) {
        loading = false;
        list.removeAttribute('aria-busy');
        list.classList.remove('is-loading');
      }
    }
  }

  function seen(words) {
    const pill = inTools('[data-actlog-seen]');
    /** @type {HTMLElement} */ (pill.lastElementChild).textContent = words;
    pill.hidden = !words;
  }

  function setFilter(changes) {
    Object.assign(f, changes);
    load(false);
    loadWho();
  }

  host.onchange = (ev) => {
    const el = /** @type {HTMLSelectElement} */ (ev.target);
    if (el.matches('[data-when-select]')) setFilter({ span: el.value, end: 0 });
    else if (el.matches('[data-who-select]')) setFilter({ person: el.value });
  };

  const onClick = (ev) => {
    const el = /** @type {HTMLElement} */ (ev.target);
    const chip = /** @type {HTMLElement | null} */ (el.closest('[data-cat]'));
    if (chip) {
      setFilter({ category: chip.dataset.cat || '' });
      return;
    }
    if (el.closest('.actlog-group')) {
      grouped = !grouped;
      $('.actlog-group').setAttribute('aria-pressed', grouped ? 'true' : 'false');
      list.hidden = grouped;
      people.hidden = !grouped;
      if (grouped) people.innerHTML = byPersonHtml(lastGroups);
      return;
    }
    const pickPerson = /** @type {HTMLElement | null} */ (el.closest('[data-person-pick]'))?.dataset.personPick;
    if (pickPerson) {
      grouped = false;
      $('.actlog-group').setAttribute('aria-pressed', 'false');
      list.hidden = false;
      people.hidden = true;
      setFilter({ person: pickPerson });
      return;
    }
    if (el.closest('[data-recorded]')) {
      opts.openSettings?.();
      return;
    }
    const unmark = /** @type {HTMLElement | null} */ (el.closest('[data-unmark]'))?.dataset.unmark;
    if (unmark) {
      if (unmark === 'q') q.value = '';
      setFilter({ [unmark]: '' });
      return;
    }
    if (el.closest('.actlog-clear')) {
      q.value = '';
      setFilter({ ...DEFAULTS });
      return;
    }
    if (el.closest('[data-state-act]')) {
      if (state.querySelector('.is-empty')) setFilter({ span: wider(f.span) });
      else load(false);
      return;
    }
    if (el.closest('[data-actlog-live]')) {
      setLive(!liveOn);
      return;
    }
    const save = /** @type {HTMLElement | null} */ (el.closest('[data-save]'))?.dataset.save;
    if (save) {
      saveAs(save);
      return;
    }
    const act = /** @type {HTMLElement | null} */ (el.closest('[data-act]'));
    if (act) onAction(act);
  };
  host.onclick = onClick;
  host.onsubmit = (ev) => {
    const form = /** @type {HTMLElement} */ (ev.target);
    if (!form.matches('.actlog-locked')) return;
    ev.preventDefault();
    unlock(/** @type {HTMLFormElement} */ (form));
  };

  async function unlock(form) {
    const input = /** @type {HTMLInputElement} */ (form.querySelector('input'));
    const why = /** @type {HTMLElement} */ (form.querySelector('.actlog-locked-why'));
    try {
      await api.post('/api/activity/unlock', { current_password: input.value });
      state.innerHTML = '';
      loadWeek();
      loadWho();
      load(false);
    } catch (err) {
      input.value = '';
      why.textContent = err?.message || '';
      input.focus();
    }
  }
  if (tools) tools.onclick = onClick;

  function onAction(b) {
    const row = rowsByKey.get(/** @type {HTMLElement} */ (b.closest('.actlog-row'))?.dataset.key || '');
    if (!row) return;
    const what = b.dataset.act;
    if (what === 'person') setFilter({ person: row.person });
    else if (what === 'address') setFilter({ address: row.address });
    else if (what === 'block') blockAddress(row.address);
    else if (what === 'folder') /** @type {any} */ (window).openFileManager?.(folderPath(row));
    else if (what === 'restore') {
      const dir = folderPath(row);
      import('./file-versions.js').then((m) => m.openPreviousVersions(dir, nameOf(dir) || dir)).catch(() => {});
    } else if (what === 'tell') tellMe();
  }

  /** Tell me when this happens: the admins' alert for many files deleted at once, turned on. */
  async function tellMe() {
    try {
      await api.put('/api/activity/alerts', { alerts: { many_deletes: true } });
      showToast(t('actlog.alerts_saved', 'Activity alerts saved'), 'success');
    } catch (err) {
      showToast(t('actlog.save_failed', "Couldn't save: {error}", { error: err?.message || '' }), 'error');
    }
  }

  function blockAddress(ip) {
    showDangerConfirm(
      t('actlog.block', 'Block this address'),
      t(
        'actlog.block_confirm',
        '{ip} gets no answer from Kiboto, its file sharing or its apps until you unblock it under Security. Block it?',
        { ip }
      ),
      async () => {
        try {
          await api.post('/api/security/ip-blocks', {
            ip,
            reason: t('actlog.block_reason', 'blocked from the History screen'),
          });
          showToast(t('actlog.blocked', '{ip} is blocked', { ip }), 'success');
          load(false);
        } catch (err) {
          showToast(
            t('actlog.block_failed', "Couldn't block {ip}: {error}", { ip, error: err?.message || '' }),
            'error'
          );
        }
      }
    );
  }

  async function saveAs(format) {
    const p = activityParams(f, now());
    p.set('format', format);
    const day = new Date(now() * 1000).toISOString().slice(0, 10);
    /** @type {HTMLDetailsElement} */ (inTools('.actlog-dl')).open = false;
    try {
      await api.downloadBlob(`/api/activity/export?${p}`, `kiboto-activity-${day}.${format}`, {
        onHeaders: (headers) => {
          const limit = Number(headers.get('x-kiboto-truncated')) || 0;
          if (limit)
            showToast(
              t(
                'actlog.export_truncated',
                'Saved the newest {count, plural, one {# entry} other {# entries}} only. Choose fewer days to save the older ones.',
                { count: limit }
              ),
              'warn'
            );
        },
      });
    } catch (err) {
      showToast(
        t('actlog.export_failed', "Couldn't save the activity: {error}", { error: err?.message || '' }),
        'error'
      );
    }
  }

  function isHostVisible() {
    if (!host.isConnected) return false;
    if (host.closest('[hidden]')) return false;
    if (typeof document !== 'undefined' && document.hidden) return false;
    const win = host.closest('.activity-window');
    if (win) {
      if (win.classList.contains('window-minimized') || /** @type {HTMLElement} */ (win).style.display === 'none')
        return false;
    }
    return true;
  }

  function stopLive() {
    liveOn = false;
    if (liveTimer !== null) {
      clearInterval(liveTimer);
      liveTimer = null;
    }
    const btn = inTools('[data-actlog-live]');
    if (btn) {
      btn.classList.remove('is-live');
      btn.setAttribute('aria-pressed', 'false');
    }
  }

  function setLive(on) {
    if (!on) {
      stopLive();
      return;
    }
    liveOn = true;
    const btn = inTools('[data-actlog-live]');
    if (btn) {
      btn.classList.add('is-live');
      btn.setAttribute('aria-pressed', 'true');
    }
    if (liveTimer !== null) clearInterval(liveTimer);
    liveTimer = setInterval(() => {
      if (!host.isConnected) {
        destroy();
        return;
      }
      if (!liveOn || loading || !isHostVisible()) return;
      void load(false);
    }, liveIntervalMs);
  }

  const onVisibility = () => {
    if (!host.isConnected) {
      destroy();
      return;
    }
    if (liveOn && !loading && isHostVisible()) void load(false);
  };
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVisibility);

  let timer = null;
  function destroy() {
    stopLive();
    clearTimeout(timer);
    if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisibility);
  }

  function filterLoadedNow(val) {
    if (grouped || !lastDisplayItems.length) return;
    const matched = val ? lastDisplayItems.filter((item) => matchesActivityQuery(item, val)) : lastDisplayItems;
    list.replaceChildren();
    list.dataset.day = '';
    drawDays(list, matched, rowOpts);
    state.innerHTML = !matched.length
      ? stateHtml('empty', emptyText({ ...f, q: val }), f.span === 'all' ? '' : t('actv.further', 'Look further back'))
      : '';
  }

  q.addEventListener('input', () => {
    const val = q.value.trim();
    filterLoadedNow(val);
    clearTimeout(timer);
    timer = setTimeout(() => setFilter({ q: val }), 300);
  });
  older.addEventListener('click', () => load(true));
  api
    .get('/api/activity/options')
    .then((o) => {
      const line = seenByText(o.readers, opts.roleName || ((r) => r.name));
      if (line && all) seen(line);
    })
    .catch(() => {});
  if (isDefaultFilter()) {
    const cached = readSwr('activity:all')?.data;
    if (cached && Array.isArray(cached.items)) {
      lastDefaultRes = cached;
      drawFilters();
      applyActivityData(cached, false);
    }
  }
  loadWeek();
  loadWho();
  await load(false);
  return { load, filters: f, setFilter, setLive, destroy };
}

/** Ask for my password first is on: the household list shows after the reader's own password. */
function lockedHtml() {
  return html`<form class="actlog-locked">
    ${svgIcon('lock', 'actlog-svg actlog-locked-ic')}
    <p class="actlog-locked-t">${t('actv.locked', "Enter your password to see the household's activity.")}</p>
    <p class="actlog-note">${t('actv.locked_n', 'Asked because an administrator turned on Ask for my password first.')}</p>
    <span class="actlog-locked-row">
      <input type="password" class="actset-input" autocomplete="current-password" required placeholder="${t('login.password_label', 'Password')}" aria-label="${t('login.password_label', 'Password')}" data-i18n-aria-label="login.password_label">
      <button type="submit" class="btn-pill-toggle is-primary">${t('actv.unlock', 'Show the activity')}</button>
    </span>
    <p class="actlog-locked-why" role="alert"></p>
  </form>`;
}

/** The empty list's words: what was looked through. */
function emptyText(f) {
  const words = {
    day: t('actv.none_day', 'Nothing today.'),
    week: t('actv.none_week', 'Nothing in the last 7 days.'),
    month: t('actv.none_month', 'Nothing in the last 30 days.'),
    year: t('actv.none_year', 'Nothing in the last year.'),
  };
  return (
    (f.category || f.person || f.address || f.q ? t('actv.none_match', 'Nothing matches these filters.') + ' ' : '') +
    (words[f.span] || t('actv.none_all', 'Nothing kept yet.'))
  );
}

/** The next wider When: Today → 7 days → 30 days → 90 days → a year → everything kept. */
export function wider(span) {
  const order = WHEN_ALL.map(([v]) => v);
  return order[Math.min(order.indexOf(span) + 1, order.length - 1)] || 'all';
}
