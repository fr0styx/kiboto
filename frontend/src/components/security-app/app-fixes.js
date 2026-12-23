/**
 * Security › Apps & Hardware › Suggested fixes (later-security): for each app whose image the scheduled
 * container scan found weaknesses in, what Kiboto can do or explain, most serious app first:
 * - a newer image is out and it can fix some of them: Update runs the app's own update in App Center,
 *   with the same question first (nothing updates by itself);
 * - a fix exists upstream but no newer image of the app is out yet, or the update check has not looked;
 * - the scanner itself says a finding does not affect the app (never guessed);
 * - no fix yet upstream, since the day Kiboto first saw it.
 * One finding can be set aside for 90 days with a reason (written in Activity) and shown again.
 *
 * Its own words (part secfix) and sheet: security-app.js opens it with import() while the scan is on.
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatDate, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showPromptToast, showToast } from '../../toast.js';
import '../../styles/security-fixes-lazy.css';

await loadTexts('secfix');

export const URL = '/api/security-hub/app-fixes';
const DAY = 86400;

/** @type {any} what the server said last */
let _data = null;
let _error = '';
let _loading = false;
let _busy = false;
let _stamp = -1;
/** @type {Set<string>} folds kept open while the card is drawn again ("findings:<app>", "aside:<app>") */
const _open = new Set();
/** @type {HTMLElement | null} */
let _root = null;

const SEVERITY = {
  CRITICAL: () => t('secfix.sev_critical', 'Critical'),
  HIGH: () => t('secfix.sev_high', 'High'),
  MEDIUM: () => t('secfix.sev_medium', 'Medium'),
  LOW: () => t('secfix.sev_low', 'Low'),
  UNKNOWN: () => t('secfix.sev_unknown', 'Not rated'),
};

/** A severity's word, in the reader's language. */
export const severityWord = (s) => (SEVERITY[s] || SEVERITY.UNKNOWN)();

const pillClass = (s) => (s === 'CRITICAL' ? 'is-crit' : s === 'HIGH' ? 'is-warn' : 'is-muted');
const day = (ts) => formatDate(Number(ts) * 1000);

function pill(cls, label) {
  return html`<span class="sechub-pill ${cls}"><span class="sechub-dot" aria-hidden="true"></span>${label}</span>`;
}

/** The update line's second half: from which version to which, when the update check says. */
function updateMeta(app) {
  const facts = app.update?.facts || {};
  const from = facts.from_version || facts.from_tag || '';
  const to = facts.to_version || facts.to_tag || '';
  return from && to && from !== to
    ? t('secfix.update_from_to', '{from} → {to} is out. Update asks first, the same as in App Center.', { from, to })
    : t('secfix.update_out', 'A newer image is out. Update asks first, the same as in App Center.');
}

/** One suggestion as a row: what it says, why, and the one thing to press when there is one. */
function suggestionRow(app, s) {
  let title = '';
  let meta = '';
  let button = '';
  if (s.kind === 'update') {
    const n = { fixes: formatNumber(s.fixes), total: formatNumber(s.of) };
    if (s.update === 'ready') {
      title = t('secfix.update_title', 'Fixed in a newer image: {fixes} of {total}', n);
      meta = updateMeta(app);
      button = html`<button
        type="button"
        class="sechub-btn secfix-act"
        data-sf-act="update"
        data-sf-app="${app.name}"
        title="${t('secfix.update_tip', 'Update this app; App Center asks first')}"
        ${_busy ? raw('disabled') : raw('')}
      >
        ${t('secfix.update', 'Update')}
      </button>`;
    } else {
      title = t('secfix.upstream_title', 'Fixed upstream: {fixes} of {total}', n);
      meta =
        s.update === 'none'
          ? t(
              'secfix.upstream_none',
              'No newer image of this app is out yet. Kiboto looks again with each update check.'
            )
          : t(
              'secfix.upstream_unknown',
              "Kiboto hasn't found out yet whether a newer image of this app is out. Check for updates in App Center."
            );
    }
  } else if (s.kind === 'unused') {
    title = t('secfix.unused_title', 'Not used by the app: {count}', { count: formatNumber(s.count) });
    meta = t('secfix.unused_meta', 'The scanner marks these as not affecting this app.');
  } else if (s.kind === 'nofix') {
    title = t('secfix.nofix_title', 'No fix yet upstream: {count}', { count: formatNumber(s.count) });
    meta = s.first_seen
      ? t('secfix.nofix_since', 'First seen {date}. They stay listed until a fix is out.', { date: day(s.first_seen) })
      : t('secfix.nofix_meta', 'They stay listed until a fix is out.');
  }
  return html`<li class="sechub-list-item secfix-row">
    <div class="sechub-item-main">
      <span class="sechub-item-title">${title}</span>
      <span class="sechub-item-meta">${meta}</span>
    </div>
    ${button}
  </li>`;
}

