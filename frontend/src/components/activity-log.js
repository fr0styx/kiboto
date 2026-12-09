/**
 * Activity's Household view: one timeline of everything Kiboto records, for administrators and
 * Viewers (audit:read); a Storage admin (activity:files) reads file changes in shared folders only.
 * Sign-ins and security events, every change made through Kiboto, file activity and, with the
 * System kind or the household's switch, the event log; newest first, filtered with chips (When,
 * Kind, Who) and exported on the server (/api/activity). Loaded with the Activity app, never on
 * first paint.
 */
import { api, ApiError } from '../api.js';
import { t } from '../i18n.js';
import { formatDate } from '../format.js';
import { html } from '../html.js';
import { showToast, showDangerConfirm } from '../toast.js';
import { CATEGORIES, WHEN, chipRow, drawDays, isAdmin, pressChip, stateHtml } from './activity-rows.js';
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

/** How long one kind of entry is kept, in words: "90 days". */
function daysText(n) {
  return t('actlog.days', '{n, plural, one {# day} other {# days}}', { n });
}

/**
 * The intro's second sentence, from what the server says (GET /api/activity `retention`): sign-ins
 * and changes follow KIBOTO_AUDIT_RETENTION_DAYS, 0 = until deleted. It said "a year … 90 days"
 * whatever the setting was (Activity audit).
 * @param {{ signins?: number, files?: number, events?: number } | undefined} r
 */
export function keptText(r) {
  if (!r) return '';
  const files = daysText(r.files);
  const events = daysText(r.events);
  return r.signins
    ? t(
        'actlog.kept',
        'Sign-ins and changes are kept for {signins}, file activity for {files} and system events for {events}.',
        { signins: daysText(r.signins), files, events }
      )
    : t(
        'actlog.kept_forever',
        'Sign-ins and changes are kept until they are deleted, file activity for {files} and system events for {events}.',
        { files, events }
      );
}

/**
 * Settings → Security → Activity: the timeline opens in the Activity app, a window of its own (as
 * Apps and Kib's chat do), so the card says what it holds and opens it.
 * @param {HTMLElement | null} host
 */
export function renderActivityLink(host = document.getElementById('activity-log-mount')) {
  if (!host) return null;
  host.hidden = false;
  host.innerHTML = html`<div class="kb-title">${t('actapp.title', 'Activity')}</div>
    <div class="kb-sub is-spaced">${t('actv.link_security', 'Sign-ins, every change made through Kiboto, file activity and system events live in the Activity app. Its Settings hold what is recorded, how long it is kept, alerts and the copy to a syslog server.')}</div>
    <button type="button" class="btn-pill-toggle is-primary" data-actapp-open>${t('actapp.open', 'Open Activity')}</button>`;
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
  const all = (readers || []).filter((r) => !r.files_only).map((r) => names(r));
  const files = (readers || []).filter((r) => r.files_only).map((r) => names(r));
  if (!all.length && !files.length) return '';
  const first = t('actv.seen_by', 'Seen by {roles}', { roles: all.join(', ') });
  return files.length
    ? `${first}; ${t('actv.seen_files', '{roles}: file changes only', { roles: files.join(', ') })}`
    : first;
}

/** The "This week" card's figures, in words (GET /api/activity/summary `counts`). */
export function weekFigures(c) {
  if (!c) return [];
  return [
    [c.signins, t('actv.wk_signins', 'sign-ins')],
    [c.new_devices, t('actv.wk_devices', 'new devices'), c.new_devices ? 'warn' : ''],
    [c.failed_signins, t('actv.wk_wrong', 'wrong passwords'), c.failed_signins >= 3 ? 'warn' : ''],
    [c.files, t('actv.wk_files', 'files changed')],
    [c.settings, t('actv.wk_settings', 'settings changed')],
    [c.apps, t('actv.wk_apps', 'app changes')],
  ];
}

export function weekCardHtml(counts, title = t('actv.this_week', 'This week')) {
  const figures = weekFigures(counts).filter(([n], i) => i < 3 || n);
  if (!figures.length) return '';
  return html`<section class="actlog-week" aria-label="${title}"><h3 class="actlog-h">${title}</h3><ul>${figures.map(
    ([n, word, look]) => html`<li class="${look ? `is-${look}` : ''}"><b>${n || 0}</b> <span>${word}</span></li>`
  )}</ul></section>`;
}

