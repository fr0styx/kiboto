/**
 * Activity (Settings → Security): one timeline of everything Kiboto records, for administrators
 * and Auditors (audit:read). Sign-ins and security events, every change made through Kiboto, file
 * activity and the event log, newest first; filtered, paged, grouped and exported on the server
 * (/api/activity). It replaces the separate security log and File activity lists. Loaded when the
 * Security page or History's Sign-ins and Files chips open, never on first paint.
 */
import { api, ApiError } from '../api.js';
import { t } from '../i18n.js';
import { formatDate, formatDateTime } from '../format.js';
import { html } from '../html.js';
import { showToast, showDangerConfirm } from '../toast.js';
import { dayLabel } from './events.js';
import { CATEGORIES, TRIGGERS, categoryLabel, triggerLabel, entryRow, isAdmin } from './activity-rows.js';
import { KibotoEventBus } from '../event-bus.js';

const DAY = 86400;
export const SPANS = { day: DAY, week: 7 * DAY, month: 30 * DAY, quarter: 90 * DAY, year: 365 * DAY, all: 0 };

/** May this account read the activity (administrators and Auditors)? */
export function maySeeActivity(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return scopes.includes('*') || scopes.includes('audit:read');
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
    <div class="kb-sub is-spaced">${t('actapp.settings_intro', 'Sign-ins, every change made through Kiboto, file activity and system events, in one timeline. It opens in the Activity app, which Spotlight finds too.')}</div>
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

function el(tag, attrs = {}, text = '') {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') n.className = v;
    else n.setAttribute(k, v);
  }
  if (text) n.textContent = text;
  return n;
}

function select(label, options, value = '') {
  const s = /** @type {HTMLSelectElement} */ (el('select', { class: 'tz-select-input', 'aria-label': label }));
  for (const [v, text] of options) {
    const o = /** @type {HTMLOptionElement} */ (el('option', { value: v }, text));
    if (v === value) o.selected = true;
    s.append(o);
  }
  return s;
}

function filterBar(f) {
  const q = /** @type {HTMLInputElement} */ (
    el('input', {
      type: 'search',
      class: 'tz-select-input actlog-q',
      placeholder: t('actlog.search', 'Search the activity'),
      'aria-label': t('actlog.search', 'Search the activity'),
    })
  );
  const person = /** @type {HTMLInputElement} */ (
    el('input', {
      type: 'search',
      class: 'tz-select-input',
      placeholder: t('actlog.person', 'Person'),
      'aria-label': t('actlog.person', 'Person'),
    })
  );
  const address = /** @type {HTMLInputElement} */ (
    el('input', {
      type: 'search',
      class: 'tz-select-input',
      placeholder: t('actlog.device_or_address', 'Device or address'),
      'aria-label': t('actlog.device_or_address', 'Device or address'),
    })
  );
  const category = select(
    t('actlog.category', 'Category'),
    [['', t('actlog.cat.any', 'Everything')], ...CATEGORIES.map((c) => [c, categoryLabel(c)])],
    f.category
  );
  const trigger = select(
    t('actlog.trigger', 'Triggered by'),
    [['', t('actlog.by.anyone', 'Anyone or anything')], ...TRIGGERS.map((c) => [c, triggerLabel(c)])],
    f.trigger
  );
  const span = select(
    t('actlog.period', 'Period'),
    [
      ['day', t('actlog.span.day', 'A day')],
      ['week', t('actlog.span.week', 'A week')],
      ['month', t('actlog.span.month', '30 days')],
      ['quarter', t('actlog.span.quarter', '90 days')],
      ['year', t('actlog.span.year', 'A year')],
      ['all', t('actlog.span.all', 'Everything')],
    ],
    f.span
  );
  const group = select(
    t('actlog.group', 'Show'),
    [
      ['', t('actlog.group.none', 'Every entry')],
      ['person', t('actlog.group.person', 'By person')],
      ['address', t('actlog.group.address', 'By address')],
    ],
    f.group
  );
  q.value = f.q || '';
  person.value = f.person || '';
  address.value = f.address || '';
  return { q, person, address, category, trigger, span, group };
}