/** What a finding's line under its id says: the package, its fix or that there is none yet. */
function findingMeta(f) {
  const pkg = [f.pkg, f.installed].filter(Boolean).join(' ');
  const parts = [pkg];
  if (f.status === 'not_affected') parts.push(t('secfix.f_unused', 'not used by the app, the scanner says'));
  if (f.fixed) parts.push(t('secfix.f_fixed', 'fixed in {version}', { version: f.fixed }));
  else {
    parts.push(t('secfix.f_nofix', 'no fix yet'));
    if (f.first_seen) parts.push(t('secfix.f_seen', 'first seen {date}', { date: day(f.first_seen) }));
  }
  return parts.filter(Boolean).join(' · ');
}

function findingRow(app, f) {
  return html`<li class="sechub-list-item secfix-row">
    <div class="sechub-item-main">
      <span class="secfix-id-line">
        <span class="sechub-item-title sechub-mono">${f.id}</span>
        ${pill(pillClass(f.severity), severityWord(f.severity))}
        ${f.kev ? pill('is-crit', t('secfix.kev', 'Known exploited')) : ''}
      </span>
      <span class="sechub-item-meta">${findingMeta(f)}</span>
    </div>
    <button
      type="button"
      class="sechub-btn is-small secfix-act"
      data-sf-act="dismiss"
      data-sf-app="${app.name}"
      data-sf-id="${f.id}"
      data-sf-pkg="${f.pkg || ''}"
      title="${t('secfix.dismiss_tip', 'Set this finding aside for 90 days')}"
      ${_busy ? raw('disabled') : raw('')}
    >
      ${t('secfix.dismiss', 'Dismiss')}
    </button>
  </li>`;
}

function asideRow(app, d) {
  const meta = [
    d.reason ? `“${d.reason}”` : '',
    d.by ? t('secfix.aside_by', 'by {name}', { name: d.by }) : '',
    t('secfix.aside_until', 'back on {date}', { date: day(d.until) }),
  ];
  return html`<li class="sechub-list-item secfix-row">
    <div class="sechub-item-main">
      <span class="secfix-id-line">
        <span class="sechub-item-title sechub-mono">${d.id}</span>
        ${pill(pillClass(d.severity), severityWord(d.severity))}
      </span>
      <span class="sechub-item-meta">${meta.filter(Boolean).join(' · ')}</span>
    </div>
    <button
      type="button"
      class="sechub-btn is-small secfix-act"
      data-sf-act="restore"
      data-sf-app="${app.name}"
      data-sf-id="${d.id}"
      data-sf-pkg="${d.pkg || ''}"
      title="${t('secfix.restore_tip', "Put this finding back in the app's list now")}"
      ${_busy ? raw('disabled') : raw('')}
    >
      ${t('secfix.restore', 'Show again')}
    </button>
  </li>`;
}

function fold(key, label, body) {
  return html`<details class="sechub-details secfix-fold" data-sf-fold="${key}" ${_open.has(key) ? raw('open') : raw('')}>
    <summary>${label}</summary>
    <div class="sechub-details-body">${body}</div>
  </details>`;
}

function appGroup(app) {
  const findings = Array.isArray(app.findings) ? app.findings : [];
  const aside = Array.isArray(app.dismissed) ? app.dismissed : [];
  const head = [t('secfix.count', 'Findings: {value}', { value: formatNumber(app.total || 0) }), app.image].filter(
    Boolean
  );
  return html`<article class="secfix-app" aria-label="${app.name}">
    <div class="secfix-app-head">
      <span class="sechub-item-title">${app.name}</span>
      ${app.worst ? pill(pillClass(app.worst), severityWord(app.worst)) : ''}
      <span class="sechub-item-meta">${head.join(' · ')}</span>
    </div>
    ${
      (app.suggestions || []).length
        ? html`<ul class="sechub-list">
            ${app.suggestions.map((s) => suggestionRow(app, s))}
          </ul>`
        : html`<p class="sechub-item-meta">${t('secfix.all_aside', 'Every finding of this app is set aside.')}</p>`
    }
    ${
      findings.length
        ? fold(
            `findings:${app.name}`,
            t('secfix.findings_fold', 'Findings ({count})', { count: formatNumber(app.total || findings.length) }),
            html`<ul class="sechub-list">
                ${findings.map((f) => findingRow(app, f))}
              </ul>
              ${
                app.more
                  ? html`<p class="sechub-item-meta">
                      ${t('secfix.more', 'Not listed here: {value}', { value: formatNumber(app.more) })}
                    </p>`
                  : ''
              }`
          )
        : ''
    }
    ${
      aside.length
        ? fold(
            `aside:${app.name}`,
            t('secfix.aside_fold', 'Set aside ({count})', { count: formatNumber(aside.length) }),
            html`<ul class="sechub-list">
              ${aside.map((d) => asideRow(app, d))}
            </ul>`
          )
        : ''
    }
  </article>`;
}