/** The Kind chips: everything, each category; System only in the household view. */
export function kindChips(withSystem) {
  const words = {
    signins: ['actlog.cat.signins', 'Sign-ins'],
    settings: ['actlog.cat.settings', 'Settings'],
    files: ['actlog.cat.files', 'Files'],
    apps: ['actlog.cat.apps', 'Apps'],
    storage: ['actlog.cat.storage', 'Storage'],
    system: ['actlog.cat.system', 'System'],
  };
  return [
    ['', 'actlog.cat.any', 'Everything'],
    ...CATEGORIES.filter((c) => withSystem || c !== 'system').map((c) => [c, ...words[c]]),
  ];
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

const FACE_LOOKS = ['teal', 'violet', 'amber', 'blue', 'coral', 'green'];

/** The Who chip's faces: the people with the most entries (GET /api/activity/groups?by=person). */
function facesHtml(groups, chosen) {
  const people = (groups || []).filter((g) => g.key).slice(0, 8);
  if (!people.length) return '';
  return html`<div class="actlog-chips actlog-who" role="group" aria-label="${t('actv.who', 'Who')}" data-i18n-aria-label="actv.who">
    <button type="button" class="actlog-chip${chosen ? '' : ' active'}" data-who="" aria-pressed="${chosen ? 'false' : 'true'}">${t('actv.who_all', 'Everyone')}</button>
    ${people.map(
      (g, i) =>
        html`<button type="button" class="actlog-chip actlog-face-chip${g.key === chosen ? ' active' : ''}" data-who="${g.key}" aria-pressed="${g.key === chosen ? 'true' : 'false'}"><span class="actlog-face is-${FACE_LOOKS[i % FACE_LOOKS.length]}" aria-hidden="true">${String(g.key).slice(0, 1).toUpperCase()}</span>${g.key}</button>`
    )}
  </div>`;
}

/**
 * Draws the Household view into `host`.
 * @param {HTMLElement | null} host
 * @param {{ category?: string, span?: string, person?: string, friendly?: boolean, now?: () => number, roleName?: (r: any) => string }} [opts]
 */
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
  const rowOpts = { admin, full: all, friendly: Boolean(opts.friendly) };
  host.hidden = false;
  host.classList.add('actlog', 'actlog--household');
  host.innerHTML = html`
    <div class="actlog-top">
      <p class="kb-sub actlog-seen" data-actlog-seen></p>
      <details class="actlog-dl">
        <summary class="btn-pill-toggle">${t('actv.download', 'Download these')}</summary>
        <div class="actlog-dl-menu">
          <button type="button" class="btn-pill-toggle" data-save="csv">${t('actlog.export_csv', 'Save as CSV')}</button>
          <button type="button" class="btn-pill-toggle" data-save="json">${t('actlog.export_json', 'Save as JSON')}</button>
        </div>
      </details>
    </div>
    <div class="actlog-week-mount"></div>
    <div class="actlog-filters">
      ${chipRow('when', t('actv.when', 'When'), WHEN, f.span)}
      ${all ? chipRow('cat', t('actv.kind', 'Type'), kindChips(true), f.category, true) : ''}
      <div class="actlog-who-mount"></div>
      <div class="actlog-search-row">
        <input type="search" class="tz-select-input actlog-q" placeholder="${t('actlog.search', 'Search the activity')}" aria-label="${t('actlog.search', 'Search the activity')}" data-i18n-aria-label="actlog.search">
        <span class="actlog-marks"></span>
        <button type="button" class="btn-pill-toggle actlog-clear" hidden>${t('actv.clear', 'Clear')}</button>
      </div>
    </div>
    <div class="actlog-state-mount"></div>
    <ol class="actlog-list" aria-label="${t('actv.household', 'Household')}" data-i18n-aria-label="actv.household"></ol>
    <button type="button" class="btn-pill-toggle actlog-older" hidden>${t('actv.older', 'Show older')}</button>
    <p class="kb-sub actlog-kept" data-actlog-kept></p>`;
  const $ = (sel) => /** @type {HTMLElement} */ (host.querySelector(sel));
  const list = $('.actlog-list');
  const state = $('.actlog-state-mount');
  const older = /** @type {HTMLButtonElement} */ ($('.actlog-older'));
  const q = /** @type {HTMLInputElement} */ ($('.actlog-q'));
  const rowsByKey = new Map();
  let cursor = null;
  let ticket = 0;

  function drawFilters() {
    pressChip(host, 'when', f.span);
    pressChip(host, 'cat', f.category);
    pressChip(host, 'who', f.person);
    $('.actlog-marks').innerHTML = marksHtml({
      ...f,
      person: host.querySelector(`[data-who="${CSS.escape(f.person)}"]`) ? '' : f.person,
    });
    $('.actlog-clear').hidden = Object.entries(DEFAULTS).every(([k, v]) => f[k] === v);
    host
      .querySelectorAll('[data-chips]')
      .forEach((row) =>
        row.classList.toggle(
          'is-on',
          Boolean(row.querySelector('.active:not([data-when="week"]):not([data-cat=""]):not([data-who=""])'))
        )
      );
  }

  async function loadWho() {
    try {
      const p = activityParams({ ...f, person: '' }, now());
      p.set('by', 'person');
      const res = await api.get(`/api/activity/groups?${p}`);
      $('.actlog-who-mount').innerHTML = facesHtml(res.groups, f.person);
      drawFilters();
    } catch {
      $('.actlog-who-mount').innerHTML = '';
    }
  }

  async function loadWeek() {
    try {
      const res = await api.get('/api/activity/summary');
      $('.actlog-week-mount').innerHTML = weekCardHtml(res.counts);
    } catch {
      $('.actlog-week-mount').innerHTML = '';
    }
  }

  async function load(append = false) {
    drawFilters();
    const mine = ++ticket;
    const p = activityParams(f, now());
    p.set('limit', '100');
    if (append && cursor) p.set('cursor', cursor);
    if (!append) {
      list.setAttribute('aria-busy', 'true');
      list.classList.add('is-loading');
      state.innerHTML = list.children.length ? '' : stateHtml('loading', t('actv.loading', 'Loading the activity…'));
    }
    try {
      const res = await api.get(`/api/activity?${p}`);
      if (mine !== ticket) return;
      if (res.files_only)
        $('[data-actlog-seen]').textContent = t(
          'actv.files_only_me',
          'You see file changes in shared folders only: no sign-ins, devices or addresses.'
        );
      const kept = keptText(res.retention);
      if (kept) host.querySelectorAll('[data-actlog-kept]').forEach((k) => (k.textContent = kept));
      if (!append) {
        list.replaceChildren();
        list.dataset.day = '';
        rowsByKey.clear();
      }
      for (const row of res.items || []) rowsByKey.set(row.key, row);
      drawDays(list, res.items || [], rowOpts);
      cursor = res.next || null;
      older.hidden = !cursor;
      state.innerHTML =
        !append && !(res.items || []).length
          ? stateHtml('empty', emptyText(f), f.span === 'all' ? '' : t('actv.further', 'Look further back'))
          : '';
    } catch (err) {
      if (mine !== ticket) return;
      list.replaceChildren();
      older.hidden = true;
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
        list.removeAttribute('aria-busy');
        list.classList.remove('is-loading');
      }
    }
  }

  function setFilter(changes) {
    Object.assign(f, changes);
    load(false);
    if ('span' in changes || 'category' in changes || 'q' in changes) loadWho();
  }

  host.onclick = (ev) => {
    const el = /** @type {HTMLElement} */ (ev.target);
    const chip = /** @type {HTMLElement | null} */ (el.closest('[data-when],[data-cat],[data-who]'));
    if (chip) {
      if (chip.dataset.when !== undefined) setFilter({ span: chip.dataset.when, end: 0 });
      else if (chip.dataset.cat !== undefined) setFilter({ category: chip.dataset.cat });
      else setFilter({ person: chip.dataset.who || '' });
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
    const save = /** @type {HTMLElement | null} */ (el.closest('[data-save]'))?.dataset.save;
    if (save) {
      saveAs(save);
      return;
    }
    const act = /** @type {HTMLElement | null} */ (el.closest('[data-act]'));
    if (act) onAction(act);
  };

  function onAction(b) {
    const row = rowsByKey.get(/** @type {HTMLElement} */ (b.closest('.actlog-row'))?.dataset.key || '');
    if (!row) return;
    const what = b.dataset.act;
    if (what === 'person') setFilter({ person: row.person });
    else if (what === 'address') setFilter({ address: row.address });
    else if (what === 'block') blockAddress(row.address);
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
            reason: t('actlog.block_reason', 'blocked from the Activity screen'),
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
    /** @type {HTMLDetailsElement} */ ($('.actlog-dl')).open = false;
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

  let timer = null;
  q.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => setFilter({ q: q.value.trim() }), 300);
  });
  older.addEventListener('click', () => load(true));
  api
    .get('/api/activity/options')
    .then((o) => {
      const line = seenByText(o.readers, opts.roleName || ((r) => r.name));
      if (line && all) $('[data-actlog-seen]').textContent = line;
    })
    .catch(() => {});
  loadWeek();
  loadWho();
  await load(false);
  return { load, filters: f, setFilter };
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

/** The next wider When: Today → 7 days → 30 days → a year → everything kept. */
export function wider(span) {
  const order = WHEN.map(([v]) => v);
  return order[Math.min(order.indexOf(span) + 1, order.length - 1)] || 'all';
}