/**
 * Draws the Activity screen into `host`.
 * @param {HTMLElement | null} host
 * @param {{ category?: string, compact?: boolean, now?: () => number }} [opts]
 */
export async function renderActivityLog(host = document.getElementById('activity-log-mount'), opts = {}) {
  if (!host) return null;
  const now = opts.now || (() => Date.now() / 1000);
  const f = {
    span: 'week',
    end: 0,
    group: '',
    category: opts.category || '',
    trigger: '',
    person: '',
    address: '',
    q: '',
  };
  const admin = isAdmin();
  const bar = filterBar(f);
  const prev = el('button', { type: 'button', class: 'btn-pill-toggle is-small' }, t('actlog.earlier', 'Earlier'));
  const next = el('button', { type: 'button', class: 'btn-pill-toggle is-small' }, t('actlog.later', 'Later'));
  const range = el('span', { class: 'actlog-range', 'aria-live': 'polite' });
  const csv = el(
    'button',
    { type: 'button', class: 'btn-pill-toggle is-small' },
    t('actlog.export_csv', 'Save as CSV')
  );
  const json = el(
    'button',
    { type: 'button', class: 'btn-pill-toggle is-small' },
    t('actlog.export_json', 'Save as JSON')
  );
  const list = el('ol', { class: 'actlog-list', 'aria-label': t('actlog.title', 'Activity') });
  const msg = el('p', { class: 'kb-sub actlog-msg', role: 'status' });
  const more = /** @type {HTMLButtonElement} */ (
    el('button', { type: 'button', class: 'btn-pill-toggle' }, t('actlog.older', 'Older'))
  );
  more.hidden = true;
  let cursor = null;
  let ticket = 0;

  function readBar() {
    f.q = bar.q.value;
    f.person = bar.person.value;
    f.address = bar.address.value;
    f.category = bar.category.value;
    f.trigger = bar.trigger.value;
    f.span = bar.span.value;
    f.group = bar.group.value;
  }

  function drawRange() {
    range.textContent = rangeLabel(f, now());
    const all = !SPANS[f.span];
    prev.hidden = all;
    next.hidden = all;
    /** @type {HTMLButtonElement} */ (next).disabled = !f.end;
  }

  function onAction(ev) {
    const b = /** @type {HTMLElement} */ (ev.target).closest('[data-act]');
    if (!b) return;
    const li = /** @type {HTMLElement} */ (b.closest('.actlog-row'));
    const row = rowsByKey.get(li?.dataset.key || '');
    if (!row) return;
    const act = /** @type {HTMLElement} */ (b).dataset.act;
    if (act === 'person') {
      bar.person.value = row.person;
      load(false);
    } else if (act === 'address') {
      bar.address.value = row.address;
      load(false);
    } else if (act === 'block') blockAddress(row.address);
  }

  const rowsByKey = new Map();

  function drawRows(items, append) {
    if (!append) {
      list.replaceChildren();
      rowsByKey.clear();
    }
    let day = list.dataset.day || '';
    for (const row of items) {
      rowsByKey.set(row.key, row);
      const label = dayLabel(row.ts);
      if (label !== day) {
        day = label;
        list.append(el('li', { class: 'actlog-day', role: 'presentation' }, label));
      }
      list.append(entryRow(row, { admin }));
    }
    list.dataset.day = day;
  }

  function drawGroups(groups) {
    list.replaceChildren();
    rowsByKey.clear();
    list.dataset.day = '';
    for (const g of groups) {
      const li = el('li', { class: 'actlog-group' });
      li.innerHTML = html`<button type="button" class="actlog-line">
        <span class="actlog-main">
          <span class="actlog-what">${g.key || t('actlog.nobody', 'No one named')}</span>
          <span class="actlog-sub">${t('actlog.last_seen', 'Last {when}', { when: formatDateTime(g.last) })}</span>
        </span>
        <span class="kb-tag kb-tag--plain">${t('actlog.count', 'Entries: {n}', { n: g.count })}</span>
      </button>`;
      li.querySelector('button')?.addEventListener('click', () => {
        if (f.group === 'person') bar.person.value = g.key;
        else bar.address.value = g.key;
        bar.group.value = '';
        load(false);
      });
      list.append(li);
    }
  }

  async function load(append = false) {
    readBar();
    drawRange();
    const mine = ++ticket;
    const p = activityParams(f, now());
    msg.textContent = '';
    try {
      if (f.group) {
        p.set('by', f.group);
        const res = await api.get(`/api/activity/groups?${p}`);
        if (mine !== ticket) return;
        drawGroups(res.groups || []);
        more.hidden = true;
        if (!(res.groups || []).length) msg.textContent = t('actlog.none', 'Nothing in this period matches.');
        return;
      }
      p.set('limit', '100');
      if (append && cursor) p.set('cursor', cursor);
      const res = await api.get(`/api/activity?${p}`);
      if (mine !== ticket) return;
      const kept = keptText(res.retention);
      if (kept)
        (host.closest('.actapp-view') || host)
          .querySelectorAll('[data-actlog-kept]')
          .forEach((k) => (k.textContent = kept));
      drawRows(res.items || [], append);
      cursor = res.next || null;
      more.hidden = !cursor;
      if (!append && !(res.items || []).length) msg.textContent = t('actlog.none', 'Nothing in this period matches.');
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        host.hidden = true; // only for administrators and Auditors
        return;
      }
      msg.textContent = t('actlog.load_failed', "Couldn't load the activity: {error}", { error: err?.message || '' });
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
    readBar();
    const p = activityParams(f, now());
    p.set('format', format);
    const day = new Date(now() * 1000).toISOString().slice(0, 10);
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
  const later = () => {
    clearTimeout(timer);
    timer = setTimeout(() => load(false), 300);
  };
  for (const input of [bar.q, bar.person, bar.address]) input.addEventListener('input', later);
  for (const s of [bar.category, bar.trigger, bar.group]) s.addEventListener('change', () => load(false));
  bar.span.addEventListener('change', () => {
    f.end = 0;
    load(false);
  });
  prev.addEventListener('click', () => {
    f.end = (f.end || now()) - SPANS[f.span];
    load(false);
  });
  next.addEventListener('click', () => {
    const end = (f.end || now()) + SPANS[f.span];
    f.end = end >= now() - 60 ? 0 : end;
    load(false);
  });
  csv.addEventListener('click', () => saveAs('csv'));
  json.addEventListener('click', () => saveAs('json'));
  more.addEventListener('click', () => load(true));
  list.addEventListener('click', onAction);

  /** The intro: what the timeline holds; how long it is kept follows once the server says. */
  function intro() {
    const p = el(
      'div',
      { class: 'kb-sub is-spaced' },
      t(
        'actlog.what',
        'Everything Kiboto recorded: sign-ins, every change made through Kiboto, file activity and system events.'
      ) + ' '
    );
    p.append(el('span', { 'data-actlog-kept': '' }));
    return p;
  }

  host.hidden = false;
  host.classList.add('actlog');
  const head = opts.compact ? [] : [el('div', { class: 'kb-title' }, t('actlog.title', 'Activity')), intro()];
  const filters = el('div', { class: 'actlog-filters' });
  filters.append(bar.q, bar.person, bar.address, bar.category, bar.trigger);
  const when = el('div', { class: 'actlog-when' });
  when.append(bar.span, prev, range, next, bar.group, csv, json);
  host.replaceChildren(...head, filters, when, msg, list, more);
  await load(false);
  return { load, filters: f, bar };
}