/** The card as HTML (every value escaped). */
export function fixesHtml() {
  const apps = Array.isArray(_data?.apps) ? _data.apps : [];
  let body;
  if (_error && !_data) body = html`<div class="sechub-error" role="alert">${_error}</div>`;
  else if (!_data) body = html`<p class="sechub-item-meta">${t('secfix.loading', 'Looking at the findings…')}</p>`;
  else if (!apps.length) body = html`<p class="sechub-empty">${t('secfix.none', 'No app has findings to act on.')}</p>`;
  else body = html`${apps.map(appGroup)}`;
  return html`<section class="sechub-card secfix-card" aria-label="${t('secfix.title', 'Suggested fixes')}">
    <div class="sechub-card-head">
      <div class="sechub-card-head-left">
        <h3 class="sechub-card-title">${t('secfix.title', 'Suggested fixes')}</h3>
        <p class="sechub-card-sub">
          ${t(
            'secfix.sub',
            "What can be done about each app's findings, most serious first. Nothing changes until you choose."
          )}
        </p>
      </div>
    </div>
    ${body}
  </section>`;
}

function draw() {
  if (_root && _root.isConnected) _root.innerHTML = String(fixesHtml());
}

/** Reads the list again. */
export async function load() {
  if (_loading) return;
  _loading = true;
  try {
    _data = await api.get(URL);
    _error = '';
  } catch (err) {
    _error = /** @type {any} */ (err)?.message || t('secfix.load_failed', 'The suggested fixes could not be loaded.');
  } finally {
    _loading = false;
    draw();
  }
}

/** Runs a change, then reads the list again; a refusal is told. */
async function act(fn, okText) {
  if (_busy) return;
  _busy = true;
  draw();
  try {
    await fn();
    if (okText) showToast(okText, 'success');
    KibotoEventBus.emit('security:summary-refresh');
  } catch (err) {
    showToast(/** @type {any} */ (err)?.message || t('secfix.failed', 'That did not work.'), 'error');
  } finally {
    _busy = false;
    await load();
  }
}

function askDismiss(app, id, pkg) {
  const until = day(Date.now() / 1000 + (_data?.days || 90) * DAY);
  showPromptToast(
    t('secfix.dismiss_title', 'Dismiss {id} for 90 days?', { id }),
    t(
      'secfix.dismiss_msg',
      'It leaves the list of {app} until {date}, then comes back by itself. Your reason is written in Activity.',
      { app, date: until }
    ),
    '',
    (reason) => {
      const text = String(reason || '').trim();
      if (!text) {
        showToast(t('secfix.reason_needed', 'Write why it can wait first.'), 'error');
        return;
      }
      act(
        () => api.post(`${URL}/dismiss`, { app, id, pkg, reason: text }),
        t('secfix.dismissed', 'Set aside until {date}.', { date: until })
      );
    },
    null,
    {
      inputType: 'textarea',
      placeholder: t('secfix.reason_ph', 'Why can it wait? (needed)'),
      okText: t('secfix.dismiss_ok', 'Dismiss for 90 days'),
      icon: '🛡️',
      allowHtml: false,
    }
  );
  // a reason is words, not code: the question's box is written in the page's own letters
  document.getElementById('prompt-toast-input')?.classList.add('secfix-reason');
}

/** The app's own update in App Center: its question first, then the same safe update as its row's Update. */
function update(name) {
  const open = /** @type {any} */ (window).openContainersManager;
  if (typeof open !== 'function') {
    showToast(t('secfix.no_apps', 'App Center is not available here.'), 'error');
    return;
  }
  open({ view: 'installed', update: name });
}

function onClick(e) {
  const btn = /** @type {HTMLElement | null} */ (e.target)?.closest?.('[data-sf-act]');
  if (!btn || /** @type {HTMLButtonElement} */ (btn).disabled) return;
  const what = btn.getAttribute('data-sf-act');
  const app = btn.getAttribute('data-sf-app') || '';
  const id = btn.getAttribute('data-sf-id') || '';
  const pkg = btn.getAttribute('data-sf-pkg') || '';
  if (what === 'update') update(app);
  else if (what === 'dismiss') askDismiss(app, id, pkg);
  else if (what === 'restore')
    act(() => api.post(`${URL}/restore`, { app, id, pkg }), t('secfix.restored', 'Shown again.'));
}

function onToggle(e) {
  const el = /** @type {HTMLDetailsElement} */ (e.target);
  const key = el?.getAttribute?.('data-sf-fold');
  if (!key) return;
  if (el.open) _open.add(key);
  else _open.delete(key);
}

/**
 * Draws the card into `root` (the Security app makes the slot again at each draw) and reads the list
 * when the summary was read again since (`stamp` changes then).
 * @param {HTMLElement} root
 * @param {number} stamp
 */
export function mount(root, stamp) {
  _root = root;
  if (!root.dataset.sfWired) {
    root.dataset.sfWired = '1';
    root.addEventListener('click', onClick);
    root.addEventListener('toggle', onToggle, true);
  }
  draw();
  if (stamp !== _stamp) {
    _stamp = stamp;
    load();
  }
}

/** Clears cached findings and UI state on close or sign-out. */
export function reset() {
  _data = null;
  _error = '';
  _loading = false;
  _busy = false;
  _stamp = -1;
  _open.clear();
  _root = null;
}

KibotoEventBus.on?.('auth:logout', reset);
